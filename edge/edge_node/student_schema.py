"""Additive schema-v1 to v2 migration. Capture JSON and JPEG bytes are immutable."""

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

V2_SCHEMA = """
CREATE TABLE local_students (
 id TEXT PRIMARY KEY, student_code TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
 email TEXT, archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
 sync_status TEXT NOT NULL DEFAULT 'pending'
);
CREATE INDEX students_name ON local_students(name COLLATE NOCASE);
CREATE INDEX students_sync ON local_students(sync_status);
CREATE TABLE local_classes (
 id TEXT PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
 academic_year TEXT, archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
 sync_status TEXT NOT NULL DEFAULT 'pending'
);
CREATE TABLE local_subjects (
 id TEXT PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
 academic_year TEXT, archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
 sync_status TEXT NOT NULL DEFAULT 'pending'
);
CREATE TABLE local_enrollments (
 id TEXT PRIMARY KEY, student_ref TEXT NOT NULL REFERENCES local_students(id),
 class_ref TEXT NOT NULL REFERENCES local_classes(id), joined_at TEXT NOT NULL,
 left_at TEXT, revision INTEGER NOT NULL DEFAULT 1,
 sync_status TEXT NOT NULL DEFAULT 'pending'
);
CREATE UNIQUE INDEX active_membership ON local_enrollments(student_ref,class_ref)
 WHERE left_at IS NULL;
CREATE INDEX memberships_class ON local_enrollments(class_ref,left_at);
CREATE TABLE local_assessments (
 id TEXT PRIMARY KEY, title TEXT NOT NULL,
 subject_ref TEXT REFERENCES local_subjects(id), due_at TEXT, closed_at TEXT,
 archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT
 NULL,
 revision INTEGER NOT NULL DEFAULT 1, sync_status TEXT NOT NULL DEFAULT 'pending',
 points_exam_id TEXT REFERENCES local_exams(id)
);
CREATE INDEX assessments_subject ON local_assessments(subject_ref);
CREATE INDEX assessments_due ON local_assessments(due_at,closed_at);
ALTER TABLE local_exams ADD COLUMN assessment_ref TEXT REFERENCES local_assessments(id);
ALTER TABLE local_exams ADD COLUMN version_number INTEGER NOT NULL DEFAULT 1;
ALTER TABLE local_exams ADD COLUMN active_questions_json TEXT NOT NULL DEFAULT '[]';
CREATE UNIQUE INDEX exam_versions ON local_exams(assessment_ref,version_number);
CREATE TABLE local_exam_assignments (
 id TEXT PRIMARY KEY, assessment_ref TEXT NOT NULL REFERENCES local_assessments(id),
 student_ref TEXT NOT NULL REFERENCES local_students(id), assigned_at TEXT NOT NULL,
 max_points REAL NOT NULL CHECK(max_points>0), withdrawn_at TEXT,
 withdrawal_reason TEXT, origin TEXT NOT NULL DEFAULT 'teacher',
 revision INTEGER NOT NULL DEFAULT 1, sync_status TEXT NOT NULL DEFAULT 'pending',
 UNIQUE(student_ref,assessment_ref)
);
CREATE INDEX assignments_assessment ON local_exam_assignments(assessment_ref);
CREATE TABLE local_exam_assignment_classes (
 assignment_ref TEXT NOT NULL REFERENCES local_exam_assignments(id),
 class_ref TEXT NOT NULL REFERENCES local_classes(id),
 PRIMARY KEY(assignment_ref,class_ref)
);
CREATE INDEX assignment_classes_class ON local_exam_assignment_classes(class_ref);
CREATE TABLE local_grading_revisions (
 id TEXT PRIMARY KEY, submission_ref TEXT NOT NULL REFERENCES local_submissions(id),
 exam_id TEXT NOT NULL REFERENCES local_exams(id), revision_number INTEGER NOT NULL,
 earned_points REAL NOT NULL, max_points REAL NOT NULL CHECK(max_points>0),
 answers_json TEXT NOT NULL, feedback_json TEXT NOT NULL DEFAULT '{}',
 source TEXT NOT NULL CHECK(source IN ('automated','teacher')), reason TEXT,
 reviewer TEXT, created_at TEXT NOT NULL, finalized_at TEXT,
 sync_status TEXT NOT NULL DEFAULT 'pending', UNIQUE(submission_ref,revision_number)
);
CREATE INDEX grading_revisions_exam ON local_grading_revisions(exam_id);
ALTER TABLE local_submissions ADD COLUMN student_ref TEXT REFERENCES local_students(id);
ALTER TABLE local_submissions ADD COLUMN assignment_ref TEXT REFERENCES
 local_exam_assignments(id);
ALTER TABLE local_submissions ADD COLUMN identity_status TEXT NOT NULL DEFAULT
 'unassigned';
ALTER TABLE local_submissions ADD COLUMN grading_status TEXT NOT NULL DEFAULT
 'needs_review';
ALTER TABLE local_submissions ADD COLUMN active_grading_revision_ref TEXT REFERENCES
 local_grading_revisions(id);
ALTER TABLE local_submissions ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
CREATE INDEX submissions_student ON local_submissions(student_ref,exam_id,created_at);
CREATE INDEX submissions_assignment ON local_submissions(assignment_ref);
CREATE INDEX submissions_review ON local_submissions(identity_status,grading_status);
CREATE INDEX submissions_active_grade ON local_submissions(active_grading_revision_ref);
CREATE TABLE local_student_link_events (
 id TEXT PRIMARY KEY, submission_ref TEXT NOT NULL REFERENCES local_submissions(id),
 previous_student_ref TEXT REFERENCES local_students(id),
 student_ref TEXT REFERENCES local_students(id), method TEXT NOT NULL,
 reason TEXT, created_at TEXT NOT NULL, sync_status TEXT NOT NULL DEFAULT 'pending'
);
CREATE INDEX link_events_submission ON local_student_link_events(submission_ref);
CREATE INDEX link_events_previous ON local_student_link_events(previous_student_ref);
CREATE INDEX link_events_student ON local_student_link_events(student_ref);
CREATE TABLE local_import_previews (
 id TEXT PRIMARY KEY, payload_json TEXT NOT NULL, created_at TEXT NOT NULL,
 result_json TEXT
);
"""


def encode(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def objective_definitions(template: dict, topics: dict | None = None) -> list[dict]:
    topics = topics or {}
    return [
        {
            "id": q["id"],
            "kind": q["kind"],
            "max_points": q["points"],
            "topics": topics.get(q["id"], []),
        }
        for q in template["questions"]
    ]


def paper_question_definitions(template: dict, questions: list[dict]) -> list[dict]:
    # Older packet snapshots omitted written definitions even though the printed
    # template recorded them. Recover them without rewriting synced exam versions.
    if not template.get("packet"):
        return questions
    ids = {q["id"] for q in questions}
    return questions + [
        {"id": c["id"], "kind": c["kind"], "max_points": c["points"], "topics": []}
        for c in template["crops"]
        if c["kind"] in ("essay", "short_answer") and c["id"] not in ids
    ]


def initial_revision(db: sqlite3.Connection, report: dict, exam: dict) -> str:
    grading = report["grading"]
    questions = exam.get("active_questions") or objective_definitions(exam["template"])
    mixed = any(q["kind"] not in ("mcq", "true_false") for q in questions)
    final = not mixed and not grading["needs_review"]
    revision_id = uuid4().hex
    now = report["captured_at"]
    db.execute(
        "INSERT INTO local_grading_revisions "
        "(id,submission_ref,exam_id,revision_number,earned_points,max_points,answers_json,"
        "source,created_at,finalized_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            revision_id,
            report["capture_id"],
            exam["id"],
            1,
            grading["objective_score"],
            sum(q["max_points"] for q in questions),
            encode(grading["answers"]),
            "automated",
            now,
            now if final else None,
        ),
    )
    db.execute(
        """
UPDATE local_submissions SET active_grading_revision_ref=?,
grading_status=? WHERE id=?
""",
        (
            revision_id,
            "final" if final else "pending_heavy_ai" if mixed else "needs_review",
            report["capture_id"],
        ),
    )
    return revision_id


def migrate_v1(db: sqlite3.Connection, path: Path, reserve_mb: int) -> Path:
    backup_dir = path.parent / "backups"
    size = path.stat().st_size
    if shutil.disk_usage(path.parent).free < reserve_mb * 1024**2 + size * 2 + 65536:
        raise OSError("Insufficient free space for the schema-v1 backup")
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"{path.stem}-v1-{uuid4().hex}.db"
    try:
        with closing(sqlite3.connect(backup)) as target:
            db.backup(target)
            if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise OSError("Schema-v1 backup integrity check failed")
        # executescript starts the transaction; the remaining data migration and
        # version change use the SAME transaction, with rollback on any failure.
        db.executescript("BEGIN IMMEDIATE;" + V2_SCHEMA)
        for row in db.execute("SELECT * FROM local_exams").fetchall():
            assessment = uuid4().hex
            template = json.loads(row["template_json"])
            questions = objective_definitions(template)
            db.execute(
                """
INSERT INTO local_assessments(id, title, created_at, updated_at) VALUES
(?, ?, ?, ?)
""",
                (assessment, row["title"], row["created_at"], row["created_at"]),
            )
            db.execute(
                """
UPDATE local_exams SET assessment_ref=?, active_questions_json=? WHERE
id=?
""",
                (assessment, encode(questions), row["id"]),
            )
        # Iterate without fetching JPEG BLOBs or all capture reports into memory.
        for row in db.execute("SELECT id,exam_id,report_json FROM local_submissions"):
            examrow = db.execute(
                "SELECT * FROM local_exams WHERE id=?", (row["exam_id"],)
            ).fetchone()
            exam = {
                "id": examrow["id"],
                "template": json.loads(examrow["template_json"]),
                "active_questions": json.loads(examrow["active_questions_json"]),
            }
            initial_revision(db, json.loads(row["report_json"]), exam)
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise OSError("Schema-v2 foreign-key validation failed")
        db.execute("PRAGMA user_version=2")
        db.commit()
    except Exception:
        db.rollback()
        raise
    return backup
