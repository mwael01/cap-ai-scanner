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

from edge_node.layout import GradeRequest, Template, load_template, resolve_key

SCHEMA_VERSION = 1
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


class LocalStore:
    def __init__(self, path: Path, min_free_mb: int = 128) -> None:
        self.path = path
        self.min_free_mb = min_free_mb
        self._lock = RLock()
        self._initialized = False
        self._last_error: str | None = None

    def _raw_connection(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=0.25, isolation_level="IMMEDIATE")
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
                    if version not in (0, SCHEMA_VERSION):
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
                            + f"PRAGMA user_version={SCHEMA_VERSION}; COMMIT;"
                        )
                    db.execute("SELECT id, report_json FROM local_submissions LIMIT 0")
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
                "cloud_sync": "not_implemented",
                "database_mb": round(self.path.stat().st_size / 1024**2, 2),
                "free_mb": round(shutil.disk_usage(self.path.parent).free / 1024**2, 1),
                "min_free_mb": self.min_free_mb,
                "last_error": self._last_error,
                "detail": None,
            }
        except (StorageError, OSError) as exc:
            return {
                "available": False,
                "mode": "local_only",
                "detail": str(exc),
                "cloud_sync": "not_implemented",
            }

    @staticmethod
    def _insert_exam(db: sqlite3.Connection, exam: dict) -> None:
        db.execute(
            "INSERT OR IGNORE INTO local_exams VALUES (?,?,?,?,?,?)",
            (
                exam["id"],
                exam["title"],
                exam["template_id"],
                compact(exam["template"]),
                compact(exam["answer_key"]),
                exam["created_at"],
            ),
        )

    def create_exam(self, template: Template, key: dict[str, str], title: str) -> dict:
        self.require_capacity()
        exam = exam_snapshot(template, key, title)
        exam["id"] = uuid4().hex
        with self.connection() as db, db:
            self._insert_exam(db, exam)
        return exam

    @staticmethod
    def _exam(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "title": row["title"],
            "template_id": row["template_id"],
            "created_at": row["created_at"],
            "template": json.loads(row["template_json"]),
            "answer_key": json.loads(row["answer_key_json"]),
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
                "SELECT id,title,template_id,created_at FROM local_exams "
                "ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",
                (limit + 1, offset),
            ).fetchall()
        return {
            "items": [dict(row) for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None,
        }

    def save(self, report: dict, images: dict[str, bytes], exam: dict) -> None:
        self.require_capacity(sum(len(value) for value in images.values()))
        grading = report["grading"]
        with self.connection() as db, db:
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

    def list_submissions(
        self, limit: int, before: int | None, exam_id: str | None
    ) -> dict:
        sql = (
            "SELECT sequence,id,exam_id,student_id,created_at,camera_mode,demo_sample,"
            "objective_score,objective_max_score,needs_review,sync_status "
            "FROM local_submissions WHERE 1=1"
        )
        args: list = []
        if before is not None:
            sql += " AND sequence < ?"
            args.append(before)
        if exam_id is not None:
            sql += " AND exam_id = ?"
            args.append(exam_id)
        sql += " ORDER BY sequence DESC LIMIT ?"
        args.append(limit + 1)
        with self.connection() as db:
            rows = db.execute(sql, args).fetchall()
        return {
            "items": [dict(row) for row in rows[:limit]],
            "next_before": rows[limit - 1]["sequence"] if len(rows) > limit else None,
        }

    def image(self, submission_id: str, name: str) -> bytes | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT jpeg,sha256 FROM local_images WHERE submission_id=? AND name=?",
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
            return template, resolve_key(template, exam["answer_key"]), exam
        template = load_template(request.template_id)
        key = resolve_key(template, request.answer_key)
        return template, key, exam_snapshot(template, key)
