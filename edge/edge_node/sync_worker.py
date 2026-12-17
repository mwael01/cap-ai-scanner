"""Bidirectional background and on-demand Supabase sync worker."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from edge_node.config import Settings
from edge_node.local_store import LocalStore
from edge_node.rubric_sync import attach, split_exam
from edge_node.supabase_client import (
    RevisionConflictError,
    SupabaseClient,
    SupabaseError,
)
from edge_node.sync_store import equivalent

PULL_TABLES = (
    "subjects",
    "classes",
    "students",
    "enrollments",
    "assessments",
    "exams",
    "exam_assignments",
    "exam_assignment_classes",
    "submissions",
    "grading_revisions",
    "submission_answers",
    "student_link_events",
)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _storage_path(exam_id: str, submission_id: str, name: str) -> str:
    filename = name if name.endswith(".jpg") else f"{name}.jpg"
    folder = name.removesuffix(".jpg")
    if folder in ("raw", "warped", "annotated"):
        return f"{folder}/{exam_id}/{submission_id}/{filename}"
    return f"crops/{exam_id}/{submission_id}/{filename}"


def _serialize_row(table: str, row: dict[str, Any]) -> dict[str, Any]:
    """Convert SQLite row representation to Supabase PostgREST payload."""
    data = dict(row)
    data.pop("sync_status", None)
    for bool_col in ("archived", "needs_review"):
        if bool_col in data and data[bool_col] is not None:
            data[bool_col] = bool(data[bool_col])
    for json_col in (
        "template_json",
        "answer_key_json",
        "active_questions_json",
        "report_json",
        "answers_json",
        "feedback_json",
        "result_json",
    ):
        if json_col in data and isinstance(data[json_col], str):
            data[json_col] = json.loads(data[json_col])
    return data


class SyncWorker:
    """Coordinates dependency-ordered pushes, pulls, and conflict tracking."""

    def __init__(
        self,
        store: LocalStore,
        settings: Settings,
        *,
        client: SupabaseClient | None = None,
    ) -> None:
        self.store = store
        self.settings = settings
        self._injected_client = client
        self._client: SupabaseClient | None = client
        self._sync_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None

    def is_configured(self) -> bool:
        if self._injected_client is not None:
            return True
        return bool(self.settings.supabase_url and self.settings.supabase_anon_key)

    def _get_client(self) -> SupabaseClient:
        if self._client is None:
            if not self.settings.supabase_url or not self.settings.supabase_anon_key:
                raise SupabaseError("Supabase URL and anon key are not configured.")
            self._client = SupabaseClient(
                self.settings.supabase_url,
                self.settings.supabase_anon_key,
                bucket=self.settings.supabase_bucket,
                timeout_s=self.settings.sync_timeout_s,
            )
        return self._client

    def start(self) -> None:
        if not self.settings.sync_enabled or not self.is_configured():
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="supabase_sync_worker"
        )
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            self._wake_event.clear()
            try:
                self.sync_once()
            except Exception as exc:
                logger.warning("Background Supabase sync failed: {}", exc)
            self._wake_event.wait(self.settings.sync_interval_s)

    def request_sync(self) -> None:
        """Wake the background worker after saving a scan to SQLite."""
        self._wake_event.set()

    def close(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        if self._client is not None and self._injected_client is None:
            self._client.close()
            self._client = None

    def status(self) -> dict[str, Any]:
        summary = self.store.sync_summary()
        return {
            "configured": self.is_configured(),
            "enabled": self.settings.sync_enabled,
            "bucket": self.settings.supabase_bucket,
            "interval_s": self.settings.sync_interval_s,
            **summary,
        }

    def _conflict(self, table: str, row: dict, remote: dict | None) -> None:
        self.store.record_conflict(
            table_name=table,
            entity_id=str(row["id"]),
            conflict_type="remote_revision_mismatch",
            base_revision=(self.store.sync_base(table, str(row["id"])) or {}).get(
                "revision"
            ),
            local_row=row,
            remote_row=remote or {},
            remote_revision=(remote or {}).get("revision"),
        )

    def _push_versioned(
        self, client: SupabaseClient, table: str, row: dict, *, defer: str | None = None
    ) -> bool:
        eid = str(row["id"])
        if self.store.has_open_conflict(table, eid):
            return False
        payload = _serialize_row(table, row)
        if defer:
            payload[defer] = None
        existing = client.fetch_by_field(table, "id", eid)
        remote = existing[0] if existing else None
        try:
            if remote is None:
                client.insert_row(table, payload)
            elif defer:
                base = self.store.sync_base(table, eid)
                if not (
                    (
                        equivalent(table, row, remote)
                        and int(row["revision"]) == int(remote["revision"])
                    )
                    or (
                        base
                        and int(base["revision"]) == int(remote["revision"])
                        and equivalent(table, base, remote)
                    )
                    or (
                        not base and int(remote["revision"]) == int(row["revision"]) - 1
                    )
                ):
                    raise RevisionConflictError("Concurrent remote edit", remote)
                return True  # Keep the old pointer until its new dependency exists.
            elif equivalent(table, payload, remote) and int(payload["revision"]) == int(
                remote["revision"]
            ):
                pass
            else:
                base = self.store.sync_base(table, eid)
                expected = int(base["revision"]) if base else int(row["revision"]) - 1
                if int(remote["revision"]) != expected or (
                    base and not equivalent(table, base, remote)
                ):
                    raise RevisionConflictError("Concurrent remote edit", remote)
                client.update_if_revision(table, eid, expected, payload)
        except RevisionConflictError as exc:
            remote_rows = client.fetch_by_field(table, "id", eid)
            self._conflict(
                table, row, exc.remote_row or (remote_rows[0] if remote_rows else None)
            )
            return False
        if defer:
            self.store.remember_base(table, payload)
        else:
            self.store.acknowledge(table, row)
        return True

    def _push_rubric(self, client: SupabaseClient, row: dict) -> bool:
        eid = row["id"]
        if self.store.has_open_conflict("rubrics", eid) or self.store.has_open_conflict(
            "exams", eid
        ):
            return False
        exams = client.fetch_by_field("exams", "id", eid)
        if not exams:
            return False
        exam, remote = split_exam(exams[0])
        base = self.store.sync_base("rubrics", eid)
        if (
            remote
            and row["revision"] == remote["revision"]
            and equivalent("rubrics", row, remote)
        ):
            self.store.acknowledge("rubrics", row)
            return True
        if (remote or base) and not (
            remote
            and base
            and remote["revision"] == base["revision"]
            and equivalent("rubrics", remote, base)
        ):
            self._conflict("rubrics", row, remote)
            return False
        questions, index = attach(exam, row)
        try:
            client.update_rubric(
                eid, index, remote["revision"] if remote else 0, questions
            )
        except RevisionConflictError:
            # The next pull compares both versions and opens a teacher conflict.
            return False
        self.store.acknowledge("rubrics", row)
        return True

    def _push_immutable(self, client: SupabaseClient, table: str, row: dict) -> bool:
        eid = str(row["id"])
        if self.store.has_open_conflict(table, eid):
            return False
        existing = client.fetch_by_field(table, "id", eid)
        if not existing:
            try:
                client.insert_row(table, _serialize_row(table, row))
            except RevisionConflictError as exc:
                self._conflict(table, row, exc.remote_row)
                return False
        self.store.mark_entity_synced(table, eid)
        return True

    def sync_once(self) -> dict[str, Any]:
        """Retryable dependency-ordered sync; final pointers are acknowledged last."""
        if not self.is_configured():
            return {
                "ok": False,
                "error": "Supabase URL and anon key are not configured.",
                **self.status(),
            }
        if not self._sync_lock.acquire(blocking=False):
            return {
                "ok": False,
                "error": "A sync cycle is already running.",
                "busy": True,
                **self.status(),
            }
        pulled = {"inserted": 0, "updated": 0, "unchanged": 0, "conflicts": 0}
        pushed = images_uploaded = 0
        try:
            client = self._get_client()
            bundle = {table: client.fetch_all(table) for table in PULL_TABLES}
            pulled = self.store.apply_remote_bundle(bundle)
            pending = self.store.pending_for_push()
            deferred = []
            for table in (
                "subjects",
                "classes",
                "students",
                "enrollments",
                "assessments",
            ):
                for row in pending[table]:
                    defer = (
                        "points_exam_id"
                        if table == "assessments" and row.get("points_exam_id")
                        else None
                    )
                    if self._push_versioned(client, table, row, defer=defer):
                        if defer:
                            deferred.append(row)
                        else:
                            pushed += 1
            rubrics = {r["id"]: r for r in pending["rubrics"]}
            for row in pending["exams"]:
                if row["id"] in rubrics:
                    row = _serialize_row("exams", row)
                    row["active_questions_json"], _ = attach(row, rubrics[row["id"]])
                pushed += self._push_immutable(client, "exams", row)
            for row in pending["rubrics"]:
                pushed += self._push_rubric(client, row)
            for row in deferred:
                pushed += self._push_versioned(client, "assessments", row)
            for row in pending["exam_assignments"]:
                pushed += self._push_versioned(client, "exam_assignments", row)
            for row in pending["exam_assignment_classes"]:
                client.upsert_row("exam_assignment_classes", row)
                self.store.mark_entity_synced(
                    "exam_assignment_classes",
                    f"{row['assignment_ref']}:{row['class_ref']}",
                )
                pushed += 1

            accepted = []
            for row in pending["submissions"]:
                if self._push_versioned(
                    client, "submissions", row, defer="active_grading_revision_ref"
                ):
                    accepted.append(row)
            blocked = {row["id"] for row in pending["submissions"]} - {
                row["id"] for row in accepted
            }
            for row in pending["grading_revisions"]:
                if row["submission_ref"] not in blocked:
                    pushed += self._push_immutable(client, "grading_revisions", row)
            for row in pending["question_results"]:
                if row["submission_id"] not in blocked:
                    client.upsert_row(
                        "submission_answers", _serialize_row("submission_answers", row)
                    )
            for row in accepted:
                # Do not clear the outbox until every required revision/answer and
                # active revision reference has reached the server successfully.
                if not self.store.has_open_conflict(
                    "grading_revisions", row.get("active_grading_revision_ref", "")
                ):
                    pushed += self._push_versioned(client, "submissions", row)
            for row in pending["student_link_events"]:
                if row["submission_ref"] not in blocked:
                    pushed += self._push_immutable(client, "student_link_events", row)
            for img in pending["images"]:
                sid, name = str(img["submission_id"]), str(img["name"])
                if sid in blocked:
                    continue
                path = _storage_path(str(img["exam_id"]), sid, name)
                data = self.store.image(sid, name)
                if data is None:
                    raise SupabaseError(f"Local image missing: {sid}/{name}")
                client.upload_image(path, data)
                client.upsert_row(
                    "submission_images",
                    {
                        "submission_id": sid,
                        "name": name,
                        "sha256": img["sha256"],
                        "storage_path": path,
                    },
                )
                self.store.mark_entity_synced(
                    "submission_images", f"{sid}:{name}", fingerprint=img["sha256"]
                )
                images_uploaded += 1
            for image in self.store.pending_paper_images():
                attempt, page, name = image["attempt_ref"], image["page"], image["name"]
                data = self.store.paper_image(attempt, page, name)
                if data is None:
                    raise SupabaseError("Stored paper image is missing")
                path = (
                    f"papers/scans/{image['exam_id']}/{attempt}/page{page}/{name}.jpg"
                )
                client.upload_image(path, data)
                self.store.mark_entity_synced(
                    "paper_images", f"{attempt}:{page}:{name}"
                )
                images_uploaded += 1
            for export in self.store.pending_pdf_exports():
                client.upload_object(
                    export["storage_path"],
                    self.store.pdf_export(export["storage_path"]),
                    "application/pdf",
                )
                self.store.acknowledge_pdf(export["id"])
            self.store.set_sync_meta("last_sync_at", _now_iso())
            self.store.set_sync_meta("metadata_complete", "true")
            self.store.set_sync_meta("last_error", "")
            return {
                "ok": True,
                "pulled": pulled,
                "pushed": pushed,
                "images_uploaded": images_uploaded,
                "conflicts": pulled["conflicts"],
                **self.status(),
            }
        except (SupabaseError, ValueError, RuntimeError) as exc:
            self.store.set_sync_meta("last_error", str(exc))
            logger.warning("Supabase sync cycle error: {}", exc)
            return {
                "ok": False,
                "error": str(exc),
                "pulled": pulled,
                "pushed": pushed,
                "images_uploaded": images_uploaded,
                **self.status(),
            }
        finally:
            self._sync_lock.release()
