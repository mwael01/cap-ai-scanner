"""Saved evidence, shared camera ownership, real corner detection and lens solve."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient

from edge_node.api import create_app
from edge_node.calibration import Board, CalibrationError, CalibrationStore, atomic_json
from edge_node.camera import CameraError, CapturedImage, UsbCamera
from edge_node.config import EDGE_ROOT, Settings
from edge_node.grading import Calibration, grade_sheet
from edge_node.layout import load_template, resolve_key
from edge_node.quality import inspect_quality


def image(frame: np.ndarray, mode: str = "usb") -> CapturedImage:
    ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
    assert ok
    return CapturedImage(
        encoded.tobytes(), frame.shape[1], frame.shape[0], 12, False, mode
    )


class CameraWorkspaceTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = Settings(
            _env_file=None,
            mock_camera=True,
            local_db_path=root / "scanner.db",
            calibration_dir=root / "calibration",
            local_min_free_mb=0,
        )
        self.app = create_app(self.settings)
        self.client = self.enterContext(TestClient(self.app))

    def test_pages_assets_and_print_board_are_offline(self) -> None:
        for url in (
            "/",
            "/local-dashboard",
            "/diagnostics",
            "/calibration",
            "/assets/scan.js",
            "/assets/dashboard.js",
            "/assets/camera-view.js",
            "/assets/dashboard.css",
            "/calibration/board",
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertEqual(response.headers["cache-control"], "no-store")
        scan = self.client.get("/").text
        self.assertIn('id="target-exam"', scan)
        self.assertIn('href="/diagnostics"', scan)
        self.assertNotIn('id="test"', scan)
        self.assertIn('id="test"', self.client.get("/diagnostics").text)
        self.assertEqual(
            self.client.get("/calibration/board?square_mm=100").status_code, 422
        )
        self.assertEqual(
            self.client.get("/calibration/board?square_mm=nan").status_code, 422
        )

    def test_quality_evidence_preserves_raw_pixels_history_and_actual_state(
        self,
    ) -> None:
        for sample, accepted in (("demo-perfect", True), ("demo-dark", False)):
            response = self.client.post(
                f"/camera/test?sample={sample}", json={"distance_cm": 30}
            )
            self.assertEqual(response.status_code, 200, response.text)
            report = response.json()
            self.assertEqual(report["quality"]["accepted"], accepted)
            self.assertEqual(
                self.client.get(report["raw_url"]).content,
                (EDGE_ROOT / f"demo_images/{sample}.jpg").read_bytes(),
            )
            self.assertEqual(self.client.get(report["annotated_url"]).status_code, 200)
            self.assertEqual(len(report["frame_luminance_grid"]), 3)
            saved = self.client.get(
                f"/calibration/evidence/{report['id']}/test.json"
            ).json()
            self.assertEqual(saved, report)
        restarted = CalibrationStore(self.settings)
        self.assertEqual(len(restarted.tests()), 2)
        self.assertEqual(restarted.tests()[0]["quality"]["reasons"], ["too_dark"])
        self.assertEqual(
            self.client.get("/calibration/evidence/invalid/raw.jpg").status_code, 404
        )
        self.assertEqual(
            self.client.get(
                f"/calibration/evidence/{report['id']}/other.json"
            ).status_code,
            404,
        )

    def test_sessions_reject_insufficient_views_mock_calibration_and_busy_camera(
        self,
    ) -> None:
        session = self.client.post("/calibration/sessions", json={}).json()
        base = f"/calibration/sessions/{session['id']}"
        for suffix in ("/solve", "/samples", "/activate"):
            self.assertEqual(self.client.post(base + suffix).status_code, 422)
        self.assertEqual(self.client.get(base).status_code, 200)
        self.app.state.capture_lock.acquire()
        try:
            self.assertEqual(self.client.get("/camera/info").status_code, 200)
            self.assertEqual(self.client.get("/calibration/tests").status_code, 200)
            self.assertEqual(self.client.get(base).status_code, 200)
            self.assertEqual(self.client.post("/camera/test", json={}).status_code, 503)
            self.assertEqual(self.client.post(base + "/solve").status_code, 503)
            self.assertEqual(self.client.get("/preview").status_code, 503)
        finally:
            self.app.state.capture_lock.release()
        self.assertEqual(self.client.get("/preview").status_code, 200)
        self.assertEqual(
            self.client.post("/camera/test", json={"distance_cm": -2}).status_code, 422
        )

    def test_usb_api_failure_releases_lock_without_mock_fallback(self) -> None:
        settings = self.settings.model_copy(update={"mock_camera": False})
        with (
            TestClient(create_app(settings)) as client,
            patch.object(
                UsbCamera, "capture", side_effect=CameraError("USB disconnected")
            ),
        ):
            self.assertEqual(client.post("/camera/test", json={}).status_code, 503)
            self.assertEqual(client.get("/camera/info").status_code, 200)
            self.assertEqual(client.post("/camera/test", json={}).status_code, 503)


class OpticalCalibrationTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = Settings(
            _env_file=None, calibration_dir=root, local_min_free_mb=0
        )
        self.store = CalibrationStore(self.settings)

    def test_real_corner_detection_duplicate_rejection_and_resolution_guard(
        self,
    ) -> None:
        frame = np.full((960, 1280, 3), 255, np.uint8)
        for y in range(7):
            for x in range(10):
                if (x + y) % 2 == 0:
                    frame[
                        200 + y * 65 : 200 + (y + 1) * 65,
                        250 + x * 65 : 250 + (x + 1) * 65,
                    ] = 0
        self.store.preview_rotation = lambda: 90
        session = self.store.start(Board())
        result = self.store.collect(session["id"], image(frame))
        self.assertEqual(result["preview_rotation"], 90)
        self.assertEqual(result["samples"][0]["preview_rotation"], 90)
        self.assertEqual(
            (self.store.directory(session["id"]) / "sample-01-raw.jpg").read_bytes(),
            image(frame).jpeg,
        )
        self.assertEqual(len(result["samples"][0]["corners"]), 54)
        with self.assertRaisesRegex(CalibrationError, "repeats"):
            self.store.collect(session["id"], image(frame))
        with self.assertRaisesRegex(CalibrationError, "Resolution changed"):
            self.store.collect(session["id"], image(cv2.resize(frame, (1920, 1080))))
        with self.assertRaisesRegex(CalibrationError, "not found"):
            self.store.collect(session["id"], image(np.full_like(frame, 255)))
        self.assertEqual(len(self.store.session(session["id"])["samples"]), 1)

    def test_numerical_intrinsics_solve_persistence_activation_and_camera_guard(
        self,
    ) -> None:
        self.store.preview_rotation = lambda: 90
        session = self.store.start(Board())
        matrix = np.array([[1100.0, 0, 640], [0, 1080, 480], [0, 0, 1]])
        objects = np.zeros((54, 3), np.float32)
        objects[:, :2] = np.mgrid[:9, :6].T.reshape(-1, 2) * 25
        for i in range(12):
            corners, _ = cv2.projectPoints(
                objects,
                np.array([0.12 * (i % 3 - 1), 0.16 * (i % 4 - 1.5), 0.04 * i]),
                np.array([-100.0 + i * 3, -65.0 + (i % 4) * 4, 450.0 + i * 8]),
                matrix,
                np.zeros(5),
            )
            session["samples"].append(
                {
                    "id": f"sample-{i + 1:02d}",
                    "corners": corners.reshape(-1, 2).tolist(),
                    "preview_rotation": 90 if i == 0 else 270,
                }
            )
        session["image_size"] = [1280, 960]
        directory = self.store.directory(session["id"])
        (directory / "sample-01-raw.jpg").write_bytes(
            image(np.full((960, 1280, 3), 200, np.uint8)).jpeg
        )
        atomic_json(directory / "session.json", session)
        self.store.preview_rotation = lambda: 270
        solved = self.store.solve(session["id"])
        self.assertEqual(solved["result"]["preview_rotation"], 90)
        self.assertLess(solved["result"]["rms_px"], 0.01)
        np.testing.assert_allclose(
            solved["result"]["calibration"]["camera_matrix"], matrix, atol=0.1
        )
        self.assertEqual(len(solved["result"]["per_view_rms_px"]), 12)
        self.assertTrue((directory / "corrected.jpg").is_file())
        self.store.activate(session["id"])
        profile = CalibrationStore(self.settings).for_grading()
        self.assertEqual((profile.image_width, profile.image_height), (1280, 960))
        different = self.settings.model_copy(
            update={"usb_camera_device": "/dev/video2"}
        )
        with self.assertRaisesRegex(CameraError, "different camera"):
            CalibrationStore(different).for_grading()
        self.assertIsNone(
            CalibrationStore(
                self.settings.model_copy(update={"mock_camera": True})
            ).for_grading()
        )

    def test_usb_native_resolution_quality_and_grading_and_mismatched_intrinsics(
        self,
    ) -> None:
        raw = cv2.imread(str(EDGE_ROOT / "demo_images/demo-perfect.jpg"))
        # Letterbox the same physical page into a widescreen USB frame.
        frame = np.full((1080, 1920, 3), 240, np.uint8)
        page = cv2.resize(raw, (1440, 1080))
        frame[:, 240:1680] = page
        capture = image(frame)
        inspection = inspect_quality(capture.jpeg, self.settings)
        self.assertTrue(inspection.report.accepted, inspection.report.reasons)
        template = load_template("demo-v1")
        result = grade_sheet(
            capture.jpeg, template, resolve_key(template, None), inspection
        )
        self.assertEqual(result.report["objective_score"], 10)
        wrong = Calibration(
            version=1,
            image_width=2592,
            image_height=1944,
            camera_matrix=[[2200, 0, 1296], [0, 2200, 972], [0, 0, 1]],
            distortion_coefficients=[0] * 5,
        )
        with self.assertRaisesRegex(CameraError, "resolution differs"):
            grade_sheet(
                capture.jpeg, template, resolve_key(template, None), inspection, wrong
            )
