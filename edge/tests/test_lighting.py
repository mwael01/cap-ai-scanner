"""Tests for BCM12 scan box illumination and web peripheral test endpoints."""

from __future__ import annotations

import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from gpiozero.pins.mock import MockFactory, MockPWMPin
from pydantic import ValidationError

from edge_node.api import create_app
from edge_node.config import Settings
from edge_node.lighting import LightingController
from edge_node.peripherals_test import run_peripherals_test
from edge_node.reset_outputs import reset_gpio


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
