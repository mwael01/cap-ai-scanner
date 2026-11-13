"""Idempotent exhibition demo seeder with deterministic UUIDs and optional sync."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_DNS, uuid5

from edge_node.config import Settings
from edge_node.grading import grade_sheet
from edge_node.layout import load_template
from edge_node.local_store import LocalStore, compact
from edge_node.quality import inspect_quality
from edge_node.student_models import (
    AssignmentRequest,
    MembershipRequest,
    WithdrawRequest,
)
from edge_node.student_schema import objective_definitions
from edge_node.sync_worker import SyncWorker


def _uid(key: str) -> str:
    return uuid5(NAMESPACE_DNS, f"cap-ai-scanner.exhibition.{key}").hex


def _ensure_group(
    store: LocalStore,
    kind: str,
    *,
    key: str,
    code: str,
    name: str,
    academic_year: str = "2026-2027",
) -> str:
    ref = _uid(f"{kind}.{key}")
    table = "local_classes" if kind == "classes" else "local_subjects"
    with store.connection() as db:
        row = db.execute(
            f"SELECT id FROM {table} WHERE id=? OR code=?", (ref, code)
        ).fetchone()
    if row is not None:
        return str(row["id"])

    now = datetime.now(UTC).isoformat()
    with store.write() as db:
        db.execute(
            f"INSERT INTO {table}(id,code,name,academic_year,archived,created_at,"
            "updated_at,revision,sync_status) VALUES (?,?,?,?,0,?,?,1,'pending')",
            (ref, code, name, academic_year, now, now),
        )
    return ref


def _ensure_student(
    store: LocalStore,
    *,
    code: str,
    name: str,
    email: str | None,
) -> dict[str, Any]:
    with store.connection() as db:
        row = db.execute(
            "SELECT * FROM local_students WHERE student_code=?", (code,)
        ).fetchone()
    if row is not None:
        return dict(row)

    ref = _uid(f"student.{code}")
    now = datetime.now(UTC).isoformat()
    with store.write() as db:
        db.execute(
            "INSERT INTO local_students(id,student_code,name,email,archived,"
            "created_at,updated_at,revision,sync_status) "
            "VALUES (?,?,?,?,0,?,?,1,'pending')",
            (ref, code, name, email, now, now),
        )
        created = db.execute(
            "SELECT * FROM local_students WHERE id=?", (ref,)
        ).fetchone()
    return dict(created)


def _ensure_membership(store: LocalStore, student_ref: str, class_ref: str) -> None:
    with store.connection() as db:
        exists = db.execute(
            "SELECT 1 FROM local_enrollments "
            "WHERE student_ref=? AND class_ref=? AND left_at IS NULL",
            (student_ref, class_ref),
        ).fetchone()
    if exists is not None:
        return
    student = store.student(student_ref)
    store.membership(
        student_ref,
        MembershipRequest(
            expected_revision=int(student["revision"]),
            class_ref=class_ref,
            active=True,
        ),
    )


def _ensure_exam(
    store: LocalStore,
    *,
    key: str,
    title: str,
    subject_ref: str,
    due_at: str | None = None,
    closed_at: str | None = None,
) -> dict[str, Any]:
    exam_id = _uid(f"exam.{key}")
    existing = store.get_exam(exam_id)
    if existing is not None:
        return existing

    template = load_template("demo-v1")
    answer_key = {q.id: q.options[0].label for q in template.questions}
    ass_id = _uid(f"assessment.{key}")
    now = datetime.now(UTC).isoformat()
    active_questions = objective_definitions(template.model_dump())

    with store.write() as db:
        db.execute(
            "INSERT INTO local_assessments(id,title,subject_ref,due_at,closed_at,"
            "archived,created_at,updated_at,revision,sync_status) "
            "VALUES (?,?,?,?,?,0,?,?,1,'pending')",
            (ass_id, title, subject_ref, due_at, closed_at, now, now),
        )
        db.execute(
            "INSERT INTO local_exams(id,title,template_id,template_json,"
            "answer_key_json,created_at,assessment_ref,version_number,"
            "active_questions_json) VALUES (?,?,?,?,?,?,?,1,?)",
            (
                exam_id,
                title,
                template.id,
                compact(template.model_dump()),
                compact(answer_key),
                now,
                ass_id,
                compact(active_questions),
            ),
        )
        db.execute(
            "UPDATE local_assessments SET points_exam_id=? WHERE id=?",
            (exam_id, ass_id),
        )
    created = store.get_exam(exam_id)
    assert created is not None
    return created


def _ensure_submission(
    store: LocalStore,
    settings: Settings,
    *,
    key: str,
    sample_name: str,
    exam: dict[str, Any],
    student_ref: str | None,
    student_code: str | None,
) -> str:
    sub_id = _uid(f"submission.{key}")
    if store.get_submission(sub_id) is not None:
        return sub_id

    sample_path = settings.mock_image_dir / f"{sample_name}.jpg"
    raw_bytes = sample_path.read_bytes()

    template = load_template(exam["template_id"])
    inspection = inspect_quality(raw_bytes, settings)
    graded = grade_sheet(raw_bytes, template, exam["answer_key"], inspection)
    images = {"raw": raw_bytes, **graded.images}

    now = datetime.now(UTC).isoformat()
    report: dict[str, Any] = {
        "capture_id": sub_id,
        "captured_at": now,
        "camera_mode": "mock",
        "demo_sample": sample_name,
        "exam_id": exam["id"],
        "assessment_ref": exam["assessment_ref"],
        "student_id": student_code,
        "student_ref": student_ref,
        "identity": {
            "status": "linked" if student_ref else "unassigned",
            "source": "demo-seed" if student_ref else "none",
            "student_ref": student_ref,
            "student_id": student_code,
        },
        "grading": graded.report,
    }
    store.save(report, images, exam)
    return sub_id


def seed_exhibition_data(
    store: LocalStore,
    settings: Settings,
    *,
    sync_remote: bool = False,
) -> dict[str, Any]:
    """Populate deterministic, exhibition-ready demo data idempotently."""
    bio = _ensure_group(
        store, "subjects", key="bio12", code="BIO-12", name="Grade 12 Biology"
    )
    phy = _ensure_group(
        store, "subjects", key="phy12", code="PHY-12", name="Grade 12 Physics"
    )
    cls_a = _ensure_group(
        store, "classes", key="12a", code="12A", name="STEM Section 12A"
    )
    cls_b = _ensure_group(
        store, "classes", key="12b", code="12B", name="STEM Section 12B"
    )

    roster_specs = [
        ("0011", "Amina Hassan", "amina.hassan@stem.edu", [cls_a]),
        ("0012", "Omar Ali", "omar.ali@stem.edu", [cls_a]),
        ("0013", "Salma Nabil", "salma.nabil@stem.edu", [cls_a, cls_b]),
        ("0014", "Youssef Tarek", "youssef.tarek@stem.edu", [cls_b]),
        ("0015", "Mariam Adel", "mariam.adel@stem.edu", [cls_b]),
        ("0016", "Karim Mostafa", "karim.mostafa@stem.edu", [cls_a]),
    ]
    students = {}
    for code, name, email, groups in roster_specs:
        stu = _ensure_student(store, code=code, name=name, email=email)
        students[code] = stu
        for g in groups:
            _ensure_membership(store, stu["id"], g)

    past_due = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    future_due = (datetime.now(UTC) + timedelta(days=7)).isoformat()

    exam_bio = _ensure_exam(
        store,
        key="bio-midterm",
        title="Biology Midterm — Cellular Respiration",
        subject_ref=bio,
        due_at=future_due,
        closed_at=None,
    )
    exam_phy = _ensure_exam(
        store,
        key="phy-quiz1",
        title="Physics Quiz 1 — Kinematics & Optics",
        subject_ref=phy,
        due_at=past_due,
        closed_at=past_due,
    )

    # Assign Biology Midterm to 12A & 12B, Physics Quiz 1 to 12A
    for exam, class_refs in [(exam_bio, [cls_a, cls_b]), (exam_phy, [cls_a])]:
        with store.connection() as db:
            ass = db.execute(
                "SELECT revision FROM local_assessments WHERE id=?",
                (exam["assessment_ref"],),
            ).fetchone()
        store.assign(
            exam["assessment_ref"],
            AssignmentRequest(
                expected_revision=int(ass["revision"]),
                class_refs=class_refs,
                student_refs=[],
            ),
        )

    # Seed submissions:
    # 1) Final perfect scans for Amina (0011) & Omar (0012) on Bio Midterm
    _ensure_submission(
        store,
        settings,
        key="amina-bio",
        sample_name="demo-perfect",
        exam=exam_bio,
        student_ref=students["0011"]["id"],
        student_code="0011",
    )
    _ensure_submission(
        store,
        settings,
        key="omar-bio",
        sample_name="demo-perfect",
        exam=exam_bio,
        student_ref=students["0012"]["id"],
        student_code="0012",
    )
    # 2) Partial scan for Salma (0013) -> needs_review for live correction demo
    _ensure_submission(
        store,
        settings,
        key="salma-bio-review",
        sample_name="demo-partial",
        exam=exam_bio,
        student_ref=students["0013"]["id"],
        student_code="0013",
    )
    # 3) Unassigned scan -> stays in Unassigned Review Queue for live linking demo
    _ensure_submission(
        store,
        settings,
        key="unassigned-bio",
        sample_name="demo-perfect",
        exam=exam_bio,
        student_ref=None,
        student_code=None,
    )
    # 4) Physics Quiz 1: Amina (0011) completed, Omar (0012) missing zero,
    #    Karim (0016) withdrawn
    _ensure_submission(
        store,
        settings,
        key="amina-phy",
        sample_name="demo-perfect",
        exam=exam_phy,
        student_ref=students["0011"]["id"],
        student_code="0011",
    )
    for row in store.assignments(exam_phy["assessment_ref"]):
        if row["student_ref"] == students["0016"]["id"] and not row["withdrawn_at"]:
            store.withdraw(
                row["id"],
                WithdrawRequest(
                    expected_revision=int(row["revision"]),
                    reason="Excused exhibition lab transfer",
                    withdrawn=True,
                ),
            )

    summary: dict[str, Any] = {
        "seeded_students": len(students),
        "classes": 2,
        "subjects": 2,
        "exams": 2,
        "sync_result": None,
    }
    if sync_remote:
        worker = SyncWorker(store, settings)
        try:
            summary["sync_result"] = worker.sync_once()
        finally:
            worker.close()
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sync",
        action="store_true",
        help="Immediately push seeded records and JPEGs to configured Supabase.",
    )
    args = parser.parse_args()
    settings = Settings()
    store = LocalStore(settings.local_db_path, min_free_mb=0)
    store.initialize()
    res = seed_exhibition_data(store, settings, sync_remote=args.sync)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
