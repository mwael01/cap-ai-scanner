"""Offline transactions, bounded history reads, recovery, and interrupted writes."""

import json
import select
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from edge_node.api import create_app
from edge_node.config import EDGE_ROOT, Settings
from edge_node.layout import load_template, resolve_key
from edge_node.local_store import LocalStore, StorageError, exam_snapshot


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "scanner_local.db"
        self.store = LocalStore(self.path, min_free_mb=0)
        self.template = load_template("demo-v1")
        self.key = resolve_key(self.template, None)
        self.exam = exam_snapshot(self.template, self.key)

    def submission(self, score: int = 10) -> dict:
        return {
            "capture_id": uuid4().hex,
            "captured_at": "2026-10-29T00:00:00+00:00",
            "camera_mode": "mock",
            "demo_sample": "demo-perfect",
            "student_id": "DEMO-001",
            "exam_id": self.exam["id"],
            "grading": {
                "objective_score": score,
                "objective_max_score": 10,
                "needs_review": False,
                "answers": [
                    {
                        "question_id": "q1",
                        "status": "correct",
                        "awarded_points": 1,
                        "max_points": 1,
                    }
                ],
            },
        }

    def test_all_records_and_images_survive_reopening(self) -> None:
        report = self.submission()
        images = {
            "raw": b"original-jpeg",
            "warped": b"normalized",
            "annotated": b"overlay",
        }
        self.store.save(report, images, self.exam)
        reopened = LocalStore(self.path, min_free_mb=0)
        self.assertEqual(reopened.get_submission(report["capture_id"]), report)
        self.assertEqual(reopened.get_exam(self.exam["id"])["answer_key"], self.key)
        for name, data in images.items():
            self.assertEqual(reopened.image(report["capture_id"], name), data)
        with reopened.connection() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 2)
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM local_question_results").fetchone()[0],
                1,
            )
        self.assertEqual(reopened.status()["pending_sync"], 1)

    def test_failure_midway_rolls_back_exam_scores_and_images(self) -> None:
        self.store.initialize()
        with self.store.connection() as db, db:
            db.execute(
                "CREATE TRIGGER reject_image BEFORE INSERT ON local_images "
                "WHEN NEW.name='warped' BEGIN "
                "SELECT RAISE(ABORT,'injected disk failure'); END"
            )
        with self.assertRaises(StorageError):
            self.store.save(
                self.submission(), {"raw": b"raw", "warped": b"warp"}, self.exam
            )
        with self.store.connection() as db:
            for table in (
                "local_exams",
                "local_submissions",
                "local_question_results",
                "local_images",
            ):
                self.assertEqual(
                    db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0
                )
        with self.store.connection() as db, db:
            db.execute("DROP TRIGGER reject_image")
        self.store.save(self.submission(), {"raw": b"recovered"}, self.exam)
        self.assertEqual(self.store.status()["submissions"], 1)

    def test_locked_writer_is_retryable_and_readers_still_work(self) -> None:
        self.store.initialize()
        with closing(sqlite3.connect(self.path)) as locked:
            locked.execute("BEGIN IMMEDIATE")
            self.assertEqual(self.store.status()["submissions"], 0)
            with self.assertRaises(StorageError):
                self.store.save(self.submission(), {"raw": b"raw"}, self.exam)
            locked.rollback()
        self.store.save(self.submission(), {"raw": b"ok"}, self.exam)
        self.assertEqual(self.store.status()["submissions"], 1)

    def test_low_disk_refuses_writes_without_deleting_history(self) -> None:
        self.store.save(self.submission(), {"raw": b"raw"}, self.exam)
        with patch(
            "edge_node.local_store.shutil.disk_usage",
            return_value=shutil._ntuple_diskusage(100, 100, 0),
        ):
            self.assertFalse(self.store.status()["available"])
            with self.assertRaises(StorageError):
                self.store.save(self.submission(), {"raw": b"raw"}, self.exam)
        self.assertEqual(self.store.status()["submissions"], 1)

    def test_checksum_detects_modified_image_bytes(self) -> None:
        report = self.submission()
        self.store.save(report, {"raw": b"original"}, self.exam)
        with self.store.connection() as db, db:
            db.execute("UPDATE local_images SET jpeg=? WHERE name='raw'", (b"damaged",))
        with self.assertRaisesRegex(StorageError, "checksum"):
            self.store.image(report["capture_id"], "raw")

    def test_schema_versions_and_unrecognized_databases_are_not_overwritten(
        self,
    ) -> None:
        for name, sql in [
            ("future.db", "PRAGMA user_version=99"),
            ("other.db", "CREATE TABLE important (id INTEGER)"),
        ]:
            path = self.root / name
            with closing(sqlite3.connect(path)) as db:
                db.execute(sql)
                db.commit()
            before = path.read_bytes()
            self.assertFalse(LocalStore(path, 0).status()["available"])
            self.assertEqual(path.read_bytes(), before)

    def test_corrupt_database_recovers_when_replaced_with_valid_snapshot(self) -> None:
        self.path.write_bytes(b"corrupt database")
        self.assertFalse(self.store.status()["available"])
        healthy_path = self.root / "healthy.db"
        healthy = LocalStore(healthy_path, 0)
        healthy.initialize()
        shutil.copyfile(healthy_path, self.path)
        self.assertTrue(self.store.status()["available"])
        self.store.save(self.submission(), {"raw": b"ok"}, self.exam)
        self.assertEqual(self.store.status()["submissions"], 1)

    def test_keyset_pagination_is_bounded_and_filtered(self) -> None:
        ids = []
        for i in range(5):
            report = self.submission(score=i)
            self.store.save(report, {"raw": b"bytes"}, self.exam)
            ids.append(report["capture_id"])
        page1 = self.store.list_submissions(2, None, self.exam["id"])
        self.assertEqual([r["id"] for r in page1["items"]], list(reversed(ids))[:2])
        # A new scan cannot shift or duplicate entries in the following page.
        self.store.save(self.submission(), {"raw": b"new"}, self.exam)
        page2 = self.store.list_submissions(2, page1["next_before"], self.exam["id"])
        self.assertEqual([r["id"] for r in page2["items"]], list(reversed(ids))[2:4])
        page3 = self.store.list_submissions(2, page2["next_before"], None)
        self.assertIsNone(page3["next_before"])
        self.assertEqual(len(page3["items"]), 1)
        self.assertNotIn("report_json", page1["items"][0])
        self.assertNotIn("jpeg", page1["items"][0])
        self.assertEqual(self.store.list_submissions(2, None, "f" * 32)["items"], [])
        self.assertEqual(self.store.status()["exams"], 1)

    @unittest.skipUnless(
        sys.platform.startswith("linux"), "Pipe/process crash check uses POSIX select"
    )
    def test_killed_writer_leaves_no_partial_submission_and_next_write_recovers(
        self,
    ) -> None:
        self.store.initialize()
        with self.store.connection() as db, db:
            db.execute(
                "CREATE TRIGGER pause_writer BEFORE INSERT ON local_images "
                "WHEN NEW.name='warped' BEGIN SELECT test_pause(); END"
            )
        fixture = self.root / "payload.json"
        fixture.write_text(json.dumps({"report": self.submission(), "exam": self.exam}))
        child_code = """
import json,sqlite3,sys
from pathlib import Path
from edge_node.local_store import LocalStore
original=sqlite3.connect
def pause():
 print('transaction-paused',flush=True)
 sys.stdin.readline()
 return 0
def connect(*a,**kw):
 db=original(*a,**kw)
 db.create_function('test_pause',0,pause)
 return db
sqlite3.connect=connect
payload=json.loads(Path(sys.argv[2]).read_text())
LocalStore(Path(sys.argv[1]),0).save(payload['report'],{'raw':b'raw','warped':b'warp'},payload['exam'])
"""
        with subprocess.Popen(
            [sys.executable, "-c", child_code, str(self.path), str(fixture)],
            cwd=EDGE_ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as process:
            try:
                ready, _, _ = select.select([process.stdout], [], [], 8)
                self.assertTrue(
                    ready, "Child failed to reach its mid-transaction checkpoint"
                )
                self.assertEqual(
                    process.stdout.readline().strip(), "transaction-paused"
                )
                process.kill()
                process.wait(timeout=5)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
        with self.store.connection() as db, db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            for table in (
                "local_exams",
                "local_submissions",
                "local_question_results",
                "local_images",
            ):
                self.assertEqual(
                    db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0
                )
            db.execute("DROP TRIGGER pause_writer")
        self.store.save(self.submission(), {"raw": b"recovered"}, self.exam)
        self.assertEqual(self.store.status()["submissions"], 1)


class PersistenceApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = Settings(
            _env_file=None,
            mock_camera=True,
            indicator_mode="mock",
            buzzer_enabled=False,
            local_db_path=self.root / "scanner_local.db",
            local_min_free_mb=0,
        )
        self.app = create_app(self.settings)
        self.client = self.enterContext(TestClient(self.app))
        self.key = resolve_key(load_template("demo-v1"), None)

    def create_exam(self):
        response = self.client.post(
            "/exams/local",
            json={
                "title": "Offline science",
                "template_id": "demo-v1",
                "answer_key": self.key,
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_grades_and_reopens_without_dns_or_outbound_sockets(self) -> None:
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("No DNS")) as dns,
            patch(
                "socket.socket.connect", side_effect=AssertionError("No network")
            ) as connect,
        ):
            report = self.client.post("/grade", json={"template_id": "demo-v1"}).json()
            self.assertEqual(report["grading"]["objective_score"], 10)
            with TestClient(create_app(self.settings)) as reopened:
                saved = reopened.get("/grade/latest").json()
                self.assertEqual(saved["capture_id"], report["capture_id"])
                self.assertEqual(
                    reopened.get(saved["images"]["annotated"]).status_code, 200
                )
            dns.assert_not_called()
            connect.assert_not_called()

    def test_saved_exam_student_and_images_survive_new_app_without_network(
        self,
    ) -> None:
        exam = self.create_exam()
        with patch(
            "edge_node.local_store.load_template",
            side_effect=AssertionError("No current-layout read for saved exams"),
        ):
            first = self.client.post(
                "/grade", json={"exam_id": exam["id"], "student_id": "DEMO-42"}
            )
        self.assertEqual(first.status_code, 200, first.text)
        report = first.json()
        self.assertGreater(report["persistence_ms"], 0)
        self.assertGreaterEqual(report["total_ms"], report["processing_ms"])
        self.assertEqual(report["storage"], {"saved": True, "sync_status": "pending"})
        image = self.client.get(report["images"]["annotated"]).content
        # Separate app/connection state reads solely from the database.
        with TestClient(create_app(self.settings)) as restarted:
            archived = restarted.get("/grade/latest").json()
            self.assertEqual(archived["capture_id"], report["capture_id"])
            self.assertEqual(archived["grading"], report["grading"])
            self.assertEqual(archived["student_id"], "DEMO-42")
            self.assertNotIn("indicators", archived)
            self.assertNotIn("total_ms", archived)
            self.assertEqual(
                restarted.get(report["images"]["annotated"]).content, image
            )
            self.assertEqual(
                restarted.get("/exams/local/" + exam["id"]).json()["answer_key"],
                self.key,
            )
            health = restarted.get("/health").json()
            self.assertEqual(health["storage"]["pending_sync"], 1)
            self.assertEqual(health["storage"]["mode"], "local_only")
            self.assertIsNone(health["last_capture"])
            self.assertEqual(
                restarted.get("/submissions/local/" + report["capture_id"]).json(),
                archived,
            )

    def test_failed_storage_has_no_green_or_partial_record_and_retry_recovers(
        self,
    ) -> None:
        with patch.object(
            self.app.state.store, "save", side_effect=StorageError("disk full")
        ):
            failed = self.client.post("/grade", json={"template_id": "demo-v1"})
        self.assertEqual(failed.status_code, 503)
        self.assertEqual(failed.headers["retry-after"], "1")
        self.assertFalse(self.app.state.indicators.snapshot()["green_on"])
        self.assertTrue(self.app.state.indicators.snapshot()["red_on"])
        self.assertEqual(self.client.get("/submissions/local").json()["items"], [])
        self.assertEqual(self.client.get("/grade/latest").status_code, 404)
        self.assertEqual(
            self.client.post("/grade", json={"template_id": "demo-v1"}).status_code, 200
        )
        self.assertEqual(
            self.client.get("/health").json()["runtime"]["counts"]["storage_error"], 1
        )

    def test_low_disk_preflight_skips_capture_and_preserves_quality_endpoints(
        self,
    ) -> None:
        with patch.object(
            self.app.state.store,
            "require_capacity",
            side_effect=StorageError("reserve reached"),
        ):
            with patch("edge_node.camera.MockCamera.capture") as camera:
                self.assertEqual(
                    self.client.post(
                        "/grade", json={"template_id": "demo-v1"}
                    ).status_code,
                    503,
                )
                camera.assert_not_called()
            self.assertEqual(self.client.get("/health").status_code, 503)
            self.assertEqual(self.client.post("/capture").status_code, 200)
        self.assertEqual(self.client.get("/health").status_code, 200)

    def test_rejection_stores_nothing_and_stored_grades_remain_accessible(self) -> None:
        first = self.client.post("/grade", json={"template_id": "demo-v1"}).json()
        for sample in ("demo-blurry", "demo-dark", "demo-missing-marker"):
            self.assertEqual(
                self.client.post(
                    "/grade?sample=" + sample, json={"template_id": "demo-v1"}
                ).status_code,
                422,
            )
        self.assertEqual(len(self.client.get("/submissions/local").json()["items"]), 1)
        self.assertEqual(
            self.client.get("/grade/latest").json()["capture_id"], first["capture_id"]
        )
        self.assertEqual(
            self.client.get("/submissions/local/not-an-id").status_code, 404
        )
        self.assertEqual(
            self.client.get("/grade/not-an-id/images/raw").status_code, 404
        )

    def test_saved_keys_are_immutable_and_bad_requests_never_capture(self) -> None:
        exam = self.create_exam()
        bad_requests = [
            {},
            {"exam_id": exam["id"], "template_id": "demo-v1"},
            {"exam_id": exam["id"], "answer_key": self.key},
            {"exam_id": "not-an-id"},
            {"exam_id": "f" * 32},
            {"template_id": "demo-v1", "student_id": "   "},
        ]
        with patch("edge_node.camera.MockCamera.capture") as camera:
            for request in bad_requests:
                response = self.client.post("/grade", json=request)
                self.assertIn(response.status_code, (404, 422), response.text)
            camera.assert_not_called()
        self.assertEqual(
            self.client.get("/exams/local/" + exam["id"]).json()["answer_key"], self.key
        )
        self.assertEqual(self.client.get("/exams/local/" + "f" * 32).status_code, 404)
        for query in ("?limit=0", "?limit=101", "?before=0", "?exam_id=bad"):
            self.assertEqual(
                self.client.get("/submissions/local" + query).status_code, 422
            )
        self.assertEqual(self.client.get("/exams/local?limit=101").status_code, 422)

    def test_distinct_keys_create_distinct_traceable_exam_snapshots(self) -> None:
        first = self.client.post("/grade", json={"template_id": "demo-v1"}).json()
        second = self.client.post(
            "/grade",
            json={"template_id": "demo-v1", "answer_key": self.key | {"q1": "A"}},
        ).json()
        self.assertEqual(first["grading"]["objective_score"], 10)
        self.assertEqual(second["grading"]["objective_score"], 9)
        self.assertNotEqual(first["exam_id"], second["exam_id"])
        page = self.client.get("/submissions/local?limit=1").json()
        self.assertEqual(page["items"][0]["id"], second["capture_id"])
        self.assertIsNotNone(page["next_before"])
        next_page = self.client.get(
            "/submissions/local?before=" + str(page["next_before"])
        ).json()
        self.assertEqual(next_page["items"][0]["id"], first["capture_id"])
        exams = self.client.get("/exams/local?limit=1").json()
        self.assertIsNotNone(exams["next_offset"])
        self.assertEqual(
            len(self.client.get("/exams/local?offset=1").json()["items"]), 1
        )


if __name__ == "__main__":
    unittest.main()
