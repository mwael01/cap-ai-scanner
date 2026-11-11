"""Unit tests for the ST7789 240x240 SPI display subsystem."""

import time
import unittest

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
        # Give worker thread a moment to process queue item
        time.sleep(0.05)
        self.assertEqual(manager.current_screen, "capturing")

        manager.show_quality(145.0, 120.0, 4, 0.04, 0.10, True)
        time.sleep(0.05)
        self.assertEqual(manager.current_screen, "quality")

        manager.show_rejected("Blurry", "Focus 80.0")
        time.sleep(0.05)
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

        manager.show_accepted("Alice", "1001", 10.0, 10.0, "100%", 200.0)
        manager._queue.join()
        self.assertEqual(manager.current_screen, "accepted")

        # After hold_s (0.25s), should return to standby
        time.sleep(0.30)
        self.assertEqual(manager.current_screen, "standby")

    def test_display_pin_collision_validation(self) -> None:
        # Putting display DC on same pin as buzzer must raise ValidationError.
        with self.assertRaises(ValidationError):
            Settings(_env_file=None, buzzer_pin=23, display_dc_pin=23)

        with self.assertRaises(ValidationError):
            Settings(_env_file=None, display_rst_pin=17, display_cs_pin=17)
