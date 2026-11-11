"""Subprocess and filesystem boundary tests; these never access a real camera."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import cv2
import numpy as np

from edge_node.camera import (
    CAPTURE_SIZE,
    PREVIEW_SIZE,
    CameraError,
    CapturedImage,
    RpicamCamera,
    jpeg_dimensions,
    main,
)
from edge_node.config import Settings


class CameraTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Real JPEG encodings, generated locally; not evidence of camera accuracy.
        cls.images: dict[tuple[int, int], bytes] = {}
        for width, height in (CAPTURE_SIZE, PREVIEW_SIZE):
            ok, encoded = cv2.imencode(
                ".jpg", np.zeros((height, width, 3), dtype=np.uint8)
            )
            assert ok
            cls.images[width, height] = encoded.tobytes()

    def setUp(self) -> None:
        self.camera = RpicamCamera(Settings(_env_file=None, mock_camera=False))

    def test_full_resolution_command_and_binary_result(self) -> None:
        jpeg = self.images[CAPTURE_SIZE]
        with patch(
            "edge_node.camera.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0, jpeg, b"camera log"),
        ) as run:
            result = self.camera.capture()
        args, kwargs = run.call_args
        command = args[0]
        self.assertEqual(command[command.index("--width") + 1], "2592")
        self.assertEqual(command[command.index("--height") + 1], "1944")
        self.assertEqual(command[command.index("--mode") + 1], "2592:1944:10:P")
        self.assertIn("--nopreview", command)
        self.assertEqual(command[command.index("--output") + 1], "-")
        self.assertNotIn("shell", kwargs)
        self.assertEqual(kwargs["timeout"], 10)
        self.assertEqual(result.jpeg, jpeg)
        self.assertGreater(result.capture_ms, 0)
        self.assertFalse(result.preview)

    def test_preview_uses_binned_full_field_mode(self) -> None:
        with patch(
            "edge_node.camera.subprocess.run",
            return_value=subprocess.CompletedProcess([], 0, self.images[PREVIEW_SIZE]),
        ) as run:
            image = self.camera.capture(preview=True)
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("--mode") + 1], "1296:972:10:P")
        self.assertEqual((image.width, image.height), PREVIEW_SIZE)
        self.assertTrue(image.preview)

    def test_wrong_size_is_rejected(self) -> None:
        with (
            patch(
                "edge_node.camera.subprocess.run",
                return_value=subprocess.CompletedProcess(
                    [], 0, self.images[PREVIEW_SIZE]
                ),
            ),
            self.assertRaisesRegex(CameraError, "expected 2592x1944"),
        ):
            self.camera.capture()

    def test_corrupt_output_is_rejected(self) -> None:
        for jpeg in (
            b"",
            b"not jpeg",
            self.images[CAPTURE_SIZE][:-2],
            b"\xff\xd8\xff\xd9",
        ):
            with self.subTest(output=jpeg[:10]), self.assertRaises(CameraError):
                jpeg_dimensions(jpeg)

    def test_missing_binary_and_timeout_are_reported(self) -> None:
        for error, message in (
            (FileNotFoundError(), "command not found"),
            (subprocess.TimeoutExpired("rpicam-still", 10), "timed out"),
        ):
            with (
                self.subTest(error=error),
                patch("edge_node.camera.subprocess.run", side_effect=error),
                self.assertRaisesRegex(CameraError, message),
            ):
                self.camera.capture()

    def test_device_failure_keeps_diagnostic_message(self) -> None:
        with (
            patch(
                "edge_node.camera.subprocess.run",
                side_effect=subprocess.CalledProcessError(
                    1, "rpicam-still", stderr=b"ERROR: no cameras available"
                ),
            ),
            self.assertRaisesRegex(CameraError, "no cameras available"),
        ):
            self.camera.capture()

    def test_timeout_keeps_camera_diagnostic_message(self) -> None:
        with (
            patch(
                "edge_node.camera.subprocess.run",
                side_effect=subprocess.TimeoutExpired(
                    "rpicam-still", 10, stderr=b"Camera frontend has timed out"
                ),
            ),
            self.assertRaisesRegex(CameraError, "Camera frontend has timed out"),
        ):
            self.camera.capture()

    def test_mock_setting_cannot_trigger_physical_camera(self) -> None:
        camera = RpicamCamera(Settings(_env_file=None, mock_camera=True))
        with (
            patch("edge_node.camera.subprocess.run") as run,
            self.assertRaisesRegex(CameraError, "MOCK_CAMERA=true"),
        ):
            camera.capture()
        run.assert_not_called()

    def test_cli_batch_saves_distinct_images_and_json_records(self) -> None:
        jpeg = self.images[CAPTURE_SIZE]
        captured = CapturedImage(jpeg, *CAPTURE_SIZE, 123.4, False)
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("sys.argv", ["camera", "--count", "2"]),
            patch(
                "edge_node.camera.Settings",
                return_value=Settings(
                    _env_file=None,
                    mock_camera=False,
                    camera_backend="rpicam",
                    capture_dir=Path(directory),
                ),
            ),
            patch.object(RpicamCamera, "capture", return_value=captured),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(main(), 0)
            records = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual(len(records), 2)
            self.assertNotEqual(records[0]["path"], records[1]["path"])
            for record in records:
                self.assertEqual(Path(record["path"]).read_bytes(), jpeg)

    def test_cli_never_overwrites_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "existing.jpg"
            target.write_bytes(b"keep this file")
            with (
                patch("sys.argv", ["camera", "--output", str(target)]),
                patch.object(RpicamCamera, "capture") as capture,
            ):
                self.assertEqual(main(), 1)
            self.assertEqual(target.read_bytes(), b"keep this file")
            capture.assert_not_called()

    @unittest.skipUnless(
        os.name == "posix", "Executable camera stubs use a POSIX shebang"
    )
    def test_real_subprocess_deadline_kills_the_stub_and_the_next_capture_recovers(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sample = root / "source.jpg"
            sample.write_bytes(self.images[CAPTURE_SIZE])
            flag = root / "stall"
            flag.touch()
            pid = root / "pid"
            executable = root / "camera-stub"
            executable.write_text(
                f"#!{sys.executable}\n"
                "import os,sys,time\nfrom pathlib import Path\n"
                f"Path({str(pid)!r}).write_text(str(os.getpid()))\n"
                f"if Path({str(flag)!r}).exists(): time.sleep(5)\n"
                f"sys.stdout.buffer.write(Path({str(sample)!r}).read_bytes())\n"
            )
            executable.chmod(0o700)
            camera = RpicamCamera(
                Settings(
                    _env_file=None,
                    mock_camera=False,
                    camera_command=str(executable),
                    camera_timeout_s=0.7,
                )
            )
            started = perf_counter()
            with self.assertRaisesRegex(CameraError, "timed out"):
                camera.capture()
            self.assertLess(perf_counter() - started, 2)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(pid.read_text()), 0)
            flag.unlink()
            self.assertEqual(camera.capture().jpeg, self.images[CAPTURE_SIZE])


if __name__ == "__main__":
    unittest.main()
