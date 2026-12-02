"""Durable bounded raw-capture queue, independent of the schema-v2 student DB."""

import hashlib
import json
import os
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from uuid import uuid4

from edge_node.camera import CapturedImage
from edge_node.local_store import StorageError


class QueueFull(StorageError):
    """The bounded pending queue has no free slot."""


class CaptureQueue:
    def __init__(self, root: Path, limit: int, min_free_mb: int) -> None:
        self.root = root
        self.limit = limit
        self.min_free_mb = min_free_mb
        self.lock = Lock()
        self.root.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, state TEXT NOT NULL,
                    metadata TEXT NOT NULL, result TEXT, detail TEXT,
                    started_at TEXT, finished_at TEXT);
                CREATE TABLE IF NOT EXISTS settings(
                    key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS queue_pending ON jobs(state,created_at);
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.root / "capture_queue.db", timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def recover(self) -> None:
        with self.connection() as db:
            db.execute(
                "UPDATE jobs SET state='pending',"
                "detail='Resuming interrupted analysis' "
                "WHERE state='running'"
            )

    def get_setting(self, key: str, default=None):
        with self.connection() as db:
            row = db.execute(
                "SELECT value FROM settings WHERE key=?", (key,)
            ).fetchone()
        return json.loads(row[0]) if row else default

    def set_setting(self, key: str, value) -> None:
        with self.connection() as db:
            db.execute(
                "INSERT OR REPLACE INTO settings VALUES(?,?)", (key, json.dumps(value))
            )

    def require_capacity(self) -> None:
        with self.connection() as db:
            count = db.execute(
                "SELECT COUNT(*) FROM jobs WHERE state IN ('pending','running')"
            ).fetchone()[0]
        if count >= self.limit:
            raise QueueFull(
                "Capture queue is full; remove the sheet and wait for analysis."
            )
        if shutil.disk_usage(self.root).free < self.min_free_mb * 1024**2:
            raise StorageError(
                "Not enough free space to queue a capture. "
                "Earlier captures are preserved."
            )

    def enqueue(self, image: CapturedImage, metadata: dict) -> dict:
        with self.lock:
            self.require_capacity()
            job_id = uuid4().hex
            created_at = datetime.now(UTC).isoformat()
            metadata = {
                **metadata,
                "width": image.width,
                "height": image.height,
                "camera_mode": image.camera_mode,
                "capture_ms": image.capture_ms,
                "sha256": hashlib.sha256(image.jpeg).hexdigest(),
            }
            # Save bytes before publishing the pending job. A crash can leave an
            # orphan image, but can never publish a job referring to a partial JPEG.
            temporary = self.root / f"{job_id}.tmp"
            with temporary.open("xb") as stream:
                stream.write(image.jpeg)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(self.root / f"{job_id}.jpg")
            if hasattr(os, "O_DIRECTORY"):
                directory_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            with self.connection() as db:
                db.execute(
                    "INSERT INTO jobs(id,created_at,state,metadata) "
                    "VALUES(?,?,'pending',?)",
                    (job_id, created_at, json.dumps(metadata)),
                )
                db.execute(
                    "INSERT OR REPLACE INTO settings VALUES('paper_latched','true')"
                )
                db.execute(
                    "INSERT OR REPLACE INTO settings VALUES('latched_paper',?)",
                    (json.dumps(metadata.get("paper_key")),),
                )
            return self.get(job_id)

    def next(self) -> dict | None:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT id FROM jobs WHERE state='pending' ORDER BY created_at LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            db.execute(
                "UPDATE jobs SET state='running',started_at=? WHERE id=?",
                (datetime.now(UTC).isoformat(), row[0]),
            )
        return self.get(row[0])

    def finish(
        self, job_id: str, state: str, result: dict | None, detail: str | None = None
    ) -> None:
        if state not in ("pending", "analyzed", "graded", "review", "failed"):
            raise ValueError("Invalid queue state")
        with self.connection() as db:
            db.execute(
                "UPDATE jobs SET state=?,result=?,detail=?,finished_at=? WHERE id=?",
                (
                    state,
                    json.dumps(result) if result is not None else None,
                    detail,
                    datetime.now(UTC).isoformat() if state != "pending" else None,
                    job_id,
                ),
            )

    @staticmethod
    def record(row: sqlite3.Row) -> dict:
        data = dict(row)
        data["metadata"] = json.loads(data["metadata"])
        data["result"] = json.loads(data["result"]) if data["result"] else None
        return {**data, "raw_url": f"/scanner/jobs/{data['id']}/raw.jpg"}

    def get(self, job_id: str) -> dict | None:
        with self.connection() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self.record(row) if row else None

    def summary(self) -> dict:
        with self.connection() as db:
            counts = dict(
                db.execute("SELECT state,COUNT(*) FROM jobs GROUP BY state").fetchall()
            )
            rows = db.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT 10"
            ).fetchall()
        return {
            "counts": counts,
            "limit": self.limit,
            "jobs": [self.record(row) for row in rows],
        }

    def image(self, job: dict) -> CapturedImage:
        data = (self.root / f"{job['id']}.jpg").read_bytes()
        metadata = job["metadata"]
        if hashlib.sha256(data).hexdigest() != metadata["sha256"]:
            raise StorageError(
                "Queued image checksum failed; original record retained."
            )
        return CapturedImage(
            data,
            metadata["width"],
            metadata["height"],
            metadata["capture_ms"],
            False,
            metadata["camera_mode"],
        )
