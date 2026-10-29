"""Create synthetic persisted scans, or verify the same records after a restart."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from time import sleep

from edge_node.camera import jpeg_dimensions
from edge_node.config import EDGE_ROOT
from edge_node.layout import load_template, resolve_key
from edge_node.verify_grading import request


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def get_json(url: str) -> dict:
    status, data = request(url)
    require(status == 200, f"{url}: HTTP {status}: {data[:200]!r}")
    return json.loads(data)


def check_snapshot(url: str, snapshot: dict) -> dict:
    health = get_json(url + "/health")
    require(health["camera_mode"] == "mock", "Verification requires explicit mock mode")
    for expected in snapshot["submissions"]:
        archived = get_json(url + "/submissions/local/" + expected["capture_id"])
        require(archived == expected["archive"], "Stored result changed after saving")
        exam = get_json(url + "/exams/local/" + archived["exam_id"])
        require(exam == snapshot["exams"][archived["exam_id"]], "Exam snapshot changed")
        for name, sha in expected["image_sha256"].items():
            status, data = request(url + archived["images"][name])
            require(
                status == 200 and hashlib.sha256(data).hexdigest() == sha,
                f"{name}: image bytes changed",
            )
    return health


def create_snapshot(url: str) -> dict:
    before = get_json(url + "/health")
    require(before["camera_mode"] == "mock", "Refusing physical-camera verification")
    key = resolve_key(load_template("demo-v1"), None)
    exams = {}
    for title, answers in (
        ("Phase 7 synthetic science", key),
        ("Phase 7 revised synthetic key", key | {"q1": "A"}),
    ):
        status, data = request(
            url + "/exams/local",
            {"title": title, "template_id": "demo-v1", "answer_key": answers},
        )
        require(status == 201, f"Create saved exam returned {status}")
        exam = json.loads(data)
        exams[exam["id"]] = exam
    submissions = []
    for sample, exam_id, score in (
        ("demo-perfect", list(exams)[0], 10),
        ("demo-partial", list(exams)[0], 4),
        ("demo-perfect", list(exams)[1], 9),
    ):
        status, data = request(
            url + "/grade?sample=" + sample,
            {"exam_id": exam_id, "student_id": "DEMO-PHASE7"},
        )
        require(status == 200, f"Grade returned {status}: {data[:200]!r}")
        report = json.loads(data)
        require(
            report["grading"]["objective_score"] == score, "Unexpected objective score"
        )
        require(
            report["storage"]["saved"] and report["exam_id"] == exam_id,
            "Grade was not saved",
        )
        archive = get_json(url + "/submissions/local/" + report["capture_id"])
        require(archive["grading"] == report["grading"], "Archived scores differ")
        require(
            "total_ms" not in archive and "indicators" not in archive,
            "Transient state leaked into archive",
        )
        image_hashes = {}
        for name, path in report["images"].items():
            status, image = request(url + path)
            require(status == 200, f"Cannot read persisted image {name}")
            if name in ("warped", "annotated"):
                require(
                    jpeg_dimensions(image) == (1654, 2339),
                    "Wrong normalized dimensions",
                )
            image_hashes[name] = hashlib.sha256(image).hexdigest()
        submissions.append(
            {
                "capture_id": report["capture_id"],
                "archive": archive,
                "image_sha256": image_hashes,
                "total_ms": report["total_ms"],
                "persistence_ms": report["persistence_ms"],
            }
        )
    for sample in ("demo-blurry", "demo-dark"):
        status, data = request(
            url + "/grade?sample=" + sample, {"exam_id": list(exams)[0]}
        )
        require(
            status == 422 and not json.loads(data)["quality"]["accepted"],
            "Bad image was not rejected",
        )
    after = get_json(url + "/health")
    require(
        after["storage"]["submissions"] == before["storage"]["submissions"] + 3,
        "Wrong saved submission count",
    )
    require(
        after["storage"]["pending_sync"] == before["storage"]["pending_sync"] + 3,
        "Wrong pending-sync count",
    )
    page = get_json(url + "/submissions/local?limit=1&exam_id=" + list(exams)[0])
    require(
        page["items"][0]["id"] == submissions[1]["capture_id"],
        "Filtered history order incorrect",
    )
    page = get_json(
        url
        + "/submissions/local?limit=1&exam_id="
        + list(exams)[0]
        + "&before="
        + str(page["next_before"])
    )
    require(
        page["items"][0]["id"] == submissions[0]["capture_id"],
        "History pagination lost a scan",
    )
    sleep(0.3)
    health = get_json(url + "/health")
    require(
        not health["indicators"]["green_on"] and not health["indicators"]["red_on"],
        "LED remained on",
    )
    return {
        "version": 1,
        "status": "pass",
        "at": datetime.now(UTC).isoformat(),
        "instance_id": before["runtime"]["instance_id"],
        "exams": exams,
        "submissions": submissions,
        "health_after": health,
        "synthetic_only": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8001")
    parser.add_argument(
        "--snapshot",
        type=Path,
        help="Read-only verification of an earlier snapshot, e.g. after reboot",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=EDGE_ROOT / "data" / "phase7-verification" / "persistence.json",
    )
    args = parser.parse_args()
    url = args.url.rstrip("/")
    try:
        if args.snapshot is None:
            result = create_snapshot(url)
            check_snapshot(url, result)
        else:
            snapshot = json.loads(args.snapshot.read_text())
            health = check_snapshot(url, snapshot)
            result = {
                "status": "pass",
                "at": datetime.now(UTC).isoformat(),
                "verified_submissions": [
                    r["capture_id"] for r in snapshot["submissions"]
                ],
                "original_instance_id": snapshot["instance_id"],
                "current_instance_id": health["runtime"]["instance_id"],
                "health_after": health,
            }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + "\n")
    except (RuntimeError, ValueError, OSError, KeyError) as exc:
        print(f"FAIL: {exc}")
        return 1
    print(
        json.dumps(
            {
                "status": "pass",
                "report": str(args.output),
                "saved_submissions": result["health_after"]["storage"]["submissions"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
