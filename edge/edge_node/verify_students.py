"""Exercise deployed student APIs with synthetic data; recheck after restart.

This intentionally retains a small, clearly named verification roster and exam.
No existing students, submissions or assignments are changed.
"""

import argparse
import hashlib
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from edge_node.layout import load_template, resolve_key


def request(base: str, method: str, path: str, data=None, expected=200):
    payload = None if data is None else json.dumps(data).encode()
    req = Request(
        base.rstrip("/") + path,
        data=payload,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(req, timeout=30) as response:
            content = response.read()
            status = response.status
    except HTTPError as exc:
        status, content = exc.code, exc.read()
    if status != expected:
        raise AssertionError(f"{method} {path}: {status}: {content[:300]!r}")
    return content


def api(base: str, method: str, path: str, data=None, expected=200):
    return json.loads(request(base, method, path, data, expected))


def create(base: str) -> dict:
    health = api(base, "GET", "/health")
    if health["camera_mode"] != "mock":
        raise RuntimeError("Student verification requires explicit mock mode")
    suffix = uuid4().hex[:8]
    group = api(
        base,
        "POST",
        "/classes/local",
        {
            "code": f"VERIFY75-{suffix}",
            "name": "Milestone 7.5 synthetic group",
        },
        201,
    )
    subject = api(
        base,
        "POST",
        "/subjects/local",
        {
            "code": f"VERIFY75-{suffix}",
            "name": "Milestone 7.5 synthetic subject",
        },
        201,
    )
    csv_text = (
        "student_id,name,email\n"
        f"VERIFY75-{suffix}-001,Verification Student One,\n"
        f"VERIFY75-{suffix}-002,Verification Student Two,\n"
    )
    preview = api(
        base,
        "POST",
        "/students/local/import/preview",
        {
            "csv_text": csv_text,
            "class_refs": [group["id"]],
        },
    )
    assert preview["valid"]
    committed = api(
        base,
        "POST",
        "/students/local/import/commit",
        {
            "preview_id": preview["preview_id"],
        },
    )
    assert (
        api(
            base,
            "POST",
            "/students/local/import/commit",
            {
                "preview_id": preview["preview_id"],
            },
        )
        == committed
    )
    students = api(base, "GET", f"/students/local?class_ref={group['id']}")["items"]
    assert len(students) == 2
    key = resolve_key(load_template("demo-v1"), None)
    exam = api(
        base,
        "POST",
        "/exams/local",
        {
            "title": "Milestone 7.5 synthetic exam",
            "template_id": "demo-v1",
            "answer_key": key,
            "subject_ref": subject["id"],
            "due_at": "2020-01-01T00:00:00+00:00",
            "question_topics": {"q1": ["Energy"]},
        },
        201,
    )
    assignments = api(
        base,
        "POST",
        f"/assessments/local/{exam['assessment_ref']}/assignments",
        {
            "expected_revision": 1,
            "class_refs": [group["id"]],
            "student_refs": [students[0]["id"]],
        },
    )["items"]
    assert len(assignments) == 2
    report = api(
        base,
        "POST",
        "/grade?sample=demo-perfect",
        {
            "exam_id": exam["id"],
            "student_ref": students[0]["id"],
        },
    )
    capture = report["capture_id"]
    original = request(base, "GET", f"/submissions/local/{capture}")
    state = api(base, "GET", f"/submissions/local/{capture}/state")
    reviewed = api(
        base,
        "POST",
        f"/submissions/local/{capture}/reviews",
        {
            "expected_revision": state["revision"],
            "reason": "Synthetic review verification",
            "scores": {f"q{i}": 1 if i <= 8 else 0 for i in range(1, 11)},
        },
    )
    assert len(reviewed["grading_revisions"]) == 2
    assert original == request(base, "GET", f"/submissions/local/{capture}")
    raw = request(base, "GET", f"/grade/{capture}/images/raw")
    return {
        "student_ids": [s["id"] for s in students],
        "exam_id": exam["id"],
        "capture_id": capture,
        "original_sha256": hashlib.sha256(original).hexdigest(),
        "raw_sha256": hashlib.sha256(raw).hexdigest(),
        "grading_total_ms": report["total_ms"],
        "review_revision": reviewed["revision"],
    }


def verify(base: str, snapshot: dict) -> None:
    first, second = snapshot["student_ids"]
    for ref, expected in ((first, 80), (second, 0)):
        progress = api(base, "GET", f"/students/local/{ref}/progress")
        assert progress["average_percentage"] == expected, progress
        assert len(progress["exams"]) == 1
    capture = snapshot["capture_id"]
    for path, key in (
        (f"/submissions/local/{capture}", "original_sha256"),
        (f"/grade/{capture}/images/raw", "raw_sha256"),
    ):
        assert hashlib.sha256(request(base, "GET", path)).hexdigest() == snapshot[key]
    state = api(base, "GET", f"/submissions/local/{capture}/state")
    assert state["revision"] == snapshot["review_revision"]
    assert len(state["grading_revisions"]) == 2
    sheet = request(base, "GET", f"/students/local/{first}/sheet")
    assert b"data:image/png;base64," in sheet
    assert b"Verification Student One" in sheet
    csv_data = request(base, "GET", f"/students/local/{first}/progress.csv")
    assert b"80.0" in csv_data


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8001")
    parser.add_argument(
        "--snapshot", type=Path, default=Path("data/phase75-verification/snapshot.json")
    )
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.verify_only:
        snapshot = json.loads(args.snapshot.read_text())
    else:
        snapshot = create(args.url)
        args.snapshot.parent.mkdir(parents=True, exist_ok=True)
        args.snapshot.write_text(json.dumps(snapshot, indent=2) + "\n")
    verify(args.url, snapshot)
    print(
        json.dumps(
            {"passed": True, "snapshot": str(args.snapshot), **snapshot}, indent=2
        )
    )


if __name__ == "__main__":
    main()
