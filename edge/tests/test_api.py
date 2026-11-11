"""Exercise the HTTP/demo contract using real fixtures, without camera hardware."""

import json
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient
from gpiozero.pins.mock import MockFactory, MockPWMPin

from edge_node.api import create_app
from edge_node.camera import CameraError, MockCamera, RpicamCamera, create_camera
from edge_node.config import EDGE_ROOT, Settings
from edge_node.indicators import Indicators
from edge_node.quality import assess_quality


class DemoApiTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.dict(
                os.environ, {"LOCAL_DB_PATH": str(Path(directory) / "scanner_local.db")}
            )
        )
        self.settings = Settings(
            _env_file=None, mock_camera=True, indicator_mode="mock"
        )
        self.app = create_app(self.settings)
        self.client = self.enterContext(TestClient(self.app))
        self.process = patch("edge_node.camera.subprocess.run").start()
        self.addCleanup(patch.stopall)

    def tearDown(self) -> None:
        self.process.assert_not_called()

    def test_health_marks_mock_and_lists_samples(self) -> None:
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["camera_mode"], "mock")
        self.assertTrue(data["camera_available"])
        self.assertEqual(len(data["available_samples"]), 7)
        self.assertEqual(data["default_sample"], "demo-perfect")
        self.assertIsNone(data["last_capture"])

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

    def test_quality_measures_pixels_even_with_a_misleading_sample_filename(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "demo_images"
            shutil.copytree(EDGE_ROOT / "demo_images", root)
            blurry_path = root / "demo-blurry.jpg"
            original_blurry = blurry_path.read_bytes()
            perfect = (root / "demo-perfect.jpg").read_bytes()
            settings = Settings(_env_file=None, mock_camera=True, mock_image_dir=root)
            with TestClient(create_app(settings)) as client:
                rejected = client.post("/capture?sample=demo-blurry")
                self.assertEqual(rejected.status_code, 422)
                self.assertIn("blurry", rejected.json()["quality"]["reasons"])
                # Reproduce saving a perfect capture over the blurry fixture.
                blurry_path.write_bytes(perfect)
                accepted = client.post("/capture?sample=demo-blurry")
                self.assertEqual(accepted.status_code, 200)
                self.assertEqual(accepted.content, perfect)
                self.assertEqual(accepted.headers["x-quality-accepted"], "true")
                blurry_path.write_bytes(original_blurry)
                restored = client.post("/capture?sample=demo-blurry")
                self.assertEqual(restored.status_code, 422)
                self.assertLess(
                    restored.json()["quality"]["sharpness"],
                    float(accepted.headers["x-sharpness"]),
                )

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
        settings = Settings(_env_file=None, mock_camera=False, camera_backend="rpicam")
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

    def test_rejection_returns_measurements_and_preview_stays_available(self) -> None:
        for sample, reason in (
            ("demo-blurry", "blurry"),
            ("demo-missing-marker", "missing_markers"),
            ("demo-dark", "too_dark"),
            ("demo-uneven-light", "uneven_lighting"),
        ):
            with self.subTest(sample=sample):
                response = self.client.post("/capture", params={"sample": sample})
                self.assertEqual(response.status_code, 422)
                data = response.json()
                self.assertFalse(data["quality"]["accepted"])
                self.assertIn(reason, data["quality"]["reasons"])
                self.assertTrue(data["quality"]["guidance"])
                self.assertEqual(response.headers["x-quality-accepted"], "false")
                self.assertEqual(response.headers["cache-control"], "no-store")
                preview = self.client.get("/preview", params={"sample": sample})
                self.assertEqual(preview.status_code, 200)
                self.assertEqual(preview.headers["content-type"], "image/jpeg")
                self.assertNotIn("x-quality-accepted", preview.headers)
        self.assertEqual(self.client.post("/capture").status_code, 200)

    def test_report_and_health_follow_the_latest_measured_input(self) -> None:
        ids = []
        for sample, accepted in (("demo-dark", False), ("demo-perfect", True)):
            response = self.client.post("/quality", params={"sample": sample})
            self.assertEqual(response.status_code, 200)
            report = response.json()
            self.assertEqual(report["quality"]["accepted"], accepted)
            self.assertEqual(report["demo_sample"], sample)
            self.assertEqual(report["camera_mode"], "mock")
            self.assertEqual(report["capture_id"], response.headers["x-capture-id"])
            self.assertEqual((report["width"], report["height"]), (2592, 1944))
            self.assertGreaterEqual(report["capture_ms"], 0)
            self.assertGreater(report["quality_ms"], 0)
            self.assertGreaterEqual(report["total_ms"], report["quality_ms"])
            health = self.client.get("/health")
            self.assertEqual(health.status_code, 200)  # Poor paper is not an outage.
            self.assertEqual(health.json()["last_capture"], report)
            ids.append(report["capture_id"])
        self.assertEqual(len(set(ids)), 2)

    def test_accepted_capture_preserves_source_bytes_and_correlates_report(
        self,
    ) -> None:
        response = self.client.post("/capture?sample=demo-skewed")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.content, (EDGE_ROOT / "demo_images/demo-skewed.jpg").read_bytes()
        )
        self.assertEqual(response.headers["x-quality-accepted"], "true")
        self.assertEqual(response.headers["x-marker-ids"], "0,1,2,3")
        self.assertGreater(float(response.headers["x-brightness"]), 100)
        self.assertLessEqual(float(response.headers["x-illumination-cv"]), 0.10)
        report = self.client.get("/health").json()["last_capture"]
        self.assertEqual(report["capture_id"], response.headers["x-capture-id"])
        self.assertEqual(
            str(report["quality_ms"]), response.headers["x-edge-quality-ms"]
        )

    def test_quality_error_releases_lock_without_publishing_a_false_report(
        self,
    ) -> None:
        with patch(
            "edge_node.api.assess_quality", side_effect=CameraError("bad pixels")
        ):
            response = self.client.post("/quality")
        self.assertEqual(response.status_code, 503)
        self.assertIsNone(self.client.get("/health").json()["last_capture"])
        self.assertEqual(self.client.post("/quality").status_code, 200)

    def test_lock_covers_quality_processing_and_health_remains_responsive(self) -> None:
        entered, release = Event(), Event()

        def delayed_assessment(jpeg: bytes, settings: Settings):
            entered.set()
            if not release.wait(timeout=5):
                raise RuntimeError("Test did not release the quality worker")
            return assess_quality(jpeg, settings)

        with (
            patch("edge_node.api.assess_quality", side_effect=delayed_assessment),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            request = pool.submit(self.client.post, "/quality")
            try:
                self.assertTrue(entered.wait(timeout=5))
                health = self.client.get("/health")
                self.assertEqual(health.status_code, 200)
                active = health.json()["runtime"]["in_flight"]
                self.assertEqual(active["operation"], "quality")
                self.assertGreaterEqual(active["elapsed_ms"], 0)
                response = self.client.post("/capture")
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.headers["retry-after"], "1")
                runtime = self.client.get("/health").json()["runtime"]
                self.assertEqual(runtime["counts"]["busy"], 1)
                self.assertEqual(
                    runtime["in_flight"]["capture_id"], active["capture_id"]
                )
            finally:
                release.set()
            self.assertEqual(request.result(timeout=5).status_code, 200)
            runtime = self.client.get("/health").json()["runtime"]
            self.assertIsNone(runtime["in_flight"])
            self.assertEqual(runtime["completed"], 1)
            self.assertEqual(runtime["counts"]["accepted"], 1)

    def test_feedback_follows_acceptance_and_polling_does_not_retrigger_sound(
        self,
    ) -> None:
        self.assertEqual(self.client.post("/capture").status_code, 200)
        health = self.client.get("/health").json()
        feedback = health["indicators"]
        self.assertEqual(feedback["mode"], "mock")
        self.assertEqual(feedback["state"], "accepted")
        self.assertTrue(feedback["green_on"])
        self.assertFalse(feedback["red_on"])
        self.assertEqual(feedback["success_tones_started"], 1)
        self.assertEqual(feedback["capture_id"], health["last_capture"]["capture_id"])
        self.client.get("/preview?sample=demo-dark")
        self.client.get("/health")
        self.assertEqual(
            self.client.get("/health").json()["indicators"]["success_tones_started"], 1
        )
        rejected = self.client.post("/quality?sample=demo-dark").json()
        self.assertFalse(rejected["quality"]["accepted"])
        feedback = rejected["indicators"]
        self.assertEqual(feedback["state"], "rejected")
        self.assertFalse(feedback["green_on"])
        self.assertTrue(feedback["red_on"])
        self.assertTrue(feedback["tone_playing"])
        self.assertEqual(feedback["failure_tones_started"], 1)
        self.assertEqual(feedback["success_tones_started"], 1)

    def test_capture_error_uses_failure_feedback_and_next_success_recovers(
        self,
    ) -> None:
        with patch(
            "edge_node.api.assess_quality", side_effect=CameraError("bad pixels")
        ):
            self.assertEqual(self.client.post("/capture").status_code, 503)
        feedback = self.client.get("/health").json()["indicators"]
        self.assertEqual(feedback["state"], "error")
        self.assertTrue(feedback["red_on"])
        self.assertEqual(feedback["failure_tones_started"], 1)
        accepted = self.client.post("/quality").json()
        self.assertEqual(accepted["indicators"]["state"], "accepted")
        self.assertEqual(accepted["indicators"]["success_tones_started"], 1)

    def test_output_failure_degrades_health_without_losing_the_quality_result(
        self,
    ) -> None:
        factory = MockFactory(pin_class=MockPWMPin)
        settings = Settings(_env_file=None, mock_camera=True, indicator_mode="gpio")

        def simulated_gpio(config: Settings) -> Indicators:
            return Indicators(config, pin_factory=factory)

        with (
            patch("edge_node.api.Indicators", side_effect=simulated_gpio),
            TestClient(create_app(settings)) as client,
            patch.object(
                client.app.state.indicators._buzzer,
                "on",
                side_effect=OSError("GPIO lost"),
            ),
        ):
            result = client.post("/quality")
            self.assertEqual(result.status_code, 200)
            self.assertTrue(result.json()["quality"]["accepted"])
            self.assertFalse(result.json()["indicators"]["available"])
            health = client.get("/health")
            self.assertEqual(health.status_code, 503)
            self.assertTrue(health.json()["camera_available"])
            self.assertEqual(health.json()["indicators"]["mode"], "gpio")
            self.assertIn("GPIO lost", health.json()["indicators"]["detail"])

    def test_led_feedback_can_run_with_the_buzzer_disabled(self) -> None:
        settings = Settings(
            _env_file=None,
            mock_camera=True,
            indicator_mode="mock",
            green_led_pin=24,
            red_led_pin=25,
            buzzer_pin=23,
            buzzer_enabled=False,
        )
        with TestClient(create_app(settings)) as client:
            for sample, accepted in (("demo-perfect", True), ("demo-dark", False)):
                report = client.post("/quality", params={"sample": sample}).json()
                feedback = report["indicators"]
                self.assertEqual(feedback["green_on"], accepted)
                self.assertEqual(feedback["red_on"], not accepted)
                self.assertFalse(feedback["buzzer_enabled"])
                self.assertFalse(feedback["tone_playing"])
                self.assertEqual(feedback["success_tones_started"], 0)
                self.assertEqual(
                    feedback["pins_bcm"], {"green_led": 24, "red_led": 25, "buzzer": 23}
                )
            self.assertEqual(client.get("/health").status_code, 200)

    def test_feedback_expires_while_the_last_scan_result_remains_available(
        self,
    ) -> None:
        for sample, state in (("demo-perfect", "accepted"), ("demo-dark", "rejected")):
            response = self.client.post("/quality", params={"sample": sample})
            capture_id = response.json()["capture_id"]
            Event().wait(0.60)
            data = self.client.get("/health").json()
            feedback = data["indicators"]
            self.assertFalse(feedback["feedback_active"])
            self.assertFalse(feedback["green_on"])
            self.assertFalse(feedback["red_on"])
            self.assertFalse(feedback["tone_playing"])
            self.assertEqual(feedback["state"], state)
            self.assertEqual(data["last_capture"]["capture_id"], capture_id)

    def test_missing_startup_catalog_recovers_after_files_are_restored(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = Settings(
                _env_file=None,
                mock_camera=True,
                indicator_mode="mock",
                mock_image_dir=root,
            )
            with TestClient(create_app(settings)) as client:
                health = client.get("/health")
                self.assertEqual(health.status_code, 503)
                instance = health.json()["runtime"]["instance_id"]
                self.assertEqual(client.post("/capture").status_code, 503)
                shutil.copytree(EDGE_ROOT / "demo_images", root, dirs_exist_ok=True)
                self.assertEqual(client.get("/health").status_code, 200)
                self.assertEqual(client.post("/capture").status_code, 200)
                data = client.get("/health").json()
                self.assertEqual(data["runtime"]["instance_id"], instance)
                self.assertEqual(data["runtime"]["counts"]["capture_error"], 1)
                self.assertEqual(data["runtime"]["counts"]["accepted"], 1)

    def test_file_failure_recovers_in_place_and_retains_error_history(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "fixtures"
            shutil.copytree(EDGE_ROOT / "demo_images", root)
            settings = Settings(
                _env_file=None,
                mock_camera=True,
                indicator_mode="mock",
                mock_image_dir=root,
            )
            original = (root / "demo-perfect.jpg").read_bytes()
            with TestClient(create_app(settings)) as client:
                baseline = client.post("/quality").json()
                (root / "demo-perfect.jpg").write_bytes(b"broken pixels")
                failed = client.post("/capture")
                self.assertEqual(failed.status_code, 503)
                self.assertEqual(failed.headers["cache-control"], "no-store")
                self.assertEqual(client.get("/health").status_code, 503)
                (root / "demo-perfect.jpg").write_bytes(original)
                self.assertEqual(client.get("/health").status_code, 200)
                self.assertEqual(client.post("/capture").status_code, 200)
                Event().wait(0.60)
                data = client.get("/health").json()
                runtime = data["runtime"]
                self.assertEqual(runtime["completed"], 3)
                self.assertEqual(runtime["counts"]["accepted"], 2)
                self.assertEqual(runtime["last_error"]["kind"], "capture_error")
                self.assertNotEqual(
                    runtime["last_error"]["capture_id"], baseline["capture_id"]
                )
                self.assertIsNone(runtime["in_flight"])
                self.assertFalse(data["indicators"]["feedback_active"])
                self.assertFalse(data["indicators"]["green_on"])
                self.assertFalse(data["indicators"]["red_on"])

    def test_unexpected_processing_error_is_reported_and_does_not_poison_next_capture(
        self,
    ) -> None:
        with patch("edge_node.api.assess_quality", side_effect=ValueError("bad state")):
            failed = self.client.post("/quality")
        self.assertEqual(failed.status_code, 500)
        self.assertNotIn("bad state", failed.json()["detail"])
        self.assertEqual(self.client.post("/quality").status_code, 200)
        runtime = self.client.get("/health").json()["runtime"]
        self.assertEqual(runtime["completed"], 2)
        self.assertEqual(runtime["counts"]["internal_error"], 1)
        self.assertEqual(runtime["counts"]["accepted"], 1)
        self.assertEqual(runtime["last_error"]["detail"], "bad state")
        self.assertIsNone(runtime["in_flight"])
        self.assertGreaterEqual(runtime["uptime_s"], 0)


if __name__ == "__main__":
    unittest.main()
