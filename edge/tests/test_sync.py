"""Tests for Milestone 8 Supabase client, bidirectional sync, and conflict handling."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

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
    def upload_object(self, path: str, data: bytes, content_type: str) -> None:
        self.bucket_objects[path] = data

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

    def insert_row(self, table: str, row: dict) -> dict:
        if self._key(table, row) in self.tables.get(table, {}):
            raise RevisionConflictError("Duplicate ID")
        return self.upsert_row(table, row)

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

    def update_rubric(
        self, exam_id: str, index: int, expected: int, questions: list[dict]
    ) -> None:
        exam = self.tables["exams"][exam_id]
        old = exam["active_questions_json"]
        revision = old[index].get("rubric_revision", 0) if index < len(old) else 0
        if revision != expected:
            raise RevisionConflictError("Concurrent rubric edit")
        exam["active_questions_json"] = questions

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

    def test_written_rubric_round_trip_versioning_and_disable(self) -> None:
        from edge_node.layout import CreateExamRequest
        from edge_node.paper_models import PaperCreate, paper_template
        from edge_node.rubric_sync import normalize

        paper = PaperCreate.model_validate(
            dict(
                title="Sync check",
                total_grade=20,
                questions=[dict(kind="true_false", prompt="Is it true?", answer="T")],
                written_questions=[
                    dict(kind="essay", prompt="Explain", points=2),
                    dict(kind="short_answer", prompt="Describe", points=1),
                ],
            )
        )
        template, key = paper_template(paper)
        refs = {
            "q2": dict(
                model_answer="A full explanation",
                criteria=[
                    dict(description="First idea", weight=2),
                    dict(description="Other idea", weight=1),
                ],
            ),
            "q3": dict(
                model_answer="A short response",
                criteria=[dict(description="Correct idea", weight=1)],
            ),
        }
        exam = self.store.create_exam(
            template,
            key,
            paper.title,
            CreateExamRequest(
                title=paper.title, template_id="a4-student-v1", answer_key=key
            ),
            written_refs=refs,
        )
        eid = exam["id"]

        def sync(worker: SyncWorker) -> None:
            result = worker.sync_once()
            self.assertTrue(result["ok"], result)

        sync(self.worker)
        cloud = self.fake.tables["exams"][eid]
        self.assertNotIn("model_answer", str(cloud["template_json"]))
        self.assertEqual(
            [q["max_points"] for q in cloud["active_questions_json"]], [5, 10, 5]
        )
        self.assertEqual(
            cloud["active_questions_json"][1]["written_rubric"]["criteria"],
            refs["q2"]["criteria"],
        )
        fresh = LocalStore(Path(self._tmp.name) / "fresh.db", min_free_mb=0)
        reader = SyncWorker(fresh, self.settings, client=self.fake)
        sync(reader)
        with fresh.connection() as db:
            self.assertEqual(
                db.execute("SELECT refs FROM enabled_rubrics").fetchone()[0],
                normalize(refs),
            )

        def edit(store: LocalStore, value: dict) -> None:
            with store.write() as db:
                db.execute(
                    "UPDATE local_rubrics SET refs_json=?,revision=revision+1,"
                    "sync_status='pending' WHERE id=?",
                    (normalize(value), eid),
                )

        # Simulate the pre-sync database and check persistence after closing it.
        with fresh.write() as db:
            db.execute("DELETE FROM local_rubrics WHERE id=?", (eid,))
            db.execute(
                "INSERT INTO written_rubrics VALUES (?,?)", (eid, normalize(refs))
            )
        upgraded = LocalStore(fresh.path, min_free_mb=0)
        with upgraded.connection() as db:
            self.assertEqual(
                db.execute("SELECT refs FROM enabled_rubrics").fetchone()[0],
                normalize(refs),
            )

        refs["q3"]["model_answer"] = "Updated"
        edit(self.store, refs)
        sync(self.worker)
        self.assertEqual(cloud["active_questions_json"][2]["rubric_revision"], 2)
        edit(fresh, {})
        sync(reader)
        conflict = fresh.list_conflicts()[0]
        self.assertEqual(conflict["table_name"], "rubrics")
        fresh.resolve_conflict(conflict["id"], "local")
        sync(reader)
        sync(self.worker)
        self.assertIsNone(cloud["active_questions_json"][2]["written_rubric"])
        with self.store.connection() as db:
            self.assertIsNone(db.execute("SELECT * FROM enabled_rubrics").fetchone())
        self.assertEqual(self.store.sync_summary()["total_pending"], 0)

    def test_saving_a_score_wakes_the_background_sync_worker(self) -> None:
        settings = self.settings.model_copy(
            update={"sync_enabled": True, "sync_interval_s": 3600}
        )
        app = create_app(settings, hardware_outputs=False)
        worker = SyncWorker(app.state.store, settings, client=self.fake)
        app.state.sync_worker = worker
        cycle_complete = Event()
        sync_once = worker.sync_once

        def observed_cycle() -> dict:
            result = sync_once()
            cycle_complete.set()
            return result

        with patch.object(worker, "sync_once", side_effect=observed_cycle):
            with TestClient(app) as client:
                self.assertTrue(cycle_complete.wait(5))
                cycle_complete.clear()
                response = client.post(
                    "/grade?sample=demo-perfect", json={"template_id": "demo-v1"}
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertTrue(cycle_complete.wait(5))
                saved = response.json()
                remote = self.fake.tables["submissions"][saved["capture_id"]]
                self.assertEqual(
                    remote["objective_score"], saved["grading"]["objective_score"]
                )
                self.assertIn(
                    remote["active_grading_revision_ref"],
                    self.fake.tables["grading_revisions"],
                )
                self.assertEqual(
                    client.get("/submissions/local").json()["items"][0]["sync_status"],
                    "synced",
                )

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

    def test_multiple_offline_edits_use_last_confirmed_revision(self) -> None:
        student = self.store.create_student(
            StudentCreate(student_code="0200", name="Original")
        )
        self.assertTrue(self.worker.sync_once()["ok"])
        self.store.patch_student(
            student["id"], StudentPatch(expected_revision=1, name="Second")
        )
        self.store.patch_student(
            student["id"], StudentPatch(expected_revision=2, name="Third")
        )
        result = self.worker.sync_once()
        self.assertTrue(result["ok"])
        self.assertEqual(result["open_conflicts"], 0)
        self.assertEqual(self.fake.tables["students"][student["id"]]["name"], "Third")

    def test_network_failure_before_active_grade_keeps_submission_pending(self) -> None:
        app = create_app(self.settings, hardware_outputs=False)
        with TestClient(app) as api:
            self.assertEqual(
                api.post(
                    "/grade?sample=demo-perfect", json={"template_id": "demo-v1"}
                ).status_code,
                200,
            )
        original = self.fake.update_if_revision
        failed = False

        def interrupted(table, entity_id, revision, patch):
            nonlocal failed
            if (
                table == "submissions"
                and patch.get("active_grading_revision_ref")
                and not failed
            ):
                failed = True
                raise SupabaseError("Interrupted before final pointer")
            return original(table, entity_id, revision, patch)

        self.fake.update_if_revision = interrupted
        first = self.worker.sync_once()
        self.assertFalse(first["ok"])
        self.assertEqual(first["pending_counts"]["submissions"], 1)
        second = self.worker.sync_once()
        self.assertTrue(second["ok"], second)
        self.assertEqual(second["total_pending"], 0)
        self.assertTrue(
            next(iter(self.fake.tables["submissions"].values()))[
                "active_grading_revision_ref"
            ]
        )

    def test_cloud_teacher_correction_pulls_without_changing_capture_bytes(
        self,
    ) -> None:
        app = create_app(self.settings, hardware_outputs=False)
        with TestClient(app) as api:
            result = api.post(
                "/grade?sample=demo-perfect", json={"template_id": "demo-v1"}
            ).json()
        sid = result["capture_id"]
        self.assertTrue(self.worker.sync_once()["ok"])
        with self.store.connection() as db:
            original_report = db.execute(
                "SELECT report_json FROM local_submissions WHERE id=?", (sid,)
            ).fetchone()[0]
        original_image = self.store.image(sid, "annotated")
        grade = dict(next(iter(self.fake.tables["grading_revisions"].values())))
        grade.update(
            id="d" * 32,
            revision_number=2,
            earned_points=1,
            source="teacher",
            reason="Teacher correction",
        )
        self.fake.upsert_row("grading_revisions", grade)
        submission = self.fake.tables["submissions"][sid]
        submission.update(active_grading_revision_ref=grade["id"], revision=2)
        pulled = self.worker.sync_once()
        self.assertTrue(pulled["ok"], pulled)
        with self.store.connection() as db:
            row = db.execute(
                "SELECT * FROM local_submissions WHERE id=?", (sid,)
            ).fetchone()
            self.assertEqual(row["active_grading_revision_ref"], grade["id"])
            self.assertEqual(row["report_json"], original_report)
        self.assertEqual(self.store.image(sid, "annotated"), original_image)
        self.assertEqual(pulled["total_pending"], 0)

    def test_edit_during_push_stays_in_outbox(self) -> None:
        student = self.store.create_student(
            StudentCreate(student_code="0201", name="Original")
        )
        self.assertTrue(self.worker.sync_once()["ok"])
        self.store.patch_student(
            student["id"], StudentPatch(expected_revision=1, name="Sending")
        )
        original = self.fake.update_if_revision
        edited = False

        def concurrent(table, entity_id, revision, patch):
            nonlocal edited
            if table == "students" and not edited:
                edited = True
                self.store.patch_student(
                    entity_id,
                    StudentPatch(expected_revision=2, name="Changed during upload"),
                )
            return original(table, entity_id, revision, patch)

        self.fake.update_if_revision = concurrent
        self.assertEqual(self.worker.sync_once()["pending_counts"]["students"], 1)
        self.assertTrue(self.worker.sync_once()["ok"])
        self.assertEqual(
            self.fake.tables["students"][student["id"]]["name"], "Changed during upload"
        )

    def test_colliding_teacher_revision_numbers_preserve_both_decisions(self) -> None:
        from uuid import uuid4

        app = create_app(self.settings, hardware_outputs=False)
        with TestClient(app) as api:
            sid = api.post(
                "/grade?sample=demo-perfect", json={"template_id": "demo-v1"}
            ).json()["capture_id"]
        self.assertTrue(self.worker.sync_once()["ok"])
        grade = dict(
            next(
                r
                for r in self.fake.tables["grading_revisions"].values()
                if r["submission_ref"] == sid
            )
        )
        local_id, remote_id = uuid4().hex, uuid4().hex
        local = dict(
            grade,
            id=local_id,
            revision_number=2,
            earned_points=1,
            source="teacher",
            reason="Offline teacher review",
        )
        with self.store.write() as db:
            values = {
                k: json.dumps(v) if k.endswith("_json") else v for k, v in local.items()
            }
            values["sync_status"] = "pending"
            db.execute(
                "INSERT INTO local_grading_revisions ("
                + ",".join(values)
                + ") VALUES ("
                + ",".join("?" for _ in values)
                + ")",
                tuple(values.values()),
            )
            db.execute(
                "UPDATE local_submissions SET active_grading_revision_ref=?,revision=2,"
                "sync_status='pending' WHERE id=?",
                (local_id, sid),
            )
        remote = dict(
            grade,
            id=remote_id,
            revision_number=2,
            earned_points=2,
            source="teacher",
            reason="Cloud teacher review",
        )
        self.fake.upsert_row("grading_revisions", remote)
        self.fake.tables["submissions"][sid].update(
            active_grading_revision_ref=remote_id, revision=2
        )
        result = self.worker.sync_once()
        self.assertTrue(result["ok"], result)
        grade_conflict = next(
            c
            for c in self.store.list_conflicts()
            if c["table_name"] == "grading_revisions"
        )
        self.store.resolve_conflict(grade_conflict["id"], "local")
        result = self.worker.sync_once()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["open_conflicts"], 0)
        self.assertEqual(
            self.fake.tables["submissions"][sid]["active_grading_revision_ref"],
            local_id,
        )
        self.assertEqual(
            self.fake.tables["grading_revisions"][local_id]["revision_number"], 3
        )
        self.assertEqual(
            self.fake.tables["grading_revisions"][remote_id]["revision_number"], 2
        )
        retained = self.store.get_conflict(grade_conflict["id"])
        self.assertEqual(retained["local_data"]["revision_number"], 2)
        self.assertEqual(retained["local_data"]["reason"], "Offline teacher review")


class PaginationTests(unittest.TestCase):
    def test_every_page_is_read_and_publishable_key_is_not_a_bearer(self) -> None:
        def handler(request):
            self.assertNotIn("authorization", request.headers)
            self.assertEqual(request.headers["apikey"], "sb_publishable_test")
            offset = int(request.url.params.get("offset", "0"))
            return httpx.Response(
                200,
                json=[{"id": str(i)} for i in range(offset, min(offset + 500, 1201))],
            )

        with_client = SupabaseClient(
            "https://example.supabase.co",
            "sb_publishable_test",
            transport=httpx.MockTransport(handler),
        )
        self.addCleanup(with_client.close)
        self.assertEqual(len(with_client.fetch_all("students")), 1201)
