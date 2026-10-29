"""Exercise the HTTP/demo contract using real fixtures, without camera hardware."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient

from edge_node.api import create_app
from edge_node.camera import CameraError, MockCamera, RpicamCamera, create_camera
from edge_node.config import EDGE_ROOT, Settings


class DemoApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings(_env_file=None, mock_camera=True)
        self.app = create_app(self.settings)
        self.client = TestClient(self.app)
        self.process = patch("edge_node.camera.subprocess.run").start()
        self.addCleanup(patch.stopall)
        self.addCleanup(self.client.close)

    def tearDown(self) -> None:
        self.process.assert_not_called()

    def test_health_marks_mock_and_lists_samples(self) -> None:
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["camera_mode"], "mock")
        self.assertTrue(data["camera_available"])
        self.assertEqual(len(data["available_samples"]), 3)
        self.assertEqual(data["default_sample"], "demo-perfect")

    def test_capture_and_preview_decode_at_required_sizes(self) -> None:
        for method, path, size in (
            (self.client.post, "/capture", (2592, 1944)),
            (self.client.get, "/preview", (640, 480)),
        ):
            with self.subTest(path=path):
                response = method(path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["content-type"], "image/jpeg")
                self.assertEqual(response.headers["x-camera-mode"], "mock")
                self.assertEqual(response.headers["x-demo-sample"], "demo-perfect")
                self.assertGreaterEqual(float(response.headers["x-edge-capture-ms"]), 0)
                self.assertEqual(response.headers["cache-control"], "no-store")
                image = cv2.imdecode(
                    np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR
                )
                self.assertIsNotNone(image)
                self.assertEqual((image.shape[1], image.shape[0]), size)

    def test_sample_selection_changes_actual_image_bytes(self) -> None:
        images = []
        for sample in ("demo-perfect", "demo-partial", "demo-skewed"):
            response = self.client.post("/capture", params={"sample": sample})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["x-demo-sample"], sample)
            images.append(response.content)
        self.assertEqual(len(set(images)), 3)

    def test_unknown_and_path_like_samples_are_rejected(self) -> None:
        for sample in ("not-a-sample", "../../etc/passwd"):
            response = self.client.post("/capture", params={"sample": sample})
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.post("/capture").status_code, 200)

    def test_busy_camera_returns_retryable_error_and_preserves_lock(self) -> None:
        lock = self.app.state.capture_lock
        lock.acquire()
        try:
            response = self.client.post("/capture")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.headers["retry-after"], "1")
            self.assertTrue(lock.locked())
        finally:
            lock.release()
        self.assertEqual(self.client.post("/capture").status_code, 200)

    def test_missing_catalog_reports_degraded_health_and_unavailable_capture(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            settings = Settings(
                _env_file=None, mock_camera=True, mock_image_dir=Path(directory)
            )
            with TestClient(create_app(settings)) as client:
                health = client.get("/health")
                self.assertEqual(health.status_code, 503)
                self.assertFalse(health.json()["camera_available"])
                self.assertEqual(client.post("/capture").status_code, 503)

    def test_corrupt_image_fails_without_hardware_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "demo_images"
            shutil.copytree(EDGE_ROOT / "demo_images", root)
            (root / "demo-perfect.jpg").write_bytes(b"broken JPEG")
            settings = Settings(_env_file=None, mock_camera=True, mock_image_dir=root)
            with TestClient(create_app(settings)) as client:
                self.assertEqual(client.get("/health").status_code, 503)
                self.assertEqual(client.post("/capture").status_code, 503)
                # An independent valid sample still works.
                self.assertEqual(
                    client.post("/capture?sample=demo-partial").status_code, 200
                )

    def test_catalog_cannot_reference_files_outside_demo_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            catalog = {
                "samples": [
                    {
                        "id": "demo-perfect",
                        "label": "Bad sample",
                        "capture": "../outside.jpg",
                        "preview": "preview.jpg",
                    }
                ]
            }
            (root / "catalog.json").write_text(json.dumps(catalog))
            with self.assertRaisesRegex(CameraError, "must stay"):
                MockCamera(
                    Settings(_env_file=None, mock_camera=True, mock_image_dir=root)
                )

    def test_live_capture_failure_does_not_select_demo_provider(self) -> None:
        settings = Settings(_env_file=None, mock_camera=False)
        self.assertIsInstance(create_camera(settings), RpicamCamera)
        with (
            patch.object(
                RpicamCamera, "capture", side_effect=CameraError("sensor offline")
            ),
            patch.object(MockCamera, "capture") as mock_capture,
            TestClient(create_app(settings)) as client,
        ):
            response = client.post("/capture")
            self.assertEqual(response.status_code, 503)
            self.assertIn("sensor offline", response.json()["detail"])
            mock_capture.assert_not_called()

    def test_live_mode_rejects_demo_selection(self) -> None:
        settings = Settings(_env_file=None, mock_camera=False)
        with TestClient(create_app(settings)) as client:
            self.assertEqual(
                client.post("/capture?sample=demo-perfect").status_code, 400
            )


if __name__ == "__main__":
    unittest.main()
