"""Tests for Milestone 8 Supabase client, bidirectional sync, and conflict handling."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from fastapi.testclient import TestClient

from edge_node.api import create_app
from edge_node.config import Settings
from edge_node.local_store import LocalStore
from edge_node.student_models import StudentCreate, StudentPatch
from edge_node.supabase_client import (
    RevisionConflictError,
    SupabaseClient,
    SupabaseError,
)
from edge_node.sync_worker import SyncWorker


class FakeSupabaseClient:
    """In-memory PostgREST + exam-scans bucket simulator."""

    def __init__(self) -> None:
        self.tables: dict[str, dict[str, dict]] = {}
        self.bucket_objects: dict[str, bytes] = {}
        self.fail_next: str | None = None

    def fetch_all(self, table: str, **_kwargs) -> list[dict]:
        if self.fail_next:
            msg = self.fail_next
            self.fail_next = None
            raise SupabaseError(msg)
        return [dict(v) for v in self.tables.get(table, {}).values()]

    def fetch_by_field(self, table: str, field: str, value) -> list[dict]:
        return [
            dict(r)
            for r in self.tables.get(table, {}).values()
            if r.get(field) == value
        ]

    @staticmethod
    def _key(table: str, row: dict) -> str:
        if table == "submission_answers":
            return f"{row['submission_id']}:{row['question_id']}"
        if table == "submission_images":
            return f"{row['submission_id']}:{row['name']}"
        if table == "exam_assignment_classes":
            return f"{row['assignment_ref']}:{row['class_ref']}"
        return str(row["id"])

    def upsert_row(self, table: str, row: dict) -> dict:
        if self.fail_next:
            msg = self.fail_next
            self.fail_next = None
            raise SupabaseError(msg)
        store = self.tables.setdefault(table, {})
        k = self._key(table, row)
        store[k] = dict(row)
        return dict(row)

    def update_if_revision(
        self, table: str, entity_id: str, expected_revision: int, patch: dict
    ) -> dict:
        store = self.tables.setdefault(table, {})
        existing = store.get(entity_id)
        if existing is None or int(existing.get("revision", 1)) != expected_revision:
            raise RevisionConflictError(
                f"Revision mismatch on {table}/{entity_id}",
                remote_row=dict(existing) if existing else None,
            )
        store[entity_id] = dict(patch)
        return dict(patch)

    def upload_image(self, storage_path: str, jpeg_bytes: bytes) -> str:
        if self.fail_next:
            msg = self.fail_next
            self.fail_next = None
            raise SupabaseError(msg)
        self.bucket_objects[storage_path] = jpeg_bytes
        return storage_path

    def close(self) -> None:
        pass


class SupabaseClientHttpTests(unittest.TestCase):
    def test_httpx_transport_operations(self) -> None:
        calls: list[tuple[str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append((request.method, request.url.path))
            if request.method == "GET":
                return httpx.Response(200, json=[{"id": "s1", "name": "Amina"}])
            if request.method == "POST" and "/rest/v1/" in request.url.path:
                return httpx.Response(201, json=[json.loads(request.content)])
            if request.method == "PATCH":
                return httpx.Response(200, json=[])
            if request.method == "POST" and "/storage/v1/object/" in request.url.path:
                return httpx.Response(200, json={"Key": "exam-scans/raw/e/s/raw.jpg"})
            return httpx.Response(404)

        client = SupabaseClient(
            "https://example.supabase.co",
            "anon-key",
            transport=httpx.MockTransport(handler),
        )
        self.addCleanup(client.close)

        rows = client.fetch_all("students")
        self.assertEqual(rows, [{"id": "s1", "name": "Amina"}])

        upserted = client.upsert_row("students", {"id": "s1", "name": "Amina"})
        self.assertEqual(upserted["id"], "s1")

        uploaded = client.upload_image("raw/e/s/raw.jpg", b"\xff\xd8\xff\xd9")
        self.assertEqual(uploaded, "raw/e/s/raw.jpg")

        with self.assertRaises(RevisionConflictError) as ctx:
            client.update_if_revision("students", "s1", 99, {"name": "New"})
        self.assertEqual(ctx.exception.remote_row, {"id": "s1", "name": "Amina"})


class SyncWorkerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.settings = Settings(
            _env_file=None,
            mock_camera=True,
            capture_dir=base / "captures",
            local_db_path=base / "scanner.db",
            calibration_dir=base / "calibration",
            display_mode="mock",
            supabase_url="https://example.supabase.co",
            supabase_anon_key="anon-key",
        )
        self.store = LocalStore(self.settings.local_db_path, min_free_mb=0)
        self.store.initialize()
        self.fake = FakeSupabaseClient()
        self.worker = SyncWorker(self.store, self.settings, client=self.fake)

    def tearDown(self) -> None:
        self.worker.close()
        self._tmp.cleanup()

    def test_dependency_ordered_push_and_idempotent_retry(self) -> None:
        app = create_app(self.settings)
        with TestClient(app) as client:
            app.state.sync_worker = self.worker
            s_res = client.post(
                "/students/local",
                json={"student_code": "0012", "name": "Amina Hassan"},
            )
            self.assertEqual(s_res.status_code, 201)
            student = s_res.json()

            grade_res = client.post(
                "/grade?sample=demo-perfect",
                json={"template_id": "demo-v1", "student_ref": student["id"]},
            )
            self.assertEqual(grade_res.status_code, 200)

            first = client.post("/sync/run")
            self.assertEqual(first.status_code, 200)
            body = first.json()
            self.assertTrue(body["ok"])
            self.assertGreaterEqual(body["pushed"], 4)
            self.assertGreaterEqual(body["images_uploaded"], 1)
            self.assertEqual(body["total_pending"], 0)
            self.assertIn(student["id"], self.fake.tables["students"])
            self.assertEqual(len(self.fake.tables["submissions"]), 1)
            self.assertGreaterEqual(len(self.fake.bucket_objects), 1)

            # Second sync is idempotent and uploads nothing extra
            second = client.post("/sync/run").json()
            self.assertTrue(second["ok"])
            self.assertEqual(second["pushed"], 0)
            self.assertEqual(second["images_uploaded"], 0)

    def test_pull_remote_student_and_detect_concurrent_conflict(self) -> None:
        # 1. Remote creates a student and pulls cleanly to local
        self.fake.upsert_row(
            "students",
            {
                "id": "a" * 32,
                "student_code": "0100",
                "name": "Omar Ali",
                "email": None,
                "archived": False,
                "created_at": "2026-11-13T10:00:00+00:00",
                "updated_at": "2026-11-13T10:00:00+00:00",
                "revision": 1,
            },
        )
        res = self.worker.sync_once()
        self.assertTrue(res["ok"])
        self.assertEqual(res["pulled"]["inserted"], 1)
        self.assertEqual(self.store.student("a" * 32)["name"], "Omar Ali")

        # 2. Concurrent edit: edit locally (pending, rev=2) AND remotely (rev=2)
        self.store.patch_student(
            "a" * 32, StudentPatch(expected_revision=1, name="Omar Local")
        )
        self.fake.upsert_row(
            "students",
            {
                "id": "a" * 32,
                "student_code": "0100",
                "name": "Omar Cloud",
                "email": None,
                "archived": False,
                "created_at": "2026-11-13T10:00:00+00:00",
                "updated_at": "2026-11-13T10:05:00+00:00",
                "revision": 2,
            },
        )
        conflict_run = self.worker.sync_once()
        self.assertEqual(conflict_run["conflicts"], 1)
        conflicts = self.store.list_conflicts("open")
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["conflict_type"], "concurrent_edit")
        self.assertEqual(conflicts[0]["local_data"]["name"], "Omar Local")
        self.assertEqual(conflicts[0]["remote_data"]["name"], "Omar Cloud")

        # 3. Resolve using 'edited' and verify next sync pushes cleanly
        resolved = self.store.resolve_conflict(
            conflicts[0]["id"],
            "edited",
            edited_payload={"name": "Omar Merged"},
        )
        self.assertEqual(resolved["status"], "resolved")
        after = self.worker.sync_once()
        self.assertTrue(after["ok"])
        self.assertEqual(after["open_conflicts"], 0)
        self.assertEqual(self.fake.tables["students"]["a" * 32]["name"], "Omar Merged")

    def test_duplicate_student_code_across_uuids_is_flagged_not_merged(self) -> None:
        self.store.create_student(
            StudentCreate(student_code="0077", name="Local Student")
        )
        self.fake.upsert_row(
            "students",
            {
                "id": "b" * 32,
                "student_code": "0077",
                "name": "Remote Student",
                "email": None,
                "archived": False,
                "created_at": "2026-11-13T10:00:00+00:00",
                "updated_at": "2026-11-13T10:00:00+00:00",
                "revision": 1,
            },
        )
        res = self.worker.sync_once()
        self.assertEqual(res["conflicts"], 1)
        conflicts = self.store.list_conflicts("open")
        self.assertEqual(conflicts[0]["conflict_type"], "duplicate_student_code")

    def test_offline_network_error_preserves_pending_queue(self) -> None:
        self.store.create_student(
            StudentCreate(student_code="0099", name="Offline Student")
        )
        self.fake.fail_next = "Network unreachable"
        res = self.worker.sync_once()
        self.assertFalse(res["ok"])
        self.assertIn("Network unreachable", res["error"])
        self.assertEqual(res["pending_counts"]["students"], 1)
