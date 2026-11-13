"""Bidirectional background and on-demand Supabase sync worker."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from typing import Any

from loguru import logger

from edge_node.config import Settings
from edge_node.local_store import LocalStore
from edge_node.supabase_client import (
    RevisionConflictError,
    SupabaseClient,
    SupabaseError,
)

PULL_TABLES = (
    "subjects",
    "classes",
    "students",
    "enrollments",
    "assessments",
    "exams",
    "exam_assignments",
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
            try:
                self.sync_once()
            except Exception as exc:
                logger.warning("Background Supabase sync failed: {}", exc)
            self._stop_event.wait(self.settings.sync_interval_s)

    def close(self) -> None:
        self._stop_event.set()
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

    def sync_once(self) -> dict[str, Any]:
        """Run one bidirectional sync cycle (pull + dependency-ordered push)."""
        if not self.is_configured():
            return {
                "ok": False,
                "error": "Supabase URL and anon key are not configured.",
                **self.status(),
            }
        with self._sync_lock:
            client = self._get_client()
            pulled = {"inserted": 0, "updated": 0, "unchanged": 0, "conflicts": 0}
            pushed = 0
            images_uploaded = 0
            conflicts = 0
            try:
                for table in PULL_TABLES:
                    remote_rows = client.fetch_all(table)
                    for r in remote_rows:
                        outcome = self.store.apply_remote_row(table, r)
                        if outcome == "conflict":
                            pulled["conflicts"] += 1
                            conflicts += 1
                        elif outcome in pulled:
                            pulled[outcome] += 1

                pending = self.store.pending_for_push()
                pending_exam_ids = {str(e["id"]) for e in pending["exams"]}
                deferred_assessment_points: list[tuple[str, dict[str, Any]]] = []

                # 1. Versioned metadata tables (support optimistic revision checks)
                for table in (
                    "subjects",
                    "classes",
                    "students",
                    "enrollments",
                    "assessments",
                ):
                    for row in pending[table]:
                        eid = str(row["id"])
                        if self.store.has_open_conflict(table, eid):
                            continue
                        payload = _serialize_row(table, row)
                        defer_points_exam = (
                            table == "assessments"
                            and payload.get("points_exam_id") in pending_exam_ids
                        )
                        if defer_points_exam:
                            full_payload = dict(payload)
                            payload["points_exam_id"] = None
                        try:
                            rev = int(row.get("revision", 1))
                            if rev > 1:
                                try:
                                    client.update_if_revision(
                                        table, eid, rev - 1, payload
                                    )
                                except RevisionConflictError as exc:
                                    if exc.remote_row is None:
                                        client.upsert_row(table, payload)
                                    else:
                                        raise
                            else:
                                client.upsert_row(table, payload)
                            if defer_points_exam:
                                deferred_assessment_points.append((eid, full_payload))
                            else:
                                self.store.mark_entity_synced(table, eid)
                                pushed += 1
                        except RevisionConflictError as exc:
                            self.store.record_conflict(
                                table_name=table,
                                entity_id=eid,
                                conflict_type="remote_revision_mismatch",
                                base_revision=int(row.get("revision", 1)) - 1,
                                local_row=row,
                                remote_row=exc.remote_row or {},
                                remote_revision=(
                                    exc.remote_row.get("revision")
                                    if exc.remote_row
                                    else None
                                ),
                            )
                            conflicts += 1

                # 2. Immutable exam snapshots
                for row in pending["exams"]:
                    eid = str(row["id"])
                    client.upsert_row("exams", _serialize_row("exams", row))
                    self.store.mark_entity_synced("exams", eid)
                    pushed += 1

                # 2b. Link assessments.points_exam_id now that exams exist
                for eid, full_payload in deferred_assessment_points:
                    client.upsert_row("assessments", full_payload)
                    self.store.mark_entity_synced("assessments", eid)
                    pushed += 1

                # 3. Assignments & class links
                for row in pending["exam_assignments"]:
                    eid = str(row["id"])
                    if self.store.has_open_conflict("exam_assignments", eid):
                        continue
                    client.upsert_row(
                        "exam_assignments", _serialize_row("exam_assignments", row)
                    )
                    self.store.mark_entity_synced("exam_assignments", eid)
                    pushed += 1

                for row in pending["exam_assignment_classes"]:
                    eid = f"{row['assignment_ref']}:{row['class_ref']}"
                    client.upsert_row("exam_assignment_classes", dict(row))
                    self.store.mark_entity_synced("exam_assignment_classes", eid)
                    pushed += 1

                # 4. Submissions + answers + grading revisions + link events
                answers_by_sub: dict[str, list[dict[str, Any]]] = {}
                for ans in pending["question_results"]:
                    answers_by_sub.setdefault(str(ans["submission_id"]), []).append(ans)

                for row in pending["submissions"]:
                    sid = str(row["id"])
                    sub_payload = _serialize_row("submissions", row)
                    # active_grading_revision_ref is set after grading_revisions push
                    active_rev_ref = sub_payload.pop(
                        "active_grading_revision_ref", None
                    )
                    sub_payload["active_grading_revision_ref"] = None
                    client.upsert_row("submissions", sub_payload)
                    for ans in answers_by_sub.get(sid, []):
                        client.upsert_row(
                            "submission_answers",
                            _serialize_row("submission_answers", ans),
                        )
                    self.store.mark_entity_synced("submissions", sid)
                    pushed += 1
                    if active_rev_ref:
                        row["_pending_active_rev_ref"] = active_rev_ref

                for row in pending["grading_revisions"]:
                    gid = str(row["id"])
                    client.upsert_row(
                        "grading_revisions", _serialize_row("grading_revisions", row)
                    )
                    self.store.mark_entity_synced("grading_revisions", gid)
                    pushed += 1

                for row in pending["submissions"]:
                    if row.get("_pending_active_rev_ref"):
                        client.upsert_row(
                            "submissions",
                            {
                                "id": row["id"],
                                "exam_id": row["exam_id"],
                                "created_at": row["created_at"],
                                "camera_mode": row["camera_mode"],
                                "objective_score": row["objective_score"],
                                "objective_max_score": row["objective_max_score"],
                                "needs_review": bool(row["needs_review"]),
                                "report_json": (
                                    json.loads(row["report_json"])
                                    if isinstance(row["report_json"], str)
                                    else row["report_json"]
                                ),
                                "active_grading_revision_ref": row[
                                    "_pending_active_rev_ref"
                                ],
                            },
                        )

                for row in pending["student_link_events"]:
                    lid = str(row["id"])
                    client.upsert_row(
                        "student_link_events",
                        _serialize_row("student_link_events", row),
                    )
                    self.store.mark_entity_synced("student_link_events", lid)
                    pushed += 1

                # 5. JPEG uploads to exam-scans
                for img in pending["images"]:
                    sid = str(img["submission_id"])
                    name = str(img["name"])
                    sha256 = str(img["sha256"])
                    path = _storage_path(str(img["exam_id"]), sid, name)
                    client.upload_image(path, bytes(img["jpeg"]))
                    client.upsert_row(
                        "submission_images",
                        {
                            "submission_id": sid,
                            "name": name,
                            "sha256": sha256,
                            "storage_path": path,
                        },
                    )
                    self.store.mark_entity_synced(
                        "submission_images", f"{sid}:{name}", fingerprint=sha256
                    )
                    images_uploaded += 1

                self.store.set_sync_meta("last_sync_at", _now_iso())
                self.store.set_sync_meta("metadata_complete", "true")
                self.store.set_sync_meta("last_error", "")
                return {
                    "ok": True,
                    "pulled": pulled,
                    "pushed": pushed,
                    "images_uploaded": images_uploaded,
                    "conflicts": conflicts,
                    **self.status(),
                }
            except SupabaseError as exc:
                self.store.set_sync_meta("last_error", str(exc))
                logger.warning("Supabase sync cycle error: {}", exc)
                return {
                    "ok": False,
                    "error": str(exc),
                    "pulled": pulled,
                    "pushed": pushed,
                    "images_uploaded": images_uploaded,
                    "conflicts": conflicts,
                    **self.status(),
                }
