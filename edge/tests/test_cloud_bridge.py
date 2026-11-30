"""Remote requests use real API handlers; failures must never replay captures."""

import json
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

import test_sync
from fastapi.testclient import TestClient

from edge_node.api import create_app
from edge_node.cloud_bridge import CloudBridge


class BridgeTests(unittest.TestCase):
    # Reuse the isolated store/client setup, not the inherited test methods.
    def setUp(self):
        test_sync.SyncWorkerTests.setUp(self)
        self.app = create_app(self.settings, hardware_outputs=False)
        self.api = TestClient(self.app)
        self.api.__enter__()
        self.fake.upload_object = self.upload
        self.fake.list_objects = self.list_objects
        self.fake.download_object = lambda path, _limit: self.fake.bucket_objects[path]
        self.bridge = CloudBridge(
            self.store,
            self.settings,
            self.worker,
            client=self.fake,
            local_client=self.api,
        )

    def tearDown(self):
        self.api.__exit__(None, None, None)
        test_sync.SyncWorkerTests.tearDown(self)

    def upload(self, path, data, _content_type):
        self.fake.bucket_objects[path] = data
        return path

    def list_objects(self, prefix, offset=0, search=""):
        return [
            {"name": path.rsplit("/", 1)[-1]}
            for path in sorted(self.fake.bucket_objects)
            if path.startswith(prefix + "/") and search in path.rsplit("/", 1)[-1]
        ][offset : offset + 100]

    def queue(
        self, uid="a" * 32, operation="prepare_paper", payload=None, expired=False
    ):
        body = {
            "id": uid,
            "operation": operation,
            "payload": payload
            if payload is not None
            else {
                "title": "Relay paper",
                "questions": [{"prompt": "True?", "kind": "true_false", "answer": "T"}],
            },
            "expires_at": (
                datetime.now(UTC) + timedelta(minutes=-1 if expired else 5)
            ).isoformat(),
        }
        self.fake.bucket_objects[f"{self.bridge.prefix}/requests/{uid}.json"] = (
            json.dumps(body).encode()
        )
        return uid

    def result(self, uid):
        return json.loads(
            self.fake.bucket_objects[f"{self.bridge.prefix}/results/{uid}.json"]
        )

    def test_replayed_request_creates_exactly_one_paper(self):
        uid = self.queue()
        self.bridge.tick()
        first = self.result(uid)
        self.assertTrue(first["ok"], first)
        self.bridge.tick()
        with self.store.connection() as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM local_exams").fetchone()[0], 1
            )
        self.assertEqual(self.result(uid), first)

    def test_key_correction_syncs_new_version_and_replays_once(self):
        first = self.queue()
        self.bridge.tick()
        exam_id = self.result(first)["data"]["id"]
        uid = self.queue(
            uid="c" * 32,
            operation="change_paper_key",
            payload={
                "exam_id": exam_id,
                "answer_key": {"q1": "F"},
                "reason": "Corrected the key",
            },
        )
        self.bridge.tick()
        response = self.result(uid)
        self.assertTrue(response["ok"], response)
        self.assertTrue(response["data"]["cloud_synced"])
        exam = response["data"]["exam"]
        self.assertEqual(exam["version_number"], 2)
        self.bridge.tick()
        self.assertEqual(self.result(uid), response)
        with self.store.connection() as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM local_exams").fetchone()[0], 2
            )

    def test_expired_capture_is_rejected_without_execution(self):
        uid = self.queue(
            operation="capture", payload={"exam_id": "b" * 32}, expired=True
        )
        self.bridge.tick()
        self.assertFalse(self.result(uid)["ok"])
        self.assertIn("expired", self.result(uid)["error"])
        self.assertEqual(self.store.status()["submissions"], 0)

    def test_restart_does_not_repeat_an_uncertain_operation(self):
        uid = self.queue()
        self.store.claim_remote_request(uid, "interrupted")
        self.bridge.tick()
        self.assertIn("restarted", self.result(uid)["error"])
        with self.store.connection() as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM local_exams").fetchone()[0], 0
            )

    def test_pdf_is_retained_locally_and_in_cloud(self):
        from edge_node.student_models import StudentCreate

        definition = (
            Path(__file__).resolve().parents[2]
            / "templates/exams/stem-capstone-exam.json"
        )
        uid = self.queue(payload=json.loads(definition.read_text(encoding="utf-8")))
        self.bridge.tick()
        paper = self.result(uid)
        self.assertTrue(paper["ok"], paper)
        exam_id = paper["data"]["id"]
        self.assertEqual(paper["data"]["template"]["page_count"], 3)
        self.assertEqual(len(paper["data"]["template"]["crops"]), 3)
        students = [
            self.store.create_student(
                StudentCreate(student_code=f"PDF-{i}", name=f"PDF Student {i}")
            )
            for i in (1, 2)
        ]
        uid = self.queue(
            uid="b" * 32,
            operation="export_pdf",
            payload={"exam_id": exam_id, "student_refs": [s["id"] for s in students]},
        )
        self.bridge.tick()
        result = self.result(uid)
        self.assertTrue(result["ok"], result)
        path = result["data"]["storage_path"]
        self.assertEqual(result["data"]["pages"], 6)
        self.assertTrue(self.fake.bucket_objects[path].startswith(b"%PDF"))
        self.assertIn(b"/Type /Pages /Count 6", self.fake.bucket_objects[path])
        self.assertEqual(self.store.pdf_export(path), self.fake.bucket_objects[path])
        self.assertEqual(self.store.pending_pdf_exports(), [])

    def test_completed_cloud_request_is_not_replayed_after_database_restore(self):
        uid = self.queue()
        response = {"id": uid, "ok": True, "data": {"id": "existing-paper"}}
        self.fake.bucket_objects[f"{self.bridge.prefix}/results/{uid}.json"] = (
            json.dumps(response).encode()
        )
        self.bridge.tick()
        with self.store.connection() as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM local_exams").fetchone()[0], 0
            )
        self.assertEqual(self.result(uid), response)

    def test_cloud_request_execution_requires_explicit_enablement(self):
        settings = self.settings.model_copy(update={"sync_enabled": True})
        self.assertFalse(settings.cloud_bridge_enabled)
        bridge = CloudBridge(
            self.store, settings, self.worker, client=self.fake, local_client=self.api
        )
        bridge.start()
        self.assertIsNone(bridge._thread)
