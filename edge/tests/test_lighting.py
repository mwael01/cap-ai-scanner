"""Tests for BCM12 scan box illumination and web peripheral test endpoints."""

from __future__ import annotations

import http.client
import json
import socket
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

import uvicorn
from fastapi.testclient import TestClient
from gpiozero.pins.mock import MockFactory, MockPWMPin
from pydantic import ValidationError

from edge_node.api import create_app
from edge_node.camera import MockCamera, UsbCamera
from edge_node.config import Settings
from edge_node.lighting import LightingController
from edge_node.peripherals_test import run_peripherals_test
from edge_node.reset_outputs import reset_gpio
from edge_node.scanner import Scanner, ScannerOptions


class LightingControllerTests(unittest.TestCase):
    def test_disabled_flag_never_turns_on(self) -> None:
        settings = Settings(_env_file=None)
        ctrl = LightingController(settings, enabled=False)
        try:
            self.assertFalse(ctrl.turn_on())
            with ctrl.illuminate() as lit:
                self.assertFalse(lit)
            snap = ctrl.snapshot()
            self.assertEqual(snap["mode"], "disabled")
            self.assertFalse(snap["available"])
            self.assertFalse(snap["on"])
        finally:
            ctrl.close()

    def test_mock_mode_illuminate_always_turns_off_on_exception(self) -> None:
        factory = MockFactory(pin_class=MockPWMPin)
        settings = Settings(
            _env_file=None,
            lighting_pin=12,
            lighting_warmup_ms=5,
        )
        ctrl = LightingController(settings, pin_factory=factory)
        try:
            pin = factory.pin(12)
            self.assertFalse(bool(pin.state))
            with self.assertRaises(RuntimeError):
                with ctrl.illuminate() as lit:
                    self.assertTrue(lit)
                    self.assertTrue(bool(pin.state))
                    self.assertTrue(ctrl.snapshot()["on"])
                    raise RuntimeError("capture failed")
            self.assertFalse(bool(pin.state))
            self.assertFalse(ctrl.snapshot()["on"])
        finally:
            ctrl.close()
            factory.close()

    def test_mock_mode_pulse_turns_off_after_duration(self) -> None:
        factory = MockFactory(pin_class=MockPWMPin)
        settings = Settings(
            _env_file=None,
            lighting_pin=12,
            lighting_warmup_ms=0,
        )
        ctrl = LightingController(settings, pin_factory=factory)
        try:
            pin = factory.pin(12)
            self.assertTrue(ctrl.pulse(0.05))
            self.assertTrue(bool(pin.state))
            time.sleep(0.15)
            self.assertFalse(bool(pin.state))
            self.assertFalse(ctrl.snapshot()["on"])
        finally:
            ctrl.close()
            factory.close()

    def test_illuminate_preserves_manual_hold_and_skips_warmup(self) -> None:
        factory = MockFactory(pin_class=MockPWMPin)
        settings = Settings(
            _env_file=None,
            lighting_pin=12,
            lighting_warmup_ms=250,
        )
        ctrl = LightingController(settings, pin_factory=factory)
        try:
            pin = factory.pin(12)
            self.assertTrue(ctrl.turn_on())
            self.assertTrue(bool(pin.state))
            self.assertEqual(ctrl.snapshot()["holders"], ["manual"])

            started = time.monotonic()
            with ctrl.illuminate() as lit:
                elapsed = time.monotonic() - started
                self.assertTrue(lit)
                self.assertLess(elapsed, 0.15)
                self.assertTrue(bool(pin.state))
                holders = ctrl.snapshot()["holders"]
                self.assertIn("manual", holders)
                self.assertTrue(any(h.startswith("capture:") for h in holders))

            self.assertTrue(bool(pin.state))
            self.assertEqual(ctrl.snapshot()["holders"], ["manual"])
            ctrl.turn_off()
            self.assertFalse(bool(pin.state))
            self.assertEqual(ctrl.snapshot()["holders"], [])
        finally:
            ctrl.close()
            factory.close()

    def test_concurrent_holders_stay_on_until_last_releases_and_force_off(
        self,
    ) -> None:
        factory = MockFactory(pin_class=MockPWMPin)
        settings = Settings(
            _env_file=None,
            lighting_pin=12,
            lighting_warmup_ms=0,
        )
        ctrl = LightingController(settings, pin_factory=factory)
        try:
            pin = factory.pin(12)
            self.assertTrue(ctrl.hold("auto_capture"))
            self.assertTrue(ctrl.hold("preview:1"))
            self.assertTrue(bool(pin.state))
            self.assertEqual(ctrl.snapshot()["holders"], ["auto_capture", "preview:1"])

            ctrl.release("preview:1")
            self.assertTrue(bool(pin.state))
            self.assertEqual(ctrl.snapshot()["holders"], ["auto_capture"])

            # Non-forced turn_off only clears manual/pulse holds.
            ctrl.turn_off()
            self.assertTrue(bool(pin.state))

            # Forced turn_off clears all holders immediately.
            ctrl.turn_off(force=True)
            self.assertFalse(bool(pin.state))
            self.assertEqual(ctrl.snapshot()["holders"], [])
        finally:
            ctrl.close()
            factory.close()

    def test_pin_collision_raises_validation_error(self) -> None:
        with self.assertRaises(ValidationError):
            Settings(
                _env_file=None,
                lighting_pin=23,
                buzzer_pin=23,
            )

    def test_reset_gpio_includes_lighting_pin_when_gpio(self) -> None:
        calls: list[tuple[str, int]] = []

        class FakeLgpio:
            SET_PULL_DOWN = 1

            @staticmethod
            def gpiochip_open(chip: int) -> int:
                return 99

            @staticmethod
            def gpio_claim_output(handle: int, pin: int, value: int) -> None:
                calls.append(("out", pin))

            @staticmethod
            def gpio_free(handle: int, pin: int) -> None:
                calls.append(("free", pin))

            @staticmethod
            def gpio_claim_input(handle: int, pin: int, flags: int) -> None:
                calls.append(("in", pin))

            @staticmethod
            def gpiochip_close(handle: int) -> None:
                calls.append(("close", handle))

        settings = Settings(
            _env_file=None,
            lighting_pin=12,
            display_enabled=False,
        )
        with patch.dict("sys.modules", {"lgpio": FakeLgpio}):
            reset_gpio(settings)

        self.assertEqual(
            calls,
            [
                ("out", 24),
                ("free", 24),
                ("in", 24),
                ("out", 25),
                ("free", 25),
                ("in", 25),
                ("out", 23),
                ("free", 23),
                ("in", 23),
                ("out", 12),
                ("free", 12),
                ("in", 12),
                ("close", 99),
            ],
        )


class PeripheralEndpointsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.settings = Settings(
            _env_file=None,
            mock_camera=True,
            capture_dir=base / "captures",
            local_db_path=base / "scanner.db",
            calibration_dir=base / "calibration",
            lighting_warmup_ms=0,
            display_enabled=True,
            display_mode="mock",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_peripherals_status_and_test_endpoints(self) -> None:
        app = create_app(self.settings)
        with TestClient(app) as client:
            status_res = client.get("/peripherals/status")
            self.assertEqual(status_res.status_code, 200)
            status = status_res.json()
            self.assertEqual(status["indicators"]["mode"], "mock")
            self.assertEqual(status["indicators"]["buzzer_type"], "active")
            self.assertEqual(status["lighting"]["mode"], "mock")
            self.assertEqual(status["display"]["mode"], "mock")

            # Test indicators (LEDs + buzzer)
            ind_res = client.post(
                "/peripherals/test",
                json={"target": "indicators", "state": "accepted"},
            )
            self.assertEqual(ind_res.status_code, 200)
            ind_data = ind_res.json()
            self.assertEqual(ind_data["indicators"]["state"], "accepted")
            self.assertTrue(ind_data["indicators"]["green_on"])
            self.assertGreaterEqual(ind_data["indicators"]["success_tones_started"], 1)

            # Test display pattern (background worker updates asynchronously)
            disp_res = client.post(
                "/peripherals/test",
                json={"target": "display", "state": "pattern"},
            )
            self.assertEqual(disp_res.status_code, 200)
            screen = disp_res.json()["display"]["current_screen"]
            for _ in range(20):
                if screen == "test_pattern":
                    break
                time.sleep(0.02)
                screen = client.get("/peripherals/status").json()["display"][
                    "current_screen"
                ]
            self.assertEqual(screen, "test_pattern")

            spatial_res = client.post(
                "/peripherals/test",
                json={"target": "display", "state": "left"},
            )
            self.assertEqual(spatial_res.status_code, 200)
            app.state.display._queue.join()
            self.assertEqual(app.state.display.current_screen, "test_left")
            image = app.state.display._driver.last_image
            self.assertIsNone(image.crop((120, 0, 240, 240)).getbbox())

            # Test lighting on/off
            on_res = client.post(
                "/peripherals/test", json={"target": "lighting", "state": "on"}
            )
            self.assertEqual(on_res.status_code, 200)
            self.assertTrue(on_res.json()["lighting"]["on"])

            off_res = client.post(
                "/peripherals/test", json={"target": "lighting", "state": "off"}
            )
            self.assertEqual(off_res.status_code, 200)
            self.assertFalse(off_res.json()["lighting"]["on"])

            # Test all
            all_res = client.post("/peripherals/test", json={"target": "all"})
            self.assertEqual(all_res.status_code, 200)
            self.assertTrue(all_res.json()["ok"])

            # Invalid state returns 422
            bad_res = client.post(
                "/peripherals/test",
                json={"target": "indicators", "state": "bogus"},
            )
            self.assertEqual(bad_res.status_code, 422)

    def test_run_peripherals_test_cli_helper(self) -> None:
        result = run_peripherals_test(self.settings, pulse_s=0.05)
        self.assertTrue(result["ok"])
        self.assertTrue(result["indicators"]["available"])
        self.assertTrue(result["lighting"]["available"])
        self.assertTrue(result["display"]["driver_available"])

    def test_camera_test_and_calibration_sample_illuminate_during_capture(
        self,
    ) -> None:
        app = create_app(self.settings)
        observed_on: list[bool] = []
        original_capture = MockCamera.capture

        def spy_capture(cam, *args, **kwargs):
            observed_on.append(app.state.lighting.snapshot()["on"])
            return original_capture(cam, *args, **kwargs)

        with patch.object(MockCamera, "capture", spy_capture):
            with TestClient(app) as client:
                test_res = client.post("/camera/test", json={"distance_cm": 30})
                self.assertEqual(test_res.status_code, 200)
                self.assertFalse(app.state.lighting.snapshot()["on"])

                session_res = client.post("/calibration/sessions", json={})
                self.assertEqual(session_res.status_code, 201)
                session_id = session_res.json()["id"]

                # Demo exam image has no checkerboard corners -> 422,
                # but lighting must still energize during capture and turn off after.
                sample_res = client.post(f"/calibration/sessions/{session_id}/samples")
                self.assertEqual(sample_res.status_code, 422)
                self.assertFalse(app.state.lighting.snapshot()["on"])

        self.assertEqual(observed_on, [True, True])

    def test_scanner_auto_capture_holds_and_releases_lighting(self) -> None:
        factory = MockFactory(pin_class=MockPWMPin)
        settings = self.settings.model_copy(
            update={
                "mock_camera": False,
                "camera_backend": "usb",
                "lighting_on_auto_capture": True,
            }
        )
        usb_cam = UsbCamera(settings)
        lighting = LightingController(settings, pin_factory=factory)
        scanner = Scanner(settings, lambda: usb_cam, lambda _job, _img: {})
        scanner.lighting = lighting
        try:
            pin = factory.pin(12)
            self.assertFalse(bool(pin.state))

            scanner.configure(ScannerOptions(enabled=True))
            self.assertTrue(bool(pin.state))
            self.assertEqual(lighting.snapshot()["holders"], ["auto_capture"])

            scanner.configure(ScannerOptions(enabled=False))
            self.assertFalse(bool(pin.state))
            self.assertEqual(lighting.snapshot()["holders"], [])

            scanner.configure(ScannerOptions(enabled=True))
            self.assertTrue(bool(pin.state))
            scanner.close()
            self.assertFalse(bool(pin.state))
            self.assertEqual(lighting.snapshot()["holders"], [])
        finally:
            lighting.close()
            factory.close()

    def test_preview_stream_holds_lighting_and_releases_on_disconnect(self) -> None:
        sample_jpeg = (
            Path(__file__).resolve().parents[1]
            / "demo_images"
            / "demo-perfect-preview.jpg"
        ).read_bytes()

        class FakeLive:
            def __init__(self) -> None:
                self.viewers = 0
                self.seq = 0

            def status(self) -> dict:
                return {"viewers": self.viewers, "worker_starts": 0}

            def start(self) -> None:
                pass

            @contextmanager
            def subscription(self):
                self.viewers += 1
                try:
                    yield
                finally:
                    self.viewers -= 1

            def preview_after(self, sequence: int):
                self.seq += 1
                return (max(sequence + 1, self.seq), sample_jpeg)

            @staticmethod
            def multipart(sequence: int, data: bytes) -> bytes:
                return (
                    b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                    + str(len(data)).encode()
                    + b"\r\n\r\n"
                    + data
                    + b"\r\n"
                )

            def close(self) -> None:
                pass

        settings = self.settings.model_copy(
            update={
                "mock_camera": False,
                "camera_backend": "usb",
                "lighting_on_preview": True,
            }
        )
        fake_cam = UsbCamera(settings)
        fake_cam._live = FakeLive()

        with patch("edge_node.api.create_camera", return_value=fake_cam):
            app = create_app(settings)

        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=2)
        )
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()

        def wait_until(predicate, timeout: float = 3.0) -> None:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if predicate():
                    return
                time.sleep(0.02)
            self.fail("Condition did not become true before deadline")

        try:
            wait_until(lambda: server.started)
            self.assertFalse(app.state.lighting.snapshot()["on"])

            # 1. Normal connect -> lighting ON -> disconnect -> lighting OFF.
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            conn.request("GET", "/preview/stream")
            res = conn.getresponse()
            self.assertEqual(res.status, 200)
            self.assertIn(b"--frame", res.readline())
            snap = app.state.lighting.snapshot()
            self.assertTrue(snap["on"])
            self.assertTrue(any(h.startswith("preview:") for h in snap["holders"]))
            res.close()
            conn.close()
            wait_until(lambda: not app.state.lighting.snapshot()["on"])
            self.assertEqual(app.state.lighting.snapshot()["holders"], [])

            # 2. Explicit dashboard Turn OFF immediately overrides active preview hold.
            conn2 = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            conn2.request("GET", "/preview/stream")
            res2 = conn2.getresponse()
            self.assertEqual(res2.status, 200)
            self.assertIn(b"--frame", res2.readline())
            self.assertTrue(app.state.lighting.snapshot()["on"])

            ctrl_conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            ctrl_conn.request(
                "POST",
                "/peripherals/test",
                body=json.dumps({"target": "lighting", "state": "off"}),
                headers={"Content-Type": "application/json"},
            )
            off_res = ctrl_conn.getresponse()
            self.assertEqual(off_res.status, 200)
            off_body = json.loads(off_res.read().decode("utf-8"))
            self.assertFalse(off_body["lighting"]["on"])
            ctrl_conn.close()

            res2.close()
            conn2.close()
            wait_until(lambda: fake_cam._live.viewers == 0)
            self.assertEqual(app.state.lighting.snapshot()["holders"], [])
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            listener.close()
