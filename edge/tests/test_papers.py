"""PDF-to-student-grade acceptance with generated multi-page camera fixtures."""

import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import cv2
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from edge_node.api import create_app
from edge_node.camera import CapturedImage
from edge_node.config import Settings
from edge_node.grading import AlignmentError, Calibration, grade_sheet, jpeg
from edge_node.layout import Template, load_template
from edge_node.local_store import LocalStore, StorageError
from edge_node.paper_models import PaperCreate, paper_template
from edge_node.paper_render import render_paper
from edge_node.quality import inspect_quality
from edge_node.sheets import camera_frame, usb_camera_frame
from edge_node.student_identity import read_identity
from edge_node.student_models import StudentCreate

DEFINITION = (
    Path(__file__).resolve().parents[2] / "templates/exams/virtual-science.json"
)


class PaperTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = Settings(
            _env_file=None,
            mock_camera=True,
            sync_enabled=False,
            display_enabled=False,
            local_db_path=self.root / "scanner_local.db",
            capture_dir=self.root / "captures",
            calibration_dir=self.root / "calibration",
            local_min_free_mb=0,
        )
        self.app = create_app(self.settings, hardware_outputs=False)
        self.client = self.enterContext(TestClient(self.app))
        self.store = self.app.state.store
        self.student = self.store.create_student(
            StudentCreate(student_code="0012", name="أحمد محمد / Ahmed")
        )
        self.other = self.store.create_student(
            StudentCreate(student_code="0013", name="Virtual Student Two")
        )
        self.definition = json.loads(DEFINITION.read_text())
        response = self.client.post("/papers/local", json=self.definition)
        self.assertEqual(response.status_code, 201, response.text)
        self.exam = response.json()
        self.template = Template.model_validate(self.exam["template"])
        self.attempt = uuid4().hex
        self.marks = {q: [a] for q, a in self.exam["answer_key"].items()}

    def frame(self, page, *, student=None, attempt=None, marks=None, exam=None):
        pixels = render_paper(
            self.template,
            exam or self.exam["id"],
            student or self.student,
            attempt or self.attempt,
            page,
            self.marks if marks is None else marks,
        )
        return jpeg(camera_frame(pixels, skewed=page % 2 == 0))

    def upload(self, frame, *, exam=None):
        return self.client.post(
            "/api/scan/upload",
            params={"exam_id": exam or self.exam["id"]},
            content=frame,
            headers={"Content-Type": "image/jpeg"},
        )

    def test_out_of_order_interleaved_students_duplicate_and_offline_reopen(self):
        marks = {**self.marks, "q4": ["A"], "q6": ["T"]}
        frame2 = self.frame(2, marks=marks)
        first = self.upload(frame2)
        self.assertEqual(first.status_code, 200, first.text)
        result = first.json()
        self.assertFalse(result["paper_status"]["complete"])
        self.assertEqual(result["paper_status"]["missing_pages"], [1])
        self.assertEqual(self.store.paper_attempts()[0]["received_pages"], [2])
        url = result["images"]["raw"]
        digest = hashlib.sha256(self.client.get(url).content).hexdigest()
        # Repeating a page with different marks retains the first evidence.
        duplicate = self.upload(self.frame(2)).json()
        self.assertTrue(duplicate["paper_status"]["duplicate"])
        self.assertEqual(
            hashlib.sha256(self.client.get(url).content).hexdigest(), digest
        )
        other_attempt = uuid4().hex
        other1 = self.upload(self.frame(1, student=self.other, attempt=other_attempt))
        self.assertEqual(other1.status_code, 200, other1.text)
        assessment = self.store.assessments(100, 0)["items"][0]
        closure = self.client.patch(
            f"/assessments/local/{assessment['id']}",
            json={
                "expected_revision": assessment["revision"],
                "closed_at": "2026-01-01T00:00:00+00:00",
            },
        )
        self.assertEqual(closure.status_code, 200, closure.text)
        reopened = LocalStore(self.settings.local_db_path, 0)
        progress = reopened.progress(self.student["id"])
        self.assertEqual(progress["counts"]["pending"], 1)
        self.assertEqual(progress["counts"]["missing"], 0)
        self.assertIsNone(progress["average_percentage"])
        # New app instance models a restart before the remaining page arrives.
        with TestClient(create_app(self.settings, hardware_outputs=False)) as client:
            response = client.post(
                f"/api/scan/upload?exam_id={self.exam['id']}",
                content=self.frame(1, marks=marks),
            )
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
        self.assertTrue(result["paper_status"]["complete"])
        self.assertEqual(result["grading"]["objective_score"], 5)
        self.assertEqual(result["grading"]["objective_max_score"], 8)
        self.assertEqual(result["capture_id"], self.attempt)
        self.assertEqual(len(result["grading"]["answers"]), 6)
        self.assertEqual(
            self.store.progress(self.student["id"])["average_percentage"], 62.5
        )
        self.assertEqual(self.store.image(self.attempt, "page2_raw"), frame2)
        original = self.store.get_submission(self.attempt)
        again = self.upload(self.frame(1, marks=marks))
        self.assertTrue(again.json()["paper_status"]["duplicate"])
        self.assertEqual(self.store.get_submission(self.attempt), original)
        self.upload(self.frame(2, student=self.other, attempt=other_attempt))
        self.assertEqual(
            self.store.progress(self.other["id"])["average_percentage"], 100
        )
        self.assertEqual(len(self.store.list_submissions(100, None, None)["items"]), 2)

    def test_key_correction_regrades_saved_marks_and_requires_fresh_copy(self):
        for page in (1, 2):
            response = self.upload(self.frame(page))
            self.assertEqual(response.status_code, 200, response.text)
        partial = uuid4().hex
        response = self.upload(self.frame(1, student=self.other, attempt=partial))
        self.assertEqual(response.status_code, 200, response.text)
        old_report = self.store.get_submission(self.attempt)
        old_image = self.store.image(self.attempt, "page1_raw")
        key = dict(self.exam["answer_key"])
        question = self.template.questions[0]
        key[question.id] = next(
            option.label
            for option in question.options
            if option.label != key[question.id]
        )
        endpoint = f"/papers/local/{self.exam['id']}/answer-key"
        body = {"answer_key": key, "reason": "Corrected expected answer"}
        response = self.client.post(endpoint, json=body)
        self.assertEqual(response.status_code, 201, response.text)
        result = response.json()
        self.assertEqual(result["regraded"], 1)
        self.assertEqual(self.client.post(endpoint, json=body).status_code, 409)
        state = self.store.submission_state(self.attempt)
        grade = state["grading_revisions"][-1]
        self.assertEqual(grade["earned_points"], 8 - question.points)
        self.assertEqual(grade["exam_id"], result["exam"]["id"])
        self.assertEqual(self.store.get_submission(self.attempt), old_report)
        self.assertEqual(self.store.image(self.attempt, "page1_raw"), old_image)
        self.assertEqual(self.upload(self.frame(2, attempt=partial)).status_code, 409)
        attempt = next(a for a in self.store.paper_attempts() if a["id"] == partial)
        self.assertTrue(attempt["superseded"])
        self.assertEqual(attempt["received_pages"], [1])
        fresh = uuid4().hex
        exam_id = result["exam"]["id"]
        for page in (1, 2):
            response = self.upload(
                self.frame(page, attempt=fresh, exam=exam_id), exam=exam_id
            )
            self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json()["grading"]["objective_score"], 8 - question.points
        )

    def test_wrong_exam_missing_qr_and_unknown_student_are_rejected(self):
        for frame in (
            self.frame(1, exam=uuid4().hex),
            self.frame(1, student={**self.student, "id": uuid4().hex}),
        ):
            response = self.upload(frame)
            self.assertEqual(response.status_code, 422, response.text)
        pixels = render_paper(
            self.template, self.exam["id"], self.student, self.attempt, 1
        )
        pixels[self.template.qr_zone.slices()] = 255
        response = self.upload(jpeg(camera_frame(pixels)))
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.store.paper_attempts(), [])

    def test_manual_student_mismatch_on_camera_capture_is_rejected(self):
        data = self.frame(1)
        capture = CapturedImage(data, 2592, 1944, 0.0, False, "mock")
        with patch("edge_node.camera.MockCamera.capture", return_value=capture):
            response = self.client.post(
                "/grade",
                json={
                    "exam_id": self.exam["id"],
                    "student_ref": self.other["id"],
                },
            )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.store.paper_attempts(), [])

    def test_completion_failure_rolls_back_page_and_retry_finalizes_once(self):
        self.assertEqual(self.upload(self.frame(1)).status_code, 200)
        with patch.object(
            self.store, "_save", side_effect=StorageError("injected full disk")
        ):
            response = self.upload(self.frame(2))
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.store.paper_attempts()[0]["scanned_pages"], 1)
        self.assertIsNone(self.store.get_submission(self.attempt))
        response = self.upload(self.frame(2))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["paper_status"]["complete"])

    def test_multiple_marks_keep_complete_attempt_pending_teacher_review(self):
        self.upload(self.frame(1, marks={**self.marks, "q1": ["A", "B"]}))
        response = self.upload(self.frame(2))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["grading"]["needs_review"])
        self.assertEqual(
            self.store.submission_state(self.attempt)["grading_status"], "needs_review"
        )
        self.assertEqual(
            self.store.progress(self.student["id"])["counts"]["pending"], 1
        )

    def test_copy_ids_cannot_mix_students_or_other_attempt_pages(self):
        self.upload(self.frame(1))
        response = self.upload(self.frame(2, student=self.other))
        self.assertEqual(response.status_code, 409, response.text)
        second = self.upload(self.frame(2, attempt=uuid4().hex))
        self.assertFalse(second.json()["paper_status"]["complete"])
        self.assertEqual(len(self.store.paper_attempts()), 2)
        self.assertIsNone(self.store.get_submission(self.attempt))

    def test_pdf_downloads_are_real_a4_documents_with_fresh_attempts(self):
        response = self.client.post(
            f"/papers/local/{self.exam['id']}/pdf",
            json={
                "student_refs": [self.student["id"], self.other["id"]],
            },
        )
        self.assertEqual(response.status_code, 200, response.text[:100])
        self.assertEqual(response.headers["content-type"], "application/pdf")
        self.assertEqual(response.headers["x-paper-pages"], "4")
        self.assertIn("attachment;", response.headers["content-disposition"])
        self.assertTrue(response.content.startswith(b"%PDF-1.4"))
        self.assertIn(b"/Count 4", response.content)
        self.assertIn(b"/MediaBox [0 0 595.275591 841.889764]", response.content)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_paper_workspace_assets(self):
        for path in (
            "/exam-papers",
            "/assets/exam-papers.js",
            "/assets/paper-editor.js",
            "/papers/local",
        ):
            self.assertEqual(self.client.get(path).status_code, 200)

    def test_invalid_definitions_and_uploads_do_not_create_records(self):
        for changes in (
            {"title": "   "},
            {"questions_per_page": 5},
            {"questions": [{"prompt": "x", "choices": ["a", "b"], "answer": "A"}]},
        ):
            response = self.client.post(
                "/papers/local", json={**self.definition, **changes}
            )
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.upload(b"not a jpeg").status_code, 422)
        self.assertEqual(self.upload(b"x" * (10 * 1024 * 1024 + 1)).status_code, 413)
        response = self.client.post(
            f"/papers/local/{self.exam['id']}/pdf",
            json={
                "student_refs": [self.student["id"], self.student["id"]],
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_maximum_exam_geometry_remains_bounded_and_blank_page_scores_zero(self):
        body = PaperCreate.model_validate(
            {
                **self.definition,
                "questions": [self.definition["questions"][0]] * 100,
            }
        )
        template, _ = paper_template(body)
        self.assertEqual(template.page_count, 25)
        self.assertEqual(template.questions[-1].page, 25)
        self.assertLess(
            template.questions[-1].bbox.y + template.questions[-1].bbox.height, 2085
        )
        first = self.upload(self.frame(1, marks={}))
        self.assertEqual(first.status_code, 200, first.text)
        second = self.upload(self.frame(2, marks={}))
        self.assertEqual(second.status_code, 200, second.text)
        result = second.json()
        self.assertEqual(result["grading"]["objective_score"], 0)
        self.assertEqual(
            self.store.progress(self.student["id"])["average_percentage"], 0
        )

    def test_qr_payload_sweep_at_usb_resolution_and_portrait_rotation(self):
        for index in range(33):
            ids = [
                hashlib.sha256(f"paper-{index}-{j}".encode()).hexdigest()[:32]
                for j in range(3)
            ]
            if index == 32:
                # Pi-observed valid QR mask that the standard finder cannot read.
                ids = [
                    "8d4c3fd787d24dda9d5105229a36bd4f",
                    "a863f93d32f34ebe90cb6b845b7d7749",
                    "b7dca1a4d5b54146bc1e9ca972f5f811",
                ]
            page = index % 2 + 1
            pixels = render_paper(
                self.template,
                ids[0],
                {**self.student, "id": ids[1]},
                ids[2],
                page,
                self.marks,
            )
            self.assertEqual(
                read_identity(pixels, self.template)["student_ref"], ids[1]
            )
            data = jpeg(usb_camera_frame(pixels, skewed=bool(index % 2)))
            inspection = inspect_quality(data, self.settings)
            self.assertTrue(inspection.report.accepted, inspection.report)
            graded = grade_sheet(
                data,
                self.template,
                self.exam["answer_key"],
                inspection,
                expected_exam_id=ids[0],
            )
            self.assertEqual(graded.identity["student_ref"], ids[1])
            self.assertEqual(graded.identity["paper"]["attempt_id"], ids[2])
            self.assertEqual(graded.report["objective_percentage"], 100)

    def test_hybrid_objective_and_written_packet_grades_mcqs_and_crops_written(self):
        stem_path = (
            Path(__file__).resolve().parents[2]
            / "templates/exams/stem-capstone-exam.json"
        )
        definition = json.loads(stem_path.read_text(encoding="utf-8"))
        created = self.client.post("/papers/local", json=definition)
        self.assertEqual(created.status_code, 201, created.text)
        exam = created.json()
        template = Template.model_validate(exam["template"])
        self.assertEqual(template.page_count, 3)
        self.assertEqual(len(template.questions), 8)
        self.assertEqual(len(template.crops), 3)
        self.assertEqual([c.page for c in template.crops], [3, 3, 3])
        self.assertEqual(
            {q["id"]: q["max_points"] for q in exam["active_questions"][-3:]},
            {c.id: c.points for c in template.crops},
        )

        pdf_res = self.client.post(
            f"/papers/local/{exam['id']}/pdf",
            json={"student_refs": [self.other["id"]]},
        )
        self.assertEqual(pdf_res.status_code, 200, pdf_res.text[:100])
        self.assertEqual(pdf_res.headers["x-paper-pages"], "3")
        self.assertIn(b"/Count 3", pdf_res.content)

        attempt = uuid4().hex
        marks = {q: [a] for q, a in exam["answer_key"].items()}
        last = None
        for page in (1, 2, 3):
            pixels = render_paper(
                template, exam["id"], self.other, attempt, page, marks
            )
            frame = jpeg(camera_frame(pixels, skewed=page % 2 == 0))
            if page == 1:
                camera = self.app.state.scanner.camera()
                with patch.object(
                    camera,
                    "capture",
                    return_value=CapturedImage(frame, 2592, 1944, 0, False, "mock"),
                ):
                    res = self.client.post("/grade", json={"exam_id": exam["id"]})
            else:
                # Uploads can originate from a different camera or resolution.
                with patch(
                    "edge_node.calibration.CalibrationStore.for_grading",
                    side_effect=AssertionError("An upload used the Pi's calibration"),
                ):
                    res = self.upload(frame, exam=exam["id"])
            self.assertEqual(res.status_code, 200, res.text)
            last = res.json()

        self.assertTrue(last["paper_status"]["complete"])
        self.assertEqual(last["grading"]["objective_score"], 8)
        self.assertEqual(last["grading"]["objective_max_score"], 8)
        self.assertEqual(last["grading"]["objective_percentage"], 100)
        state = self.store.submission_state(attempt)
        self.assertEqual(state["grading_status"], "pending_heavy_ai")
        revision = state["grading_revisions"][0]
        self.assertEqual(revision["earned_points"], 8)
        self.assertEqual(
            revision["max_points"], 8 + sum(c.points for c in template.crops)
        )
        self.assertIsNone(revision["finalized_at"])
        self.assertEqual(self.store.progress(self.other["id"])["counts"]["pending"], 1)
        self.assertEqual(len(last["grading"]["crops"]), 3)
        for crop in last["grading"]["crops"]:
            self.assertEqual(crop["status"], "pending_heavy_ai")
            crop_img = self.store.image(attempt, crop["id"])
            self.assertIsNotNone(crop_img)
            self.assertGreater(len(crop_img), 1000)
            self.assertEqual(
                crop_img, self.client.get(last["images"][crop["id"]]).content
            )

        # Older immutable exam snapshots omitted the written definitions.
        with self.store.write() as db:
            db.execute(
                "UPDATE local_exams SET active_questions_json=? WHERE id=?",
                (json.dumps(exam["active_questions"][:-3]), exam["id"]),
            )
        new_key = {**exam["answer_key"], "q1": "A" if marks["q1"] != ["A"] else "B"}
        revised = self.client.post(
            f"/papers/local/{exam['id']}/answer-key",
            json={"answer_key": new_key, "reason": "Correct the first item"},
        )
        self.assertEqual(revised.status_code, 201, revised.text)
        self.assertEqual(
            revised.json()["exam"]["active_questions"], exam["active_questions"]
        )
        state = self.store.submission_state(attempt)
        self.assertEqual(state["grading_status"], "pending_heavy_ai")
        self.assertEqual(state["grading_revisions"][-1]["earned_points"], 7)
        self.assertEqual(
            state["grading_revisions"][-1]["max_points"], revision["max_points"]
        )
        self.assertEqual(self.store.get_submission(attempt)["grading"], last["grading"])

    def test_scaled_paper_enables_grading_and_keeps_model_answers_private(self) -> None:
        body = dict(
            title="Scaled",
            total_grade=20,
            questions=[dict(kind="true_false", prompt="Is it true?", answer="T")],
            written_questions=[
                dict(
                    prompt="Explain",
                    points=2,
                    model_answer="Hidden reference",
                    criteria=[dict(description="Expected idea", weight=2)],
                )
            ],
        )
        response = self.client.post("/papers/local", json=body)
        self.assertEqual(response.status_code, 201, response.text)
        exam = response.json()
        self.assertNotIn("Hidden reference", response.text)
        self.assertNotIn("Expected idea", response.text)
        self.assertEqual(
            [q["max_points"] for q in exam["active_questions"]], [6.67, 13.33]
        )
        refs = self.client.get(f"/exams/local/{exam['id']}/written").json()[
            "references"
        ]
        self.assertEqual(refs["q2"]["model_answer"], "Hidden reference")
        self.assertEqual(refs["q2"]["semantic_weight"], 1)
        self.assertEqual(
            refs["q2"]["criteria"], body["written_questions"][0]["criteria"]
        )
        self.assertEqual(
            self.client.post(
                "/papers/local", json=dict(body, total_grade=0)
            ).status_code,
            422,
        )

    def test_written_first_scores_once_and_waits_for_packet(self) -> None:
        from unittest.mock import Mock

        from pydantic import SecretStr

        exam = self.client.post(
            "/papers/local",
            json=json.loads(
                (DEFINITION.parent / "stem-capstone-exam.json").read_text()
            ),
        ).json()
        template = Template.model_validate(exam["template"])
        worker = self.app.state.written
        worker.settings.heavy_api_key = SecretStr("test")
        worker.client = Mock()
        refs = {
            c.id: {
                "model_answer": "Example",
                "criteria": [{"description": "Correct idea", "weight": 1}],
            }
            for c in template.crops
        }
        self.client.post(
            f"/exams/local/{exam['id']}/written", json=refs
        ).raise_for_status()
        marks = {q: [a] for q, a in exam["answer_key"].items()}

        def scan(page: int) -> dict:
            pixels = render_paper(
                template, exam["id"], self.other, self.attempt, page, marks
            )
            return self.upload(
                jpeg(camera_frame(pixels, skewed=False)), exam=exam["id"]
            ).json()

        with (
            patch("edge_node.written_worker.score_batch") as score,
            patch.object(worker, "prepare"),
        ):
            score.return_value = {
                "questions": [
                    dict(
                        question_id=c.id,
                        max_points=c.points,
                        awarded_points=1,
                        ocr_text="Answer",
                        ocr_confidence=0.93,
                        criterion_scores=[
                            {"description": "Correct idea", "score": 0.5}
                        ],
                    )
                    for c in template.crops
                ]
            }
            self.assertFalse(scan(3)["paper_status"]["complete"])
            worker.score_page(*worker.early.popleft())
            self.assertTrue(scan(3)["paper_status"]["duplicate"])
            self.assertFalse(worker.early)
            self.assertIsNone(self.store.get_submission(self.attempt))
            scan(1)
            self.assertTrue(scan(2)["paper_status"]["complete"])
            self.assertTrue(worker.process_one())
            score.assert_called_once()
            self.assertEqual(score.call_args.kwargs["page"], 3)
            self.assertFalse(worker.scored)
            self.assertFalse(score.call_args.kwargs["fast_draft"])
            timing = self.store.active_scores([self.attempt])[self.attempt]
            self.assertGreater(timing["grading_total_ms"], 0)
            self.assertEqual(timing["grading_note"], "AI grade")
            self.assertFalse(worker.process_one(refine=True))
        state = self.store.submission_state(self.attempt)
        self.assertEqual(state["grading_status"], "final")
        self.assertEqual(state["grading_revisions"][-1]["earned_points"], 11)
        from edge_node.sync_worker import SyncWorker
        from tests.test_sync import FakeSupabaseClient

        cloud = FakeSupabaseClient()
        result = SyncWorker(self.store, self.settings, client=cloud).sync_once()
        self.assertTrue(result["ok"], result.get("error"))
        active = cloud.tables["submissions"][self.attempt][
            "active_grading_revision_ref"
        ]
        revision = cloud.tables["grading_revisions"][active]
        self.assertEqual(revision["earned_points"], 11)
        written = [a for a in revision["answers_json"] if "reference" in a]
        self.assertEqual(len(written), len(template.crops))
        for answer in written:
            self.assertEqual(
                answer["reference"]["criteria"], refs[answer["question_id"]]["criteria"]
            )
            self.assertEqual(answer["criterion_scores"][0]["score"], 0.5)
        # Objective revision followed by one complete written grade.
        self.assertEqual(len(state["grading_revisions"]), 2)
        self.assertIsNotNone(state["grading_revisions"][-1]["finalized_at"])
        listed = self.store.list_submissions(10, None, exam["id"])["items"][0]
        self.assertEqual(listed["earned_points"], 11)
        self.assertEqual(
            listed["max_points"], state["grading_revisions"][-1]["max_points"]
        )
        self.assertFalse(listed["needs_review"])

    def test_automatic_grade_retries_and_preserves_teacher_corrections(self) -> None:
        from pydantic import SecretStr

        from edge_node.written_worker import WrittenWorker

        exam = self.client.post(
            "/papers/local",
            json=json.loads(
                (DEFINITION.parent / "stem-capstone-exam.json").read_text()
            ),
        ).json()
        template = Template.model_validate(exam["template"])
        refs = {c.id: {"model_answer": "Test answer"} for c in template.crops}
        worker = self.app.state.written
        worker.settings.heavy_api_key = SecretStr("test")
        path = f"/exams/local/{exam['id']}/written"
        self.assertEqual(
            self.client.post(
                path, json={"other": next(iter(refs.values()))}
            ).status_code,
            422,
        )
        self.assertEqual(self.client.post(path, json=refs).status_code, 200)
        marks = {q: [a] for q, a in exam["answer_key"].items()}
        for page in (1, 2, 3):
            self.assertFalse(worker.process_one())
            pixels = render_paper(
                template, exam["id"], self.other, self.attempt, page, marks
            )
            frame = jpeg(camera_frame(pixels, skewed=False))
            self.assertEqual(self.upload(frame, exam=exam["id"]).status_code, 200)
        with patch("edge_node.written_worker.score_batch", side_effect=TimeoutError):
            self.assertTrue(worker.process_one())
        self.assertEqual(self.client.get(path).json()["retrying"], 1)
        worker = WrittenWorker(self.store, self.settings, self.app.state.sync_worker)
        base = f"/submissions/local/{self.attempt}"
        self.assertEqual(self.client.post(base + "/queue-written").status_code, 200)
        with patch("edge_node.written_worker.score_batch") as scoring:
            scoring.return_value = {
                "questions": [
                    dict(
                        question_id=c.id,
                        max_points=c.points,
                        awarded_points=1.25,
                        ocr_text="Sample",
                        ocr_confidence=0.89,
                        feedback="Review",
                    )
                    for c in template.crops
                ]
            }
            self.assertTrue(worker.process_one())
        state = self.store.submission_state(self.attempt)
        self.assertEqual(state["grading_status"], "final")
        draft = state["grading_revisions"][-1]
        self.assertEqual(draft["earned_points"], 11.75)
        self.assertIsNotNone(draft["finalized_at"])
        self.assertEqual(self.store.progress(self.other["id"])["counts"]["pending"], 0)
        self.assertTrue(
            self.upload(frame, exam=exam["id"]).json()["paper_status"]["duplicate"]
        )
        self.assertFalse(worker.process_one())
        result = self.client.post(
            base + "/reviews",
            json={
                "expected_revision": state["revision"],
                "reason": "Reviewed written scores",
                "scores": {
                    a["question_id"]: a["awarded_points"] for a in draft["answers"]
                },
            },
        )
        self.assertEqual(result.status_code, 200, result.text)
        final = self.store.submission_state(self.attempt)
        self.assertEqual(final["grading_status"], "final")
        self.assertFalse(worker.process_one(refine=True))
        self.assertEqual(len(final["grading_revisions"]), 3)
        self.assertEqual(
            self.client.post(
                base + "/queue-written",
                params={"expected_revision": final["revision"]},
            ).status_code,
            409,
        )
        self.assertEqual(self.client.post(base + "/queue-written").status_code, 409)

    def test_personalized_page_does_not_grade_with_a_fixed_template_key(self):
        frame = self.frame(1, student=self.other)
        camera = self.app.state.scanner.camera()
        with patch.object(
            camera,
            "capture",
            return_value=CapturedImage(frame, 2592, 1944, 0, False, "mock"),
        ):
            result = self.client.post("/grade", json={"template_id": "a4-v1"})
        self.assertEqual(result.status_code, 422, result.text)
        self.assertIn("saved personalized exam", result.json()["detail"])
        self.assertIsNone(self.store.get_submission())

    def test_personalized_page_aligns_at_all_quarter_turns_with_exif(self):
        printed = render_paper(
            self.template, self.exam["id"], self.other, self.attempt, 1, self.marks
        )
        native = usb_camera_frame(printed, skewed=True)
        for angle in (
            None,
            cv2.ROTATE_90_CLOCKWISE,
            cv2.ROTATE_180,
            cv2.ROTATE_90_COUNTERCLOCKWISE,
        ):
            with self.subTest(angle=angle):
                pixels = native if angle is None else cv2.rotate(native, angle)
                exif = Image.Exif()
                exif[274] = 6  # A phone can specify display rotation in the JPEG.
                output = io.BytesIO()
                Image.fromarray(pixels).save(output, "JPEG", quality=90, exif=exif)
                data = output.getvalue()
                inspection = inspect_quality(data, self.settings)
                self.assertTrue(inspection.report.accepted, inspection.report)
                graded = grade_sheet(
                    data,
                    self.template,
                    self.exam["answer_key"],
                    inspection,
                    expected_exam_id=self.exam["id"],
                )
                self.assertEqual(graded.identity["student_ref"], self.other["id"])
                self.assertEqual(graded.identity["paper"]["page"], 1)
                self.assertEqual(graded.report["objective_percentage"], 100)

    def test_strong_perspective_recovers_markers_and_grades_the_personalized_page(self):
        question = {
            "prompt": "Correct choice?",
            "choices": ["First", "Second", "Third", "Fourth"],
            "answer": "B",
        }
        template, key = paper_template(
            PaperCreate.model_validate(
                {"title": "Geometry", "questions": [question] * 4}
            )
        )
        exam_id = "a" * 32
        student = {"id": "b" * 32, "name": "Geometry Test", "student_code": "G1"}
        page = render_paper(
            template, exam_id, student, "c" * 32, 1, {q: [a] for q, a in key.items()}
        )
        source = np.float32([[0, 0], [1653, 0], [1653, 2338], [0, 2338]])
        calibration = Calibration(
            version=1,
            image_width=1920,
            image_height=1080,
            camera_matrix=[[1500, 0, 960], [0, 1500, 540], [0, 0, 1]],
            distortion_coefficients=[0] * 5,
        )
        # The first frame loses a marker in the reduced decode. The second
        # reads all IDs but its reduced corners miss the template tolerance.
        for target in (
            [[390, 790], [465, 450], [1570, 60], [1790, 1035]],
            [[520, 790], [595, 410], [1570, 60], [1790, 1035]],
        ):
            with self.subTest(target=target):
                matrix = cv2.getPerspectiveTransform(source, np.float32(target))
                data = jpeg(
                    cv2.warpPerspective(page, matrix, (1920, 1080), borderValue=255)
                )
                inspection = inspect_quality(data, self.settings)
                self.assertTrue(inspection.report.accepted, inspection.report)
                self.assertEqual(inspection.report.detected_marker_ids, [0, 1, 2, 3])
                graded = grade_sheet(
                    data,
                    template,
                    key,
                    inspection,
                    calibration,
                    expected_exam_id=exam_id,
                )
                self.assertEqual(graded.identity["student_ref"], student["id"])
                self.assertEqual(graded.report["objective_score"], 4)
                self.assertFalse(graded.report["needs_review"])
                wrong_layout = template.model_copy(
                    update={"markers": load_template("demo-v1").markers}
                )
                with self.assertRaisesRegex(AlignmentError, "selected template"):
                    grade_sheet(data, wrong_layout, key, inspection, calibration)

    def test_uncalibrated_lens_distortion_preserves_personalized_marks(self):
        question = {
            "prompt": "Correct choice?",
            "choices": ["First", "Second", "Third", "Fourth"],
            "answer": "B",
        }
        template, key = paper_template(
            PaperCreate.model_validate(
                {"title": "Geometry", "questions": [question] * 4}
            )
        )
        exam_id = "a" * 32
        student = {"id": "b" * 32, "name": "Geometry Test", "student_code": "G1"}
        page = render_paper(
            template,
            exam_id,
            student,
            "c" * 32,
            1,
            {"q1": ["B"], "q2": ["A"], "q4": ["B"]},
        )
        frame = usb_camera_frame(page, skewed=True, background=240)
        height, width = frame.shape
        focal = width / 2
        camera = np.array(
            [[focal, 0, (width - 1) / 2], [0, focal, (height - 1) / 2], [0, 0, 1]]
        )
        y, x = np.indices(frame.shape, np.float32)
        pixels = np.stack((x, y), axis=-1).reshape(-1, 1, 2)
        for coefficient in (-0.04, -0.10, 0.06):
            with self.subTest(coefficient=coefficient):
                distortion = np.array([coefficient, 0, 0, 0, 0])
                mapping = cv2.undistortPoints(pixels, camera, distortion, P=camera)
                data = jpeg(
                    cv2.remap(
                        frame,
                        mapping.reshape(height, width, 2),
                        None,
                        cv2.INTER_LINEAR,
                        borderValue=240,
                    )
                )
                inspection = inspect_quality(data, self.settings)
                self.assertTrue(inspection.report.accepted, inspection.report)
                graded = grade_sheet(
                    data, template, key, inspection, expected_exam_id=exam_id
                )
                self.assertEqual(graded.identity["student_ref"], student["id"])
                self.assertAlmostEqual(
                    graded.report["estimated_radial_coefficient"],
                    coefficient,
                    delta=0.012,
                )
                self.assertEqual(
                    [answer["status"] for answer in graded.report["answers"]],
                    ["correct", "incorrect", "blank", "correct"],
                )
                self.assertEqual(graded.report["objective_score"], 2)

    def test_new_style_section_fits_above_saved_question_coordinates(self):
        first = self.template.questions[0]
        earlier_question = first.model_copy(
            update={"bbox": first.bbox.model_copy(update={"y": 580})}
        )
        template = self.template.model_copy(
            update={"questions": [earlier_question, *self.template.questions[1:]]}
        )
        pixels = render_paper(template, self.exam["id"], self.other, self.attempt, 1)
        self.assertEqual(pixels[540, 185], 25)
        self.assertEqual(pixels[568, 400], 165)
        identity = read_identity(pixels, template)
        self.assertEqual(identity["student_ref"], self.other["id"])

    def test_packet_omr_handles_shifted_pencil_fills_and_draws_selected_boxes(self):
        import cv2
        import numpy as np

        page_questions = [q for q in self.template.questions if q.page == 1]
        # Render blank page 1 on dim ~185 gray paper and draw medium-pencil marks
        # (gray=125) plus a 7px upward shift on the question region to mirror real
        # curved-paper camera scans.
        pixels = render_paper(
            self.template, self.exam["id"], self.student, self.attempt, 1, {}
        )
        # Shift question band up 7 px while keeping corner markers and QR fixed.
        shifted = pixels.copy()
        shifted[573:2053, 170:1470] = pixels[580:2060, 170:1470]
        shifted[2053:2060, 170:1470] = 255
        # Scale brightness down to simulate indoor lighting (~185 paper white).
        dimmed = np.clip(shifted.astype(np.float32) * 0.74, 0, 255).astype(np.uint8)
        # Fill q1/q3/q4 correctly and q2 wrongly using medium pencil gray=118.
        chosen = {
            page_questions[0].id: self.exam["answer_key"][page_questions[0].id],
            page_questions[1].id: next(
                o.label
                for o in page_questions[1].options
                if o.label != self.exam["answer_key"][page_questions[1].id]
            ),
            page_questions[2].id: self.exam["answer_key"][page_questions[2].id],
            page_questions[3].id: self.exam["answer_key"][page_questions[3].id],
        }
        for q in page_questions:
            opt = next(o for o in q.options if o.label == chosen[q.id])
            cx = opt.outline.x + opt.outline.width // 2
            cy = opt.outline.y + opt.outline.height // 2 - 7
            cv2.circle(dimmed, (cx, cy), 14, 118, -1, cv2.LINE_AA)

        data = jpeg(camera_frame(dimmed, skewed=False))
        inspection = inspect_quality(data, self.settings)
        self.assertTrue(inspection.report.accepted, inspection.report)
        graded = grade_sheet(
            data,
            self.template,
            self.exam["answer_key"],
            inspection,
            expected_exam_id=self.exam["id"],
        )
        self.assertFalse(graded.report["needs_review"])
        self.assertEqual(
            [a["status"] for a in graded.report["answers"]],
            ["correct", "incorrect", "correct", "correct"],
        )
        self.assertEqual(
            [a["selected"] for a in graded.report["answers"]],
            [chosen[q.id] for q in page_questions],
        )

        # Verify distinguishable selected-option boxes (green on Q1 selected,
        # red on Q2 selected, blue on Q2 expected key).
        annotated = cv2.imdecode(
            np.frombuffer(graded.images["annotated"], np.uint8), cv2.IMREAD_COLOR
        )
        q1_sel = next(
            o
            for o in graded.report["answers"][0]["options"]
            if o["label"] == chosen["q1"]
        )["bbox"]
        q1_border = annotated[
            q1_sel["y"] - 7, q1_sel["x"] : q1_sel["x"] + q1_sel["width"]
        ]
        self.assertGreater(
            int(q1_border[:, 1].mean()), int(q1_border[:, 2].mean()) + 60
        )

        q2_sel = next(
            o
            for o in graded.report["answers"][1]["options"]
            if o["label"] == chosen["q2"]
        )["bbox"]
        q2_border = annotated[
            q2_sel["y"] - 7, q2_sel["x"] : q2_sel["x"] + q2_sel["width"]
        ]
        self.assertGreater(
            int(q2_border[:, 2].mean()), int(q2_border[:, 1].mean()) + 80
        )

        q2_key = next(
            o
            for o in graded.report["answers"][1]["options"]
            if o["label"] == self.exam["answer_key"]["q2"]
        )["bbox"]
        key_border = annotated[
            q2_key["y"] - 5, q2_key["x"] : q2_key["x"] + q2_key["width"]
        ]
        self.assertGreater(
            int(key_border[:, 0].mean()), int(key_border[:, 2].mean()) + 80
        )


if __name__ == "__main__":
    unittest.main()
