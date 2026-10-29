"""Geometry, actual mark pixels, changed keys, cropped output, and API recovery."""

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient
from pydantic import ValidationError

from edge_node.api import create_app
from edge_node.camera import CameraError, jpeg_dimensions
from edge_node.config import EDGE_ROOT, Settings
from edge_node.grading import Calibration, grade_sheet, read_calibration
from edge_node.layout import LayoutError, Template, load_template, resolve_key
from edge_node.quality import inspect_quality

spec = importlib.util.spec_from_file_location(
    "generate_exam", EDGE_ROOT.parent / "templates" / "generate_exam.py"
)
generator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generator)


def encode(image: np.ndarray) -> bytes:
    return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()


class GradingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = Settings(_env_file=None, mock_camera=True)
        cls.demo = load_template("demo-v1")
        cls.a4 = load_template("a4-v1")

    def run_sheet(self, data: bytes, template: Template, key=None, calibration=None):
        inspection = inspect_quality(data, self.settings)
        self.assertTrue(inspection.report.accepted, inspection.report.reasons)
        return grade_sheet(
            data, template, resolve_key(template, key), inspection, calibration
        )

    def test_demo_pixel_answers_survive_rotation_and_skew(self) -> None:
        for sample in ("demo-perfect", "demo-skewed"):
            data = (EDGE_ROOT / "demo_images" / f"{sample}.jpg").read_bytes()
            images = [data]
            if sample == "demo-perfect":
                image = cv2.imdecode(
                    np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE
                )
                images.extend(
                    encode(cv2.rotate(image, turn))
                    for turn in (cv2.ROTATE_180, cv2.ROTATE_90_CLOCKWISE)
                )
                # A 90-degree frame must still be a 2592x1944 sensor image.
                images[-1] = encode(
                    cv2.resize(cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE), (2592, 1944))
                )
            for pixels in images:
                with self.subTest(sample=sample):
                    result = self.run_sheet(pixels, self.demo)
                    self.assertEqual(result.report["objective_score"], 10)
                    self.assertFalse(result.report["needs_review"])
                    self.assertFalse(result.report["undistortion_applied"])
                    self.assertEqual(
                        jpeg_dimensions(result.images["warped"]), (1654, 2339)
                    )
                    self.assertEqual(
                        jpeg_dimensions(result.images["annotated"]), (1654, 2339)
                    )
                    for crop in self.demo.crops:
                        self.assertEqual(
                            jpeg_dimensions(result.images[crop.id]),
                            (crop.bbox.width, crop.bbox.height),
                        )
                    self.assertNotEqual(
                        result.images["warped"], result.images["annotated"]
                    )

    def test_partial_has_wrong_multiple_blank_and_four_points(self) -> None:
        data = (EDGE_ROOT / "demo_images/demo-partial.jpg").read_bytes()
        result = self.run_sheet(data, self.demo).report
        self.assertEqual(result["objective_score"], 4)
        answers = {a["question_id"]: a for a in result["answers"]}
        self.assertEqual(answers["q1"]["status"], "incorrect")
        self.assertEqual(answers["q3"]["status"], "multiple")
        self.assertEqual(answers["q3"]["marked_options"], ["A", "C"])
        self.assertIsNone(answers["q3"]["selected"])
        self.assertEqual(answers["q4"]["status"], "blank")
        self.assertTrue(result["needs_review"])
        self.assertTrue(
            all(
                c["status"] == "pending_heavy_ai"
                for c in result["crops"]
                if c["kind"] != "student_id"
            )
        )
        self.assertNotIn("confidence", str(result))

    def test_print_layout_handles_projective_capture_and_blank_outline(self) -> None:
        key = resolve_key(self.a4, None)
        for marks, expected in (({q: [a] for q, a in key.items()}, 10), ({}, 0)):
            for skewed in (False, True):
                data = encode(
                    generator.camera_frame(
                        generator.render_sheet(self.a4, marks), skewed=skewed
                    )
                )
                report = self.run_sheet(data, self.a4).report
                self.assertEqual(report["objective_score"], expected)
                self.assertFalse(report["needs_review"])
                self.assertEqual(report["grading_scope"], "objective_only")
                self.assertEqual(len(report["crops"]), 4)
                if not marks:
                    self.assertTrue(
                        all(a["status"] == "blank" for a in report["answers"])
                    )

    def test_sparse_mark_is_flagged_for_review_and_not_awarded(self) -> None:
        key = resolve_key(self.a4, None)
        page = generator.render_sheet(
            self.a4, {q: [a] for q, a in key.items() if q != "q1"}
        )
        box = self.a4.questions[0].options[1].sample
        page[box.y : box.y + box.height, box.x : box.x + 4] = 25
        report = self.run_sheet(encode(generator.camera_frame(page)), self.a4).report
        self.assertEqual(report["answers"][0]["status"], "ambiguous")
        self.assertEqual(report["objective_score"], 9)
        self.assertTrue(report["needs_review"])

    def test_revised_key_changes_score_on_identical_pixels(self) -> None:
        data = (EDGE_ROOT / "demo_images/demo-perfect.jpg").read_bytes()
        key = resolve_key(self.demo, None)
        key["q1"] = "A"
        result = self.run_sheet(data, self.demo, key).report
        self.assertEqual(result["objective_score"], 9)
        self.assertEqual(result["answers"][0]["expected"], "A")

    def test_calibration_is_explicit_validated_and_executed(self) -> None:
        values = dict(
            version=1,
            image_width=2592,
            image_height=1944,
            camera_matrix=[[2200.0, 0, 1296], [0, 2200.0, 972], [0, 0, 1]],
            distortion_coefficients=[0, 0, 0, 0, 0],
        )
        calibration = Calibration(**values)
        data = (EDGE_ROOT / "demo_images/demo-perfect.jpg").read_bytes()
        result = self.run_sheet(data, self.demo, calibration=calibration)
        self.assertTrue(result.report["undistortion_applied"])
        self.assertEqual(result.report["objective_score"], 10)
        for changes in (
            {"image_width": 640},
            {"camera_matrix": [[1, 0], [0, 1]]},
            {"distortion_coefficients": [0] * 6},
            {"distortion_coefficients": [float("nan")] * 5},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                Calibration(**(values | changes))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "calibration.json"
            with self.assertRaises(CameraError):
                read_calibration(path)
            path.write_text("{}")
            with self.assertRaises(CameraError):
                read_calibration(path)
        self.assertIsNone(read_calibration(None))

    def test_layout_and_answer_key_reject_unsafe_or_incompatible_input(self) -> None:
        with self.assertRaises(LayoutError):
            load_template("../../secret")
        for key in ({}, {"q1": "B"}, resolve_key(self.demo, None) | {"q1": "Z"}):
            with self.assertRaises(LayoutError):
                resolve_key(self.demo, key)
        data = self.demo.model_dump()
        data["questions"][0]["options"][0]["sample"]["x"] = 20000
        with self.assertRaises(ValidationError):
            Template.model_validate(data)


class GradingApiTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.app = create_app(
            Settings(
                _env_file=None,
                mock_camera=True,
                indicator_mode="mock",
                buzzer_enabled=False,
                local_db_path=Path(directory) / "scanner_local.db",
            )
        )
        self.client = self.enterContext(TestClient(self.app))
        self.camera_process = self.enterContext(
            patch("edge_node.camera.subprocess.run")
        )

    def tearDown(self) -> None:
        self.camera_process.assert_not_called()

    def test_grade_and_artifacts_are_persisted_after_newer_success(self) -> None:
        self.assertEqual(self.client.get("/grade/latest").status_code, 404)
        first = self.client.post("/grade", json={"template_id": "demo-v1"})
        self.assertEqual(first.status_code, 200, first.text)
        report = first.json()
        self.assertEqual(report["grading"]["objective_score"], 10)
        self.assertEqual(report["indicators"]["state"], "accepted")
        self.assertEqual(report["grading"]["ocr_ms"], 0)
        self.assertGreaterEqual(
            report["total_ms"],
            sum(
                report["grading"][key]
                for key in ("warp_ms", "grading_ms", "annotation_ms")
            ),
        )
        for name, url in report["images"].items():
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            if name == "raw":
                self.assertEqual(
                    response.content,
                    (EDGE_ROOT / "demo_images/demo-perfect.jpg").read_bytes(),
                )
        archived = self.client.get("/grade/latest").json()
        self.assertEqual(archived["grading"], report["grading"])
        self.assertEqual(archived["capture_id"], report["capture_id"])
        self.assertNotIn("indicators", archived)
        self.assertNotIn("total_ms", archived)
        self.assertEqual(self.client.get("/health").json()["last_capture"], report)
        second = self.client.post(
            "/grade?sample=demo-partial", json={"template_id": "demo-v1"}
        )
        self.assertEqual(second.json()["grading"]["objective_score"], 4)
        self.assertEqual(
            self.client.get(report["images"]["annotated"]).status_code, 200
        )
        self.assertNotEqual(
            first.headers["x-capture-id"], second.headers["x-capture-id"]
        )

    def test_rejection_does_not_produce_grading_images(self) -> None:
        for sample in (
            "demo-blurry",
            "demo-missing-marker",
            "demo-dark",
            "demo-uneven-light",
        ):
            result = self.client.post(
                f"/grade?sample={sample}", json={"template_id": "demo-v1"}
            )
            self.assertEqual(result.status_code, 422)
            self.assertFalse(result.json()["quality"]["accepted"])
            self.assertNotIn("grading", result.json())
        self.assertEqual(self.client.get("/grade/latest").status_code, 404)
        self.assertEqual(
            self.client.post("/grade", json={"template_id": "demo-v1"}).status_code, 200
        )

    def test_bad_key_is_rejected_before_camera_access(self) -> None:
        with patch("edge_node.camera.MockCamera.capture") as capture:
            for request in (
                {"template_id": "../bad"},
                {"template_id": "demo-v1", "answer_key": {}},
                {"template_id": "demo-v1", "unexpected": 1},
            ):
                result = self.client.post("/grade", json=request)
                self.assertEqual(result.status_code, 422)
            capture.assert_not_called()

    def test_template_and_bundled_key_recover_after_files_are_repaired(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "templates"
            shutil.copytree(
                EDGE_ROOT.parent / "templates" / "layouts", root / "layouts"
            )
            shutil.copytree(
                EDGE_ROOT.parent / "templates" / "answer_keys", root / "answer_keys"
            )
            for path in (
                root / "layouts/demo-v1.json",
                root / "answer_keys/science-v1.json",
            ):
                original = path.read_bytes()
                path.write_text("{}")
                with patch("edge_node.layout.TEMPLATE_ROOT", root):
                    failed = self.client.post("/grade", json={"template_id": "demo-v1"})
                    self.assertEqual(failed.status_code, 503)
                    path.write_bytes(original)
                    repaired = self.client.post(
                        "/grade", json={"template_id": "demo-v1"}
                    )
                    self.assertEqual(repaired.status_code, 200)
                    self.assertEqual(repaired.json()["grading"]["objective_score"], 10)

    def test_busy_processing_and_failure_recover_without_false_acceptance(self) -> None:
        self.app.state.capture_lock.acquire()
        try:
            busy = self.client.post("/grade", json={"template_id": "demo-v1"})
            self.assertEqual(busy.status_code, 503)
            self.assertEqual(busy.headers["retry-after"], "1")
        finally:
            self.app.state.capture_lock.release()
        with patch(
            "edge_node.api.grade_sheet", side_effect=RuntimeError("injected failure")
        ):
            failed = self.client.post("/grade", json={"template_id": "demo-v1"})
        self.assertEqual(failed.status_code, 500)
        self.assertEqual(self.client.get("/grade/latest").status_code, 404)
        self.assertEqual(self.app.state.indicators.snapshot()["state"], "error")
        self.assertEqual(
            self.client.post("/grade", json={"template_id": "demo-v1"}).status_code, 200
        )
        self.assertFalse(self.app.state.capture_lock.locked())

    def test_wrong_template_rejects_instead_of_scoring_misaligned_rois(self) -> None:
        response = self.client.post("/grade", json={"template_id": "a4-v1"})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.client.get("/grade/latest").status_code, 404)

    def test_templates_expose_versioned_geometry_and_key_can_change(self) -> None:
        layouts = self.client.get("/templates").json()["templates"]
        self.assertEqual(
            {x["id"] for x in layouts}, {"a4-v1", "demo-v1", "a4-student-v1"}
        )
        key = resolve_key(load_template("demo-v1"), None) | {"q1": "A"}
        report = self.client.post(
            "/grade", json={"template_id": "demo-v1", "answer_key": key}
        ).json()
        self.assertEqual(report["grading"]["objective_score"], 9)
        self.assertEqual(
            report["indicators"]["state"], "accepted"
        )  # Acceptance, not correctness.


if __name__ == "__main__":
    unittest.main()
