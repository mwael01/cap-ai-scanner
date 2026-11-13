"""Tests for Milestone 10 local dashboard assets and exhibition demo seeder."""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from edge_node.api import create_app
from edge_node.config import Settings
from edge_node.local_store import LocalStore
from edge_node.seed_demo import seed_exhibition_data
from edge_node.student_models import StudentCreate


class Milestone10DashboardTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        root = Path(self._tmp.name)
        self.settings = Settings(
            mock_camera=True,
            capture_dir=root / "captures",
            local_db_path=root / "scanner_local.db",
            calibration_dir=root / "calibration",
            local_min_free_mb=0,
            sync_enabled=False,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_offline_dashboard_assets_served_with_no_store(self) -> None:
        app = create_app(self.settings)
        with TestClient(app) as client:
            html_res = client.get("/local-dashboard")
            self.assertEqual(html_res.status_code, 200)
            self.assertEqual(html_res.headers.get("cache-control"), "no-store")
            html = html_res.text
            self.assertIn("dashboard.js", html)
            self.assertIn('id="roster"', html)
            self.assertIn('id="groups"', html)
            self.assertIn('id="review"', html)
            self.assertIn('id="progress"', html)
            self.assertNotIn("cdn.jsdelivr", html)
            self.assertNotIn("unpkg.com", html)

            dash_js = client.get("/assets/dashboard.js")
            self.assertEqual(dash_js.status_code, 200)
            self.assertIn("roster-workspace.js", dash_js.text)

            js_res = client.get("/assets/roster-workspace.js")
            self.assertEqual(js_res.status_code, 200)
            self.assertEqual(js_res.headers.get("cache-control"), "no-store")
            self.assertIn("initRosterWorkspace", js_res.text)

    def test_seeder_is_idempotent_and_preserves_new_exhibition_data(self) -> None:
        store = LocalStore(self.settings.local_db_path, min_free_mb=0)
        store.initialize()

        first = seed_exhibition_data(store, self.settings, sync_remote=False)
        self.assertEqual(first["seeded_students"], 6)

        # Add a brand new student during the exhibition
        extra = store.create_student(
            StudentCreate(student_code="EXH-99", name="Live Visitor")
        )

        # Re-seeding must not duplicate or remove the new visitor
        second = seed_exhibition_data(store, self.settings, sync_remote=False)
        self.assertEqual(second["seeded_students"], 6)
        students = store.students(limit=50)["items"]
        codes = [s["student_code"] for s in students]
        self.assertEqual(len(codes), 7)
        self.assertIn("EXH-99", codes)
        self.assertEqual(store.student(extra["id"])["name"], "Live Visitor")

        # Verify progress states across seeded students:
        # 0011 Amina: 2 graded exams; 0012 Omar: 1 graded + 1 missing;
        # 0013 Salma: 1 pending (needs_review); 0016 Karim: 1 open + 1 withdrawn
        by_code = {s["student_code"]: s for s in students}
        p_amina = store.progress(by_code["0011"]["id"])
        self.assertEqual(p_amina["counts"]["graded"], 2)

        p_omar = store.progress(by_code["0012"]["id"])
        self.assertEqual(p_omar["counts"]["graded"], 1)
        self.assertEqual(p_omar["counts"]["missing"], 1)

        p_salma = store.progress(by_code["0013"]["id"])
        self.assertEqual(p_salma["counts"]["pending"], 1)

        p_karim = store.progress(by_code["0016"]["id"])
        self.assertEqual(p_karim["counts"]["withdrawn"], 1)

        # Verify unassigned scan is queued and annotated image exists
        unassigned = store.list_submissions(20, None, None, unassigned=True)["items"]
        self.assertEqual(len(unassigned), 1)
        self.assertIsNotNone(store.image(unassigned[0]["id"], "annotated"))

    def test_dashboard_csv_import_link_review_and_exports(self) -> None:
        app = create_app(self.settings)
        with TestClient(app) as client:
            seed_exhibition_data(app.state.store, self.settings, sync_remote=False)

            csv_body = "student_id,name,email\n0090,Ziad Sami,ziad@stem.edu\n"
            prev = client.post(
                "/students/local/import/preview",
                json={"csv_text": csv_body},
            )
            self.assertEqual(prev.status_code, 200)
            pid = prev.json()["preview_id"]
            commit = client.post(
                "/students/local/import/commit",
                json={"preview_id": pid, "link_submission_ids": []},
            )
            self.assertEqual(commit.status_code, 200)

            students = client.get("/students/local?query=0090").json()["items"]
            self.assertEqual(len(students), 1)
            ziad_id = students[0]["id"]

            # QR sheet & CSV progress export
            sheet = client.get(f"/students/local/{ziad_id}/sheet")
            self.assertEqual(sheet.status_code, 200)
            csv_res = client.get(f"/students/local/{ziad_id}/progress.csv")
            self.assertEqual(csv_res.status_code, 200)
            self.assertIn("student_id,name,exam", csv_res.text)

            amina = client.get("/students/local?query=0011").json()["items"][0]
            amina_csv = client.get(f"/students/local/{amina['id']}/progress.csv")
            self.assertEqual(amina_csv.status_code, 200)
            self.assertIn("0011", amina_csv.text)

            # Link unassigned scan & apply teacher correction
            unassigned = client.get("/submissions/local?unassigned=true").json()[
                "items"
            ]
            self.assertEqual(len(unassigned), 1)
            sub_id = unassigned[0]["id"]
            state = client.get(f"/submissions/local/{sub_id}/state").json()

            linked = client.post(
                f"/submissions/local/{sub_id}/student",
                json={
                    "student_ref": ziad_id,
                    "reason": "Dashboard manual link",
                    "expected_revision": state["revision"],
                },
            )
            self.assertEqual(linked.status_code, 200)
            linked_state = linked.json()

            active_rev = next(
                r
                for r in linked_state["grading_revisions"]
                if r["id"] == linked_state["active_grading_revision_ref"]
            )
            scores = {
                a["question_id"]: a["awarded_points"] for a in active_rev["answers"]
            }
            reviewed = client.post(
                f"/submissions/local/{sub_id}/reviews",
                json={
                    "expected_revision": linked_state["revision"],
                    "scores": scores,
                    "feedback": {},
                    "reason": "Verified in local dashboard",
                    "reviewer": "Teacher",
                    "finalize": True,
                },
            )
            self.assertEqual(reviewed.status_code, 200)
            self.assertEqual(reviewed.json()["grading_status"], "final")
