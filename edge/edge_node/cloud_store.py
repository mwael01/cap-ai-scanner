"""Small durable outboxes for generated PDFs and remote dashboard requests."""

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from uuid import uuid4

CLOUD_DDL = """
CREATE TABLE IF NOT EXISTS local_file_exports (
 id TEXT PRIMARY KEY, exam_id TEXT NOT NULL REFERENCES local_exams(id),
 storage_path TEXT NOT NULL UNIQUE, pdf BLOB NOT NULL, sha256 TEXT NOT NULL,
 created_at TEXT NOT NULL, sync_status TEXT NOT NULL DEFAULT 'pending'
);
CREATE TABLE IF NOT EXISTS local_remote_requests (
 id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, state TEXT NOT NULL,
 result_json TEXT, published INTEGER NOT NULL DEFAULT 0
);
"""


class CloudStore:
    @staticmethod
    def ensure_cloud_tables(db: sqlite3.Connection) -> None:
        db.executescript(CLOUD_DDL)

    def save_pdf_export(self, exam_id: str, pdf: bytes) -> str:
        self.require_capacity(len(pdf))
        uid = uuid4().hex
        path = f"papers/{exam_id}/{uid}.pdf"
        with self.write() as db:
            db.execute(
                "INSERT INTO local_file_exports VALUES (?,?,?,?,?,?,'pending')",
                (
                    uid,
                    exam_id,
                    path,
                    pdf,
                    hashlib.sha256(pdf).hexdigest(),
                    datetime.now(UTC).isoformat(),
                ),
            )
        return path

    def pending_pdf_exports(self) -> list[dict]:
        with self.connection() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT id,storage_path FROM local_file_exports WHERE "
                    "sync_status='pending'"
                )
            ]

    def pdf_export(self, path: str) -> bytes:
        with self.connection() as db:
            return bytes(
                db.execute(
                    "SELECT pdf FROM local_file_exports WHERE storage_path=?", (path,)
                ).fetchone()[0]
            )

    def acknowledge_pdf(self, uid: str) -> None:
        with self.write() as db:
            db.execute(
                "UPDATE local_file_exports SET sync_status='synced' WHERE id=?", (uid,)
            )

    def remote_request(self, uid: str) -> dict | None:
        with self.connection() as db:
            row = db.execute(
                "SELECT * FROM local_remote_requests WHERE id=?", (uid,)
            ).fetchone()
            return dict(row) if row else None

    def claim_remote_request(self, uid: str, fingerprint: str) -> bool:
        with self.write() as db:
            return (
                db.execute(
                    "INSERT OR IGNORE INTO local_remote_requests(id,fingerprint,state) "
                    "VALUES (?,?,'running')",
                    (uid, fingerprint),
                ).rowcount
                == 1
            )

    def finish_remote_request(self, uid: str, result: dict) -> None:
        with self.write() as db:
            db.execute(
                "UPDATE local_remote_requests SET state='done',result_json=? "
                "WHERE id=?",
                (json.dumps(result, allow_nan=False), uid),
            )

    def publish_remote_request(self, uid: str) -> None:
        with self.write() as db:
            db.execute(
                "UPDATE local_remote_requests SET published=1 WHERE id=?", (uid,)
            )
