"""Verify right-half placement, readable landscape geometry and all output paths."""

import sys
import unittest
from unittest.mock import patch

from PIL import Image
from pydantic import ValidationError

from edge_node import display_landscape as renderer
from edge_node.config import Settings
from edge_node.display import DisplayManager
from edge_node.display_test import main as display_test


class RightLandscapeTests(unittest.TestCase):
    def settings(self, **values) -> Settings:
        return Settings(
            _env_file=None,
            display_mode="mock",
            display_layout="right-landscape",
            display_hold_s=30,
            **values,
        )

    def test_pixel_rotation_preserves_every_pixel_in_physical_right_half(self) -> None:
        image = Image.new("RGB", (240, 120), "white")
        # Asymmetric corner markers make mirrored/upside-down placement detectable.
        for xy, color in [
            ((0, 0), "red"),
            ((239, 0), "green"),
            ((0, 119), "blue"),
            ((239, 119), "yellow"),
        ]:
            image.putpixel(xy, Image.new("RGB", (1, 1), color).getpixel((0, 0)))
        panel = renderer.to_panel(image, 90)
        self.assertIsNone(panel.crop((0, 0, 120, 240)).getbbox())
        self.assertEqual(panel.getpixel((239, 0)), (255, 0, 0))
        self.assertEqual(panel.getpixel((120, 0)), (0, 0, 255))
        for rotation, inverse in [
            (90, Image.Transpose.ROTATE_90),
            (270, Image.Transpose.ROTATE_270),
        ]:
            result = renderer.to_panel(image, rotation)
            recovered = result.crop((120, 0, 240, 240)).transpose(inverse)
            self.assertEqual(recovered.tobytes(), image.tobytes())

    def test_all_normal_and_legacy_test_screens_keep_covered_half_black(self) -> None:
        manager = DisplayManager(self.settings())
        self.addCleanup(manager.close)
        actions = [
            lambda: manager.show_standby("192.168.0.144", 8001),
            lambda: manager.show_capturing(),
            lambda: manager.show_quality(150, 120, 4, 0.04),
            lambda: manager.show_accepted(
                "Ahmed Ali", "1042", 9.5, 10, "MCQ: 5/5", 380
            ),
            lambda: manager.show_rejected("Blurry", "Focus too low"),
            lambda: manager.show_gate("REMOVE_SHEET", "Remove the graded sheet"),
            lambda: manager.show_test_pattern(),
            *[
                lambda r=r: manager.show_spatial_test(r)
                for r in ("left", "right", "top", "bottom", "geometry")
            ],
        ]
        for action in actions:
            action()
            manager._queue.join()
            frame = manager._driver.last_image
            self.assertEqual(frame.size, (240, 240))
            self.assertIsNone(frame.crop((0, 0, 120, 240)).getbbox())
            self.assertIsNotNone(frame.crop((120, 0, 240, 240)).getbbox())
        self.assertEqual(manager.snapshot()["render_errors"], 0)
        self.assertEqual(manager.snapshot()["active_region"], [120, 0, 120, 240])
        self.assertEqual(manager.snapshot()["logical_size"], [240, 120])

    def test_long_fields_do_not_fail_or_write_into_covered_half(self) -> None:
        image = renderer.render_accepted(
            "A long student name " * 10,
            "ID-" * 60,
            123456,
            123456,
            "Question breakdown " * 20,
            999,
        )
        panel = renderer.to_panel(image)
        self.assertIsNone(panel.crop((0, 0, 120, 240)).getbbox())
        self.assertEqual(image.size, (240, 120))

    def test_invalid_canvas_or_rotation_cannot_be_stretched_into_working_area(
        self,
    ) -> None:
        with self.assertRaises(ValueError):
            renderer.to_panel(Image.new("RGB", (240, 240)))
        with self.assertRaises(ValueError):
            renderer.to_panel(Image.new("RGB", (240, 120)), 180)

    def test_environment_parses_content_rotation_and_preserves_hardware_orientation(
        self,
    ) -> None:
        with patch.dict("os.environ", {"DISPLAY_CONTENT_ROTATION": "270"}):
            self.assertEqual(self.settings().display_content_rotation, 270)
        with self.assertRaises(ValidationError):
            self.settings(display_rotation=90)

    def test_cli_colors_and_all_screens_respect_covered_half(self) -> None:
        with (
            patch.object(
                sys, "argv", ["display_test", "--mode", "mock", "--screen", "all"]
            ),
            patch("edge_node.display_test.Settings", return_value=self.settings()),
            patch("edge_node.display_test.time.sleep"),
            patch("edge_node.display_test.MockST7789Driver") as driver,
        ):
            self.assertEqual(display_test(), 0)
        frames = driver.return_value.display_image.call_args_list
        self.assertGreater(len(frames), 5)
        for call in frames:
            image = call.args[0]
            self.assertEqual(image.size, (240, 240))
            self.assertIsNone(image.crop((0, 0, 120, 240)).getbbox())


if __name__ == "__main__":
    unittest.main()
