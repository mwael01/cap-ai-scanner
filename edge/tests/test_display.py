"""Unit tests for the ST7789 240x240 SPI display subsystem."""

import threading
import unittest
from unittest.mock import patch

from PIL import Image
from pydantic import ValidationError

from edge_node import display_renderer
from edge_node.config import Settings
from edge_node.display import DisplayManager
from edge_node.st7789 import MockST7789Driver


class ST7789DisplayTests(unittest.TestCase):
    def test_mock_driver_receives_frames_and_commands(self) -> None:
        driver = MockST7789Driver(rotation=0)
        self.assertTrue(driver.is_open)
        driver.reset()
        driver.initialize()
        self.assertIn("RESET", driver.command_log)
        self.assertIn("INIT", driver.command_log)

        # Send test image
        img = Image.new("RGB", (240, 240), (255, 0, 0))
        driver.display_image(img)
        self.assertEqual(driver.render_count, 1)
        self.assertIsNotNone(driver.last_bytes)
        self.assertEqual(len(driver.last_bytes), 240 * 240 * 2)

        driver.close()
        self.assertFalse(driver.is_open)
        self.assertIn("CLOSE", driver.command_log)

    def test_renderer_generates_all_screens_without_error(self) -> None:
        screens = [
            display_renderer.render_standby(
                "192.168.0.144", 8001, "AUTO-CAPTURE", True
            ),
            display_renderer.render_capturing("TEST EXPOSURE"),
            display_renderer.render_quality(150.0, 120.0, 4, 0.05, 0.10, True),
            display_renderer.render_quality(60.0, 120.0, 2, 0.18, 0.10, False),
            display_renderer.render_accepted(
                "Student Name", "101", 9.5, 10.0, "MCQ: 5/5", 350.0
            ),
            display_renderer.render_rejected(
                "Blurry frame", "Sharpness 70.0 < 120.0", "Hold steady"
            ),
            display_renderer.render_gate("HOLD_STILL", "KEEP SHEET STILL"),
            display_renderer.render_test_pattern(),
        ]
        for img in screens:
            self.assertEqual(img.size, (240, 240))
            self.assertEqual(img.mode, "RGB")

    def test_display_manager_queue_and_state_transitions(self) -> None:
        settings = Settings(_env_file=None, display_mode="mock", display_hold_s=0.2)
        manager = DisplayManager(settings)
        self.addCleanup(manager.close)

        self.assertEqual(manager.current_screen, "standby")
        manager.show_capturing()
        manager._queue.join()
        self.assertEqual(manager.current_screen, "capturing")

        manager.show_quality(145.0, 120.0, 4, 0.04, 0.10, True)
        manager._queue.join()
        self.assertEqual(manager.current_screen, "quality")

        manager.show_rejected("Blurry", "Focus 80.0")
        manager._queue.join()
        self.assertEqual(manager.current_screen, "rejected")

        snap = manager.snapshot()
        self.assertTrue(snap["enabled"])
        self.assertEqual(snap["mode"], "mock")
        self.assertTrue(snap["is_mock"])
        self.assertGreaterEqual(snap["render_count"], 1)

    def test_display_manager_auto_timeout_returns_to_standby(self) -> None:
        settings = Settings(_env_file=None, display_mode="mock", display_hold_s=0.25)
        manager = DisplayManager(settings)
        self.addCleanup(manager.close)

        with patch("edge_node.display.threading.Timer") as timer:
            manager.show_accepted("Alice", "1001", 10.0, 10.0, "100%", 200.0)
            manager._queue.join()
            self.assertEqual(manager.current_screen, "accepted")
            timer.return_value.start.assert_called_once()
            delay, callback = timer.call_args.args
            self.assertEqual(delay, 0.25)
            callback()
            manager._queue.join()
        self.assertEqual(manager.current_screen, "standby")

    def test_busy_display_skips_stale_frames_and_shows_latest_state(self) -> None:
        manager = DisplayManager(Settings(_env_file=None, display_mode="mock"))
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(manager.close)
        self.addCleanup(release.set)
        rendered = []

        def transfer(image):
            rendered.append(image.getpixel((0, 0)))
            if len(rendered) == 1:
                entered.set()
                if not release.wait(2):
                    raise TimeoutError("Test did not release active transfer")

        with patch.object(manager._driver, "display_image", side_effect=transfer):
            manager._submit("first", Image.new("RGB", (240, 240), "red"))
            self.assertTrue(entered.wait(1))
            manager._submit("stale", Image.new("RGB", (240, 240), "green"))
            manager._submit("latest", Image.new("RGB", (240, 240), "blue"))
            self.assertEqual(manager.snapshot()["pending_frames"], 1)
            release.set()
            manager._queue.join()
        self.assertEqual(rendered, [(255, 0, 0), (0, 0, 255)])
        self.assertEqual(manager.snapshot()["dropped_frames"], 1)
        self.assertEqual(manager.current_screen, "latest")

    def test_spatial_patterns_leave_opposite_half_black(self) -> None:
        black_halves = {
            "left": (120, 0, 240, 240),
            "right": (0, 0, 120, 240),
            "top": (0, 120, 240, 240),
            "bottom": (0, 0, 240, 120),
        }
        for region, black_box in black_halves.items():
            with self.subTest(region=region):
                image = display_renderer.render_spatial_pattern(region)
                self.assertIsNone(image.crop(black_box).getbbox())
                self.assertIsNotNone(image.getbbox())
        with self.assertRaises(ValueError):
            display_renderer.render_spatial_pattern("unknown")

    def test_frame_wire_time_explains_diagnostic_clock_delay(self) -> None:
        manager = DisplayManager(
            Settings(
                _env_file=None, display_mode="mock", display_spi_speed_hz=1_000_000
            )
        )
        self.addCleanup(manager.close)
        self.assertEqual(manager.snapshot()["frame_wire_ms"], 921.6)

    def test_display_pin_collision_validation(self) -> None:
        # Putting display DC on same pin as buzzer must raise ValidationError.
        with self.assertRaises(ValidationError):
            Settings(_env_file=None, buzzer_pin=23, display_dc_pin=23)

        with self.assertRaises(ValidationError):
            Settings(_env_file=None, display_rst_pin=17, display_cs_pin=17)
