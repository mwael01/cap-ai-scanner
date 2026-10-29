"""Verify a running mock-camera grader using the existing synthetic demo sheets."""

import argparse
import json
import math
import statistics
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from edge_node.camera import jpeg_dimensions
from edge_node.config import EDGE_ROOT

EXPECTED = {"demo-perfect": 10, "demo-partial": 4, "demo-skewed": 10}


def request(url: str, body: dict | None = None) -> tuple[int, bytes]:
    data = None if body is None else json.dumps(body).encode()
    req = Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=20) as response:
            return response.status, response.read()
    except HTTPError as exc:
        return exc.code, exc.read()


def percentile(values: list[float], fraction: float = 0.95) -> float:
    return round(sorted(values)[math.ceil(len(values) * fraction) - 1], 2)


def verify(url: str, captures: int, output: Path) -> dict:
    url = url.rstrip("/")
    code, data = request(f"{url}/health")
    health = json.loads(data)
    if code != 200 or health["camera_mode"] != "mock":
        raise ValueError(
            "Verification requires a healthy, explicit MOCK_CAMERA=true service"
        )
    output.mkdir(parents=True, exist_ok=True)
    records = []
    rss = []
    latest = None
    initial_instance = health["runtime"]["instance_id"]
    failures = []
    for index in range(captures):
        sample = list(EXPECTED)[index % 3]
        start = perf_counter()
        code, data = request(f"{url}/grade?sample={sample}", {"template_id": "demo-v1"})
        elapsed = (perf_counter() - start) * 1000
        if code != 200:
            raise AssertionError(f"{sample}: HTTP {code}: {data[:300]!r}")
        report = json.loads(data)
        grading = report["grading"]
        assert grading["objective_score"] == EXPECTED[sample], report
        assert grading["objective_max_score"] == 10
        assert report["quality"]["accepted"]
        assert grading["grading_scope"] == "objective_only"
        assert grading["undistortion_applied"] is False
        if sample == "demo-partial":
            answers = {a["question_id"]: a for a in grading["answers"]}
            assert answers["q3"]["status"] == "multiple"
            assert answers["q4"]["status"] == "blank"
        record = {
            "sample": sample,
            "score": grading["objective_score"],
            "request_ms": round(elapsed, 2),
            "total_ms": report["total_ms"],
            "persistence_ms": report["persistence_ms"],
            "quality_ms": report["quality_ms"],
            **{key: grading[key] for key in ("warp_ms", "grading_ms", "annotation_ms")},
        }
        records.append(record)
        code, data = request(f"{url}/health")
        h = json.loads(data)
        assert code == 200 and h["runtime"]["instance_id"] == initial_instance
        rss.append(h["runtime"]["process"]["rss_mb"])
        latest = report
    for name, path in latest["images"].items():
        code, data = request(f"{url}{path}")
        assert code == 200
        dimensions = jpeg_dimensions(data)
        if name in ("warped", "annotated"):
            assert dimensions == (1654, 2339)
        (output / f"{name}.jpg").write_bytes(data)
    for sample in (
        "demo-dark",
        "demo-missing-marker",
        "demo-blurry",
        "demo-uneven-light",
    ):
        code, data = request(f"{url}/grade?sample={sample}", {"template_id": "demo-v1"})
        assert code == 422 and not json.loads(data)["quality"]["accepted"]
    code, data = request(f"{url}/grade/latest")
    assert code == 200 and json.loads(data)["capture_id"] == latest["capture_id"]
    code, data = request(f"{url}/grade", {"template_id": "demo-v1", "answer_key": {}})
    assert code == 422
    sleep(0.6)  # Only allow the finite LED pulse to finish; never touch GPIO directly.
    code, data = request(f"{url}/health")
    final = json.loads(data)
    assert code == 200 and final["runtime"]["instance_id"] == initial_instance
    assert not final["indicators"]["green_on"] and not final["indicators"]["red_on"]
    summary = {
        "captures": captures,
        "scores": EXPECTED,
        "total_mean_ms": round(statistics.mean(r["total_ms"] for r in records), 2),
        "total_p95_ms": percentile([r["total_ms"] for r in records]),
        "total_max_ms": max(r["total_ms"] for r in records),
        "request_p95_ms": percentile([r["request_ms"] for r in records]),
        "cv_p95_ms": percentile(
            [
                sum(
                    r[k]
                    for k in ("quality_ms", "warp_ms", "grading_ms", "annotation_ms")
                )
                for r in records
            ]
        ),
        "omr_p95_ms": percentile([r["grading_ms"] for r in records]),
        "persistence_p95_ms": percentile([r["persistence_ms"] for r in records]),
        "peak_rss_mb": final["runtime"]["process"]["peak_rss_mb"],
        "rss_growth_mb": round(
            statistics.median(rss[-5:]) - statistics.median(rss[:5]), 2
        ),
    }
    if summary["total_p95_ms"] >= 1000:
        failures.append("p95 local scan processing exceeds 1000 ms")
    if summary["cv_p95_ms"] >= 800:
        failures.append("p95 quality/CV/OMR/annotation exceeds 800 ms")
    if summary["omr_p95_ms"] >= 300:
        failures.append("p95 OMR grading exceeds 300 ms")
    if summary["peak_rss_mb"] is None or summary["peak_rss_mb"] >= 256:
        failures.append("Missing or excessive process peak RSS (256 MiB budget)")
    if summary["rss_growth_mb"] > 32:
        failures.append("Process RSS grew by more than 32 MiB")
    result = {
        "version": 1,
        "at": datetime.now(UTC).isoformat(),
        "url": url,
        "synthetic_only": True,
        "status": "fail" if failures else "pass",
        "failures": failures,
        "summary": summary,
        "records": records,
        "last_grade": latest,
        "health_after": final,
    }
    (output / "report.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8001")
    parser.add_argument("--captures", type=int, default=30)
    parser.add_argument(
        "--output", type=Path, default=EDGE_ROOT / "data" / "phase6-verification"
    )
    args = parser.parse_args()
    if not 10 <= args.captures <= 1000:
        parser.error("--captures must be between 10 and 1000")
    try:
        report = verify(args.url, args.captures, args.output)
    except (AssertionError, ValueError, OSError, KeyError) as exc:
        print(f"FAIL: {exc}")
        return 1
    print(
        json.dumps(
            {
                "status": report["status"],
                **report["summary"],
                "failures": report["failures"],
            },
            indent=2,
        )
    )
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
