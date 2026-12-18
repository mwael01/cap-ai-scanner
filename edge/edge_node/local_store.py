"""Offline SQLite records and JPEGs, committed together without filesystem orphans."""

import hashlib
import json
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from typing import Any
from uuid import uuid4

from edge_node.cloud_store import CloudStore
from edge_node.grading_timing import ai_timing, measured_grading_ms
from edge_node.layout import (
    CreateExamRequest,
    GradeRequest,
    Template,
    load_template,
    resolve_key,
)
from edge_node.paper_store import PaperStore
from edge_node.roster_import import ImportStore
from edge_node.rubric_sync import normalize
from edge_node.student_models import StudentError
from edge_node.student_progress import ProgressStore
from edge_node.student_schema import (
    migrate_v1,
    objective_definitions,
    paper_question_definitions,
)
from edge_node.student_store import StudentStore
from edge_node.sync_store import SyncStore

SCHEMA_VERSION = 2
SCHEMA = """
CREATE TABLE local_exams (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    template_id TEXT NOT NULL,
    template_json TEXT NOT NULL,
    answer_key_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE local_submissions (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    exam_id TEXT NOT NULL REFERENCES local_exams(id),
    student_id TEXT,
    created_at TEXT NOT NULL,
    camera_mode TEXT NOT NULL,
    demo_sample TEXT,
    objective_score REAL NOT NULL,
    objective_max_score REAL NOT NULL,
    needs_review INTEGER NOT NULL,
    sync_status TEXT NOT NULL DEFAULT 'pending'
        CHECK(sync_status IN ('pending','synced')),
    report_json TEXT NOT NULL
);
CREATE INDEX submissions_exam_sequence ON local_submissions(exam_id, sequence);
CREATE INDEX submissions_sync ON local_submissions(sync_status);
CREATE TABLE local_question_results (
    submission_id TEXT NOT NULL REFERENCES local_submissions(id),
    question_id TEXT NOT NULL,
    status TEXT NOT NULL,
    awarded_points REAL NOT NULL,
    max_points REAL NOT NULL,
    result_json TEXT NOT NULL,
    PRIMARY KEY(submission_id, question_id)
);
CREATE TABLE local_images (
    submission_id TEXT NOT NULL REFERENCES local_submissions(id),
    name TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    jpeg BLOB NOT NULL,
    PRIMARY KEY(submission_id, name)
);
"""


class StorageError(RuntimeError):
    """Persistence failed; callers must not claim a successfully saved scan."""


class UnknownExamError(LookupError):
    """Requested saved exam does not exist."""


def compact(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def exam_snapshot(
    template: Template, key: dict[str, str], title: str | None = None
) -> dict:
    snapshot = {"template": template.model_dump(), "answer_key": key}
    return {
        "id": hashlib.sha256(compact(snapshot).encode()).hexdigest()[:32],
        "title": title or f"{template.title} ({template.id})",
        "template_id": template.id,
        "created_at": datetime.now(UTC).isoformat(),
        **snapshot,
    }


class LocalStore(
    StudentStore, ImportStore, ProgressStore, SyncStore, PaperStore, CloudStore
):
    def __init__(self, path: Path, min_free_mb: int = 128) -> None:
        self.path = path
        self.min_free_mb = min_free_mb
        self._lock = RLock()
        self._initialized = False
        self._last_error: str | None = None
        self._migration_backup: str | None = None

    def _raw_connection(self) -> sqlite3.Connection:
        # A concurrent sync can hold the writer lock for several SD-card flushes.
        db = sqlite3.connect(self.path, timeout=2.0, isolation_level="IMMEDIATE")
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            return db
        except Exception:
            db.close()
            raise

    def initialize(self) -> None:
        with self._lock:
            if self._initialized:
                return
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with closing(self._raw_connection()) as db:
                    version = db.execute("PRAGMA user_version").fetchone()[0]
                    if version not in (0, 1, SCHEMA_VERSION):
                        raise StorageError(
                            f"Unsupported local database version: {version}"
                        )
                    if version == 0:
                        tables = db.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' "
                            "AND name NOT LIKE 'sqlite_%'"
                        ).fetchall()
                        if tables:
                            raise StorageError(
                                "Refusing to replace an unrecognized database"
                            )
                    mode = db.execute("PRAGMA journal_mode=WAL").fetchone()[0]
                    if mode != "wal":
                        raise StorageError("Local storage requires SQLite WAL mode")
                    if version == 0:
                        db.executescript(
                            "BEGIN IMMEDIATE;"
                            + SCHEMA
                            + "PRAGMA user_version=1; COMMIT;"
                        )
                        version = 1
                    if version == 1:
                        self._migration_backup = str(
                            migrate_v1(db, self.path, self.min_free_mb)
                        )
                    self.ensure_sync_tables(db)
                    self.ensure_paper_tables(db)
                    self.ensure_cloud_tables(db)
                    db.executescript("""
                    CREATE TABLE IF NOT EXISTS written_rubrics(
                      exam_id TEXT PRIMARY KEY REFERENCES local_exams(id),
                      refs TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS local_rubrics(
                      id TEXT PRIMARY KEY REFERENCES local_exams(id),
                      refs_json TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
                      sync_status TEXT NOT NULL DEFAULT 'pending');
                    CREATE VIEW IF NOT EXISTS enabled_rubrics AS
                      SELECT id AS exam_id, refs_json AS refs FROM local_rubrics
                      WHERE refs_json!='{}';
                    CREATE TABLE IF NOT EXISTS local_grade_timings(
                      revision_id TEXT PRIMARY KEY
                        REFERENCES local_grading_revisions(id) ON DELETE CASCADE,
                      total_ms REAL NOT NULL CHECK(total_ms>=0));
                    CREATE TABLE IF NOT EXISTS written_jobs(
                      base TEXT PRIMARY KEY REFERENCES local_grading_revisions(id),
                      refs TEXT NOT NULL, attempts INTEGER DEFAULT 0,
                      retry_at REAL DEFAULT 0);
                    DROP TRIGGER IF EXISTS queue_written;
                    CREATE TRIGGER IF NOT EXISTS queue_written_v2
                    AFTER UPDATE OF active_grading_revision_ref ON local_submissions
                    WHEN NEW.grading_status='pending_heavy_ai'
                    AND NEW.active_grading_revision_ref IS NOT
                        OLD.active_grading_revision_ref
                    BEGIN
                      INSERT OR IGNORE INTO written_jobs(base, refs)
                      SELECT r.id,w.refs FROM local_grading_revisions r
                      JOIN enabled_rubrics w ON w.exam_id=r.exam_id
                      WHERE r.id=NEW.active_grading_revision_ref
                      AND r.source='automated' AND r.finalized_at IS NULL;
                    END;
                    """)
                    # Preserve the original table as upgrade evidence. Disabled
                    # settings remain versioned tombstones and cannot be revived.
                    for row in db.execute(
                        "SELECT exam_id,refs FROM written_rubrics WHERE NOT EXISTS "
                        "(SELECT 1 FROM local_rubrics WHERE id=exam_id)"
                    ).fetchall():
                        db.execute(
                            "INSERT OR IGNORE INTO local_rubrics(id,refs_json) "
                            "VALUES (?,?)",
                            (row["exam_id"], normalize(json.loads(row["refs"]))),
                        )
                    db.execute("SELECT id, report_json FROM local_submissions LIMIT 0")
                    db.commit()
                self._initialized = True
            except (sqlite3.Error, OSError) as exc:
                self._last_error = str(exc)
                raise StorageError(f"Local database unavailable: {exc}") from exc

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        try:
            self.initialize()
            with closing(self._raw_connection()) as db:
                yield db
        except (sqlite3.Error, OSError) as exc:
            self._initialized = False
            self._last_error = str(exc)
            raise StorageError(f"Local database operation failed: {exc}") from exc

    def require_capacity(self, payload_bytes: int = 0) -> None:
        self.initialize()
        try:
            available = shutil.disk_usage(self.path.parent).free
        except OSError as exc:
            raise StorageError("Cannot measure local storage capacity") from exc
        # Allow room for the database, WAL, and checkpoint, plus a small margin.
        required = self.min_free_mb * 1024**2 + payload_bytes * 3 + 65536
        if available < required:
            raise StorageError("Local disk reserve reached; free space before grading")

    def status(self) -> dict:
        try:
            with self.connection() as db:
                counts = db.execute(
                    "SELECT COUNT(*) total, "
                    "COALESCE(SUM(sync_status='pending'),0) pending "
                    "FROM local_submissions"
                ).fetchone()
                exams = db.execute("SELECT COUNT(*) FROM local_exams").fetchone()[0]
            self.require_capacity()
            return {
                "available": True,
                "mode": "local_only",
                "schema_version": SCHEMA_VERSION,
                "submissions": counts["total"],
                "exams": exams,
                "pending_sync": counts["pending"],
                "cloud_sync": "available",
                "database_mb": round(self.path.stat().st_size / 1024**2, 2),
                "free_mb": round(shutil.disk_usage(self.path.parent).free / 1024**2, 1),
                "min_free_mb": self.min_free_mb,
                "last_error": self._last_error,
                "migration_backup": self._migration_backup,
                "detail": None,
            }
        except (StorageError, OSError) as exc:
            return {
                "available": False,
                "mode": "local_only",
                "detail": str(exc),
                "cloud_sync": "available",
            }

    @staticmethod
    def _insert_exam(db: sqlite3.Connection, exam: dict) -> None:
        db.execute(
            "INSERT OR IGNORE INTO local_exams "
            "(id,title,template_id,template_json,answer_key_json,created_at) "
            "VALUES (?,?,?,?,?,?)",
            (
                exam["id"],
                exam["title"],
                exam["template_id"],
                compact(exam["template"]),
                compact(exam["answer_key"]),
                exam["created_at"],
            ),
        )
        StudentStore.ensure_exam(db, exam)

    def create_exam(
        self,
        template: Template,
        key: dict[str, str],
        title: str,
        options: CreateExamRequest | None = None,
        written_refs: dict | None = None,
    ) -> dict:
        self.require_capacity()
        exam = exam_snapshot(template, key, title)
        exam["id"] = uuid4().hex
        if options is not None:
            exam.update(
                options.model_dump(
                    include={
                        "assessment_ref",
                        "subject_ref",
                        "due_at",
                        "allow_points_change",
                    }
                )
            )
            active = objective_definitions(exam["template"], options.question_topics)
            crops = {c.id: c for c in template.crops}
            for written in options.written_questions:
                if written.id not in crops or crops[written.id].kind == "student_id":
                    raise StudentError(
                        "Written question must refer to a handwriting crop"
                    )
                active.append(
                    {
                        "id": written.id,
                        "kind": crops[written.id].kind,
                        "max_points": written.max_points,
                        "topics": options.question_topics.get(written.id, []),
                    }
                )
            if len({q["id"] for q in active}) != len(active):
                raise StudentError("Active question IDs must be unique")
            if not set(options.question_topics) <= {q["id"] for q in active}:
                raise StudentError("Topic labels must refer to active questions")
            exam["active_questions"] = paper_question_definitions(
                exam["template"], active
            )
        with self.write() as db:
            self._insert_exam(db, exam)
            if written_refs:
                db.execute(
                    "INSERT INTO local_rubrics(id,refs_json) VALUES (?,?)",
                    (exam["id"], normalize(written_refs)),
                )
        return self.get_exam(exam["id"])

    @staticmethod
    def _exam(row: sqlite3.Row) -> dict:
        template = json.loads(row["template_json"])
        return {
            "id": row["id"],
            "title": row["title"],
            "template_id": row["template_id"],
            "created_at": row["created_at"],
            "template": template,
            "answer_key": json.loads(row["answer_key_json"]),
            "assessment_ref": row["assessment_ref"],
            "version_number": row["version_number"],
            "active_questions": paper_question_definitions(
                template, json.loads(row["active_questions_json"])
            ),
        }

    def get_exam(self, exam_id: str) -> dict | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT * FROM local_exams WHERE id=?", (exam_id,)
            ).fetchone()
        return None if row is None else self._exam(row)

    def list_exams(self, limit: int, offset: int) -> dict:
        with self.connection() as db:
            rows = db.execute(
                """
SELECT id, title, template_id, created_at, assessment_ref,
version_number FROM local_exams
"""
                "ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",
                (limit + 1, offset),
            ).fetchall()
        return {
            "items": [dict(row) for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None,
        }

    def save(self, report: dict, images: dict[str, bytes], exam: dict) -> None:
        self.require_capacity(sum(len(value) for value in images.values()))
        with self.connection() as db, db:
            self._save(db, report, images, exam)

    def _save(
        self, db: sqlite3.Connection, report: dict, images: dict[str, bytes], exam: dict
    ) -> None:
        grading = report["grading"]
        self._insert_exam(db, exam)
        db.execute(
            "INSERT INTO local_submissions "
            "(id,exam_id,student_id,created_at,camera_mode,demo_sample,objective_score,"
            "objective_max_score,needs_review,report_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                report["capture_id"],
                exam["id"],
                report["student_id"],
                report["captured_at"],
                report["camera_mode"],
                report["demo_sample"],
                grading["objective_score"],
                grading["objective_max_score"],
                int(grading["needs_review"]),
                compact(report),
            ),
        )
        for answer in grading["answers"]:
            db.execute(
                "INSERT INTO local_question_results VALUES (?,?,?,?,?,?)",
                (
                    report["capture_id"],
                    answer["question_id"],
                    answer["status"],
                    answer["awarded_points"],
                    answer["max_points"],
                    compact(answer),
                ),
            )
        for name, data in images.items():
            db.execute(
                "INSERT INTO local_images VALUES (?,?,?,?)",
                (
                    report["capture_id"],
                    name,
                    hashlib.sha256(data).hexdigest(),
                    data,
                ),
            )
        self.record_student_state(db, report, exam)

    def get_submission(self, submission_id: str | None = None) -> dict | None:
        with self.connection() as db:
            row = (
                db.execute(
                    "SELECT report_json FROM local_submissions "
                    "ORDER BY sequence DESC LIMIT 1"
                ).fetchone()
                if submission_id is None
                else db.execute(
                    "SELECT report_json FROM local_submissions WHERE id=?",
                    (submission_id,),
                ).fetchone()
            )
        return None if row is None else json.loads(row[0])

    def active_scores(self, ids: list[str]) -> dict[str, dict]:
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        with self.connection() as db:
            rows = db.execute(
                f"""
                SELECT s.id,s.grading_status,r.earned_points,r.max_points,
                       CASE WHEN r.source='automated' THEN r.reason END grading_note,
                       t.total_ms AS grading_total_ms,
                       CASE WHEN previous.id IS NOT NULL AND t.total_ms IS NULL
                         THEN (SELECT max(json_extract(p.report_json,'$.captured_at'))
                               FROM local_paper_pages p WHERE p.attempt_ref=s.id)
                       END last_page_at, r.finalized_at AS grade_saved_at,
                       r.answers_json, j.attempts AS ai_attempts,
                       w.exam_id IS NOT NULL AS has_rubric,
                       previous.answers_json AS first_answers
                FROM local_submissions s
                JOIN local_grading_revisions r ON r.id=s.active_grading_revision_ref
                AND s.id=r.submission_ref
                LEFT JOIN local_grade_timings t ON t.revision_id=r.id
                LEFT JOIN written_jobs j ON j.base=r.id
                LEFT JOIN enabled_rubrics w ON w.exam_id=r.exam_id
                LEFT JOIN local_grading_revisions previous
                    ON previous.submission_ref=s.id AND previous.source='automated'
                    AND previous.revision_number=r.revision_number-1
                    AND previous.reason IN ('AI grade · Checking handwriting',
                      'Preliminary AI draft · OCR refinement pending')
                    AND r.source='automated' AND r.reason='AI grade'
                WHERE s.id IN ({placeholders})
            """,
                ids,
            ).fetchall()
        scores = {}
        for row in rows:
            item = dict(row)
            item.update(ai_timing(json.loads(item.pop("answers_json"))))
            last_page = item.pop("last_page_at")
            saved = item.pop("grade_saved_at")
            if last_page and saved:
                try:
                    elapsed = datetime.fromisoformat(saved) - datetime.fromisoformat(
                        last_page
                    )
                    if elapsed.total_seconds() >= 0:
                        item["historical_elapsed_ms"] = round(
                            elapsed.total_seconds() * 1000, 2
                        )
                except (TypeError, ValueError):
                    pass  # Some legacy records have no comparable clock.
            first = item.pop("first_answers")
            if first and "ai_inference_ms" in item:
                initial = ai_timing(json.loads(first)).get("ai_inference_ms")
                if initial is not None:
                    item["recheck_inference_ms"] = item["ai_inference_ms"]
                    item["ai_inference_ms"] = initial
            scores[item.pop("id")] = item
        return scores

    def list_submissions(
        self,
        limit: int,
        before: int | None,
        exam_id: str | None,
        student_ref: str | None = None,
        unassigned: bool = False,
    ) -> dict:
        sql = (
            """
SELECT sequence, id, exam_id, student_id, created_at, camera_mode,
demo_sample,
"""
            "objective_score,objective_max_score,needs_review,sync_status,"
            "student_ref,assignment_ref,identity_status,grading_status,revision,"
            "(SELECT name FROM local_students WHERE id=student_ref) AS student_name,"
            "(SELECT student_code FROM local_students WHERE id=student_ref) "
            "AS student_code,report_json "
            "FROM local_submissions WHERE 1=1"
        )
        args: list = []
        if before is not None:
            sql += " AND sequence < ?"
            args.append(before)
        if exam_id is not None:
            sql += " AND exam_id = ?"
            args.append(exam_id)
        if student_ref is not None:
            sql += " AND student_ref=?"
            args.append(student_ref)
        if unassigned:
            sql += " AND student_ref IS NULL"
        sql += " ORDER BY sequence DESC LIMIT ?"
        args.append(limit + 1)
        with self.connection() as db:
            rows = db.execute(sql, args).fetchall()
        scores = self.active_scores([r["id"] for r in rows[:limit]])
        items = []
        for row in rows[:limit]:
            item = dict(row)
            item.update(scores.get(item["id"], {}))
            item["grading_ms"] = measured_grading_ms(
                json.loads(item.pop("report_json"))
            )
            items.append(item)
        return {
            "items": items,
            "next_before": rows[limit - 1]["sequence"] if len(rows) > limit else None,
        }

    def image(self, submission_id: str, name: str) -> bytes | None:
        with self.connection() as db:
            row = db.execute(
                """
SELECT jpeg, sha256 FROM local_images WHERE submission_id=? AND name=?
""",
                (submission_id, name),
            ).fetchone()
        if row is None:
            return None
        if hashlib.sha256(row["jpeg"]).hexdigest() != row["sha256"]:
            raise StorageError("Stored image checksum failed")
        return row["jpeg"]

    def resolve_exam(
        self, request: GradeRequest
    ) -> tuple[Template, dict[str, str], dict]:
        if request.exam_id is not None:
            exam = self.get_exam(request.exam_id)
            if exam is None:
                raise UnknownExamError("Saved exam does not exist")
            template = Template.model_validate(exam["template"])
            if template.packet:
                with self.connection() as db:
                    self.require_current_paper(db, exam)
            return template, resolve_key(template, exam["answer_key"]), exam
        template = load_template(request.template_id)
        key = resolve_key(template, request.answer_key)
        return template, key, exam_snapshot(template, key)
