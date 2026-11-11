"""Portrait mounting keeps source coordinates and grades intact."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient
from pydantic import ValidationError

from edge_node.api import create_app
from edge_node.camera import CapturedImage, UsbCamera
from edge_node.config import EDGE_ROOT, Settings
from edge_node.grading import Calibration, grade_sheet
from edge_node.layout import load_template, resolve_key
from edge_node.live_camera import UsbStream
from edge_node.preview_orientation import OrientationRequest, PreviewOrientation
from edge_node.quality import inspect_quality


class PreviewOrientationTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = Settings(
            _env_file=None,
            local_db_path=root / "scanner.db",
            calibration_dir=root / "calibration",
            local_min_free_mb=0,
        )

    def test_orientation_persists_per_device_and_rejects_invalid_angles(self) -> None:
        store = PreviewOrientation(self.settings)
        self.assertEqual(store.rotation, 90)
        store.set(OrientationRequest(rotation=0))
        self.assertEqual(PreviewOrientation(self.settings).rotation, 0)
        other = self.settings.model_copy(
            update={"usb_camera_device": "/dev/video2", "usb_preview_rotation": 270}
        )
        self.assertEqual(PreviewOrientation(other).rotation, 270)
        with self.assertRaises(ValidationError):
            OrientationRequest(rotation=45)

    def test_orientation_default_accepts_environment_and_dotenv_angles(self) -> None:
        for angle in (0, 90, 180, 270):
            with patch.dict("os.environ", {"USB_PREVIEW_ROTATION": str(angle)}):
                self.assertEqual(Settings(_env_file=None).usb_preview_rotation, angle)
        with patch.dict("os.environ", {"USB_PREVIEW_ROTATION": "45"}):
            with self.assertRaises(ValidationError):
                Settings(_env_file=None)
        dotenv = self.settings.local_db_path.parent / ".env"
        dotenv.write_text("USB_PREVIEW_ROTATION=270\n")
        self.assertEqual(Settings(_env_file=dotenv).usb_preview_rotation, 270)

    def test_unreadable_setting_keeps_file_and_reports_default(self) -> None:
        store = PreviewOrientation(self.settings)
        store.path.write_text("broken record")
        loaded = PreviewOrientation(self.settings)
        self.assertEqual(loaded.rotation, 90)
        self.assertIn("unreadable", loaded.detail)
        self.assertEqual(store.path.read_text(), "broken record")

    def test_api_changes_view_without_opening_camera_or_mutating_raw_and_calibration(
        self,
    ) -> None:
        app = create_app(self.settings)
        raw = (EDGE_ROOT / "demo_images/demo-perfect.jpg").read_bytes()
        with (
            patch("edge_node.live_camera.subprocess.Popen") as opened,
            TestClient(app) as client,
        ):
            self.assertEqual(
                client.post("/camera/orientation", json={"rotation": 90}).status_code,
                200,
            )
            self.assertEqual(client.get("/camera/info").json()["preview_rotation"], 90)
            self.assertEqual(
                client.get("/scanner/status").json()["preview_rotation"], 90
            )
            self.assertEqual(app.state.scanner.preview_rotation(), 90)
            self.assertEqual(
                client.post("/camera/orientation", json={"rotation": 13}).status_code,
                422,
            )
            stream = UsbStream(self.settings)
            stream._publish(raw)
            self.assertEqual(stream.raw, raw)
            self.assertEqual(
                client.get("/camera/info").json()["requested_size"], [1920, 1080]
            )
            self.assertIsNone(client.get("/camera/info").json()["active_calibration"])
            self.assertEqual(client.get("/health").json()["storage"]["submissions"], 0)
            opened.assert_not_called()
        with TestClient(create_app(self.settings)) as restarted:
            self.assertEqual(
                restarted.get("/camera/info").json()["preview_rotation"], 90
            )

    def test_mock_preview_does_not_change_physical_mount_setting(self) -> None:
        settings = self.settings.model_copy(update={"mock_camera": True})
        with TestClient(create_app(settings)) as client:
            self.assertEqual(client.get("/camera/info").json()["preview_rotation"], 0)
            self.assertEqual(
                client.post("/camera/orientation", json={"rotation": 90}).status_code,
                409,
            )

    def test_native_test_grade_and_queued_report_keep_capture_time_orientation(
        self,
    ) -> None:
        data = (EDGE_ROOT / "demo_images/demo-perfect.jpg").read_bytes()
        image = CapturedImage(data, 2592, 1944, 1.0, False, "usb")
        app = create_app(self.settings)
        with (
            TestClient(app) as client,
            patch.object(UsbCamera, "capture", return_value=image),
        ):
            tested = client.post("/camera/test", json={}).json()
            self.assertEqual(tested["preview_rotation"], 90)
            self.assertEqual(client.get(tested["raw_url"]).content, data)
            self.assertEqual(client.get("/preview").headers["X-Preview-Rotation"], "90")
            graded_response = client.post("/grade", json={"template_id": "demo-v1"})
            self.assertEqual(graded_response.status_code, 200, graded_response.text)
            graded = graded_response.json()
            self.assertEqual(graded["image_rotations"]["raw"], 90)
            self.assertEqual(graded["image_rotations"]["annotated"], 0)
            self.assertEqual(client.get(graded["images"]["raw"]).content, data)
            self.assertEqual(
                client.get(graded["images"]["raw"]).headers["X-Preview-Rotation"], "90"
            )
            self.assertEqual(
                client.get(graded["images"]["annotated"]).headers["X-Preview-Rotation"],
                "0",
            )
            # Change the live angle before processing an earlier queued capture.
            client.post("/camera/orientation", json={"rotation": 270})
            queued = app.state.scanner.process(
                {
                    "id": "a" * 32,
                    "created_at": "2026-11-11T00:00:00+00:00",
                    "metadata": {"exam_id": None, "preview_rotation": 90},
                },
                image,
            )
            self.assertEqual(queued["preview_rotation"], 90)
            self.assertEqual(client.get("/grade/latest").json()["preview_rotation"], 90)

    def test_native_sensor_geometry_grades_quarter_turned_paper_with_same_intrinsics(
        self,
    ) -> None:
        original = cv2.imread(
            str(EDGE_ROOT / "demo_images/demo-perfect.jpg"), cv2.IMREAD_GRAYSCALE
        )
        paper = original[72:1872, 660:1932]
        template = load_template("demo-v1")
        calibration = Calibration(
            version=1,
            image_width=1920,
            image_height=1080,
            camera_matrix=[[1500, 0, 960], [0, 1500, 540], [0, 0, 1]],
            distortion_coefficients=[0] * 5,
        )
        for rotation in (cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE):
            with self.subTest(rotation=rotation):
                turned = cv2.rotate(paper, rotation)
                height = 1000
                width = round(height * turned.shape[1] / turned.shape[0])
                turned = cv2.resize(turned, (width, height))
                frame = np.full((1080, 1920), 34, np.uint8)
                left = (1920 - width) // 2
                frame[40:1040, left : left + width] = turned
                ok, encoded = cv2.imencode(
                    ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 95]
                )
                self.assertTrue(ok)
                data = encoded.tobytes()
                inspection = inspect_quality(data, self.settings)
                self.assertTrue(inspection.report.accepted, inspection.report.reasons)
                graded = grade_sheet(
                    data, template, resolve_key(template, None), inspection, calibration
                )
                self.assertEqual(graded.report["objective_score"], 10)
                self.assertTrue(graded.report["undistortion_applied"])
                self.assertEqual(graded.images["raw"], data)
