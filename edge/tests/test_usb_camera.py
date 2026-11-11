"""USB driver failures, negotiated resolution, and bounded worker capture."""

import unittest
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
from pydantic import ValidationError

from edge_node.camera import (
    CameraError,
    CapturedImage,
    MockCamera,
    RpicamCamera,
    UsbCamera,
    create_camera,
    jpeg_dimensions,
)
from edge_node.config import Settings
from edge_node.usb_capture import capture_usb


class UsbCameraTests(unittest.TestCase):
    def test_provider_selection_is_explicit(self) -> None:
        self.assertIsInstance(create_camera(Settings(_env_file=None)), UsbCamera)
        self.assertIsInstance(
            create_camera(Settings(_env_file=None, camera_backend="rpicam")),
            RpicamCamera,
        )
        self.assertIsInstance(
            create_camera(Settings(_env_file=None, mock_camera=True)), MockCamera
        )
        for device in ("0", "/dev/video2", "/dev/v4l/by-id/usb-Test-video-index0"):
            self.assertEqual(
                Settings(_env_file=None, usb_camera_device=device).usb_camera_device,
                device,
            )
        for device in (
            "https://camera.example",
            "../video",
            "/dev/v4l/by-id/../../secret",
        ):
            with self.assertRaises(ValidationError):
                Settings(_env_file=None, usb_camera_device=device)

    def test_driver_negotiated_size_is_preserved_and_preview_keeps_aspect(self) -> None:
        driver = MagicMock()
        driver.read.return_value = True, np.full((720, 1280, 3), 200, np.uint8)
        with patch("edge_node.usb_capture.cv2.VideoCapture", return_value=driver):
            for preview, size in ((False, (1280, 720)), (True, (640, 360))):
                data = capture_usb("/dev/video0", 1920, 1080, 3, 90, preview)
                self.assertEqual(jpeg_dimensions(data), size)
        self.assertEqual(driver.release.call_count, 2)
        self.assertEqual(driver.read.call_count, 6)

    def test_open_read_and_encoding_failures_release_driver(self) -> None:
        for failure in ("open", "read", "encode"):
            with self.subTest(failure=failure):
                driver = MagicMock()
                driver.isOpened.return_value = failure != "open"
                driver.read.return_value = (
                    (False, None)
                    if failure == "read"
                    else (True, np.ones((480, 640, 3), np.uint8))
                )
                with (
                    patch(
                        "edge_node.usb_capture.cv2.VideoCapture", return_value=driver
                    ),
                    patch(
                        "edge_node.usb_capture.cv2.imencode", return_value=(False, None)
                    ),
                    self.assertRaises(RuntimeError),
                ):
                    capture_usb("0", 1920, 1080, 1, 90, False)
                driver.release.assert_called_once()

    def test_timeout_and_worker_failure_are_actionable_and_next_call_recovers(
        self,
    ) -> None:
        camera = UsbCamera(Settings(_env_file=None, camera_timeout_s=0.2))
        ok, encoded = cv2.imencode(".jpg", np.zeros((720, 1280, 3), np.uint8))
        self.assertTrue(ok)
        engine = MagicMock()
        engine.capture.side_effect = [
            CameraError("USB stream timed out"),
            CameraError("Cannot open /dev/video0"),
            CapturedImage(encoded.tobytes(), 1280, 720, 1, False, "usb"),
        ]
        camera._live = engine
        with patch("edge_node.camera.subprocess.run") as run:
            with self.assertRaisesRegex(CameraError, "timed out"):
                camera.capture()
            with self.assertRaisesRegex(CameraError, "Cannot open"):
                camera.capture()
            result = camera.capture()
            self.assertEqual(
                (result.width, result.height, result.camera_mode), (1280, 720, "usb")
            )
            run.assert_not_called()
            self.assertIs(camera.live, engine)
        with (
            patch("edge_node.camera.subprocess.run") as run,
            self.assertRaises(CameraError),
        ):
            camera.capture(sample="demo-perfect")
        run.assert_not_called()
        camera.close()
        engine.close.assert_called_once()
