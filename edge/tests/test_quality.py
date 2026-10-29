"""Exercise image changes against measured quality, without camera hardware."""

import unittest

import cv2
import numpy as np
from pydantic import ValidationError

from edge_node.camera import CameraError
from edge_node.config import EDGE_ROOT, Settings
from edge_node.quality import assess_quality


def encode(pixels: np.ndarray) -> bytes:
    ok, encoded = cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, 95])
    assert ok
    return encoded.tobytes()


class QualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.settings = Settings(_env_file=None)
        cls.fixtures = {
            path.stem: path.read_bytes()
            for path in (EDGE_ROOT / "demo_images").glob("*.jpg")
            if "preview" not in path.stem
        }

    def pixels(self) -> np.ndarray:
        return cv2.imdecode(
            np.frombuffer(self.fixtures["demo-perfect"], np.uint8), cv2.IMREAD_COLOR
        )

    def test_clear_correct_partial_and_rotated_sheets_are_accepted(self) -> None:
        for sample in ("demo-perfect", "demo-partial", "demo-skewed"):
            with self.subTest(sample=sample):
                report = assess_quality(self.fixtures[sample], self.settings)
                self.assertTrue(report.accepted, report.reasons)
                self.assertEqual(report.detected_marker_ids, [0, 1, 2, 3])
                self.assertEqual(report.metric_region, "page")
                self.assertEqual(
                    (report.analysis_width, report.analysis_height), (1296, 972)
                )
        # Page orientation may change without invalidating the marker ordering.
        rotated = encode(cv2.rotate(self.pixels(), cv2.ROTATE_180))
        self.assertTrue(assess_quality(rotated, self.settings).accepted)

    def test_blur_lowers_sharpness_and_rejects(self) -> None:
        baseline = assess_quality(self.fixtures["demo-perfect"], self.settings)
        blurred = assess_quality(self.fixtures["demo-blurry"], self.settings)
        self.assertFalse(blurred.accepted)
        self.assertIn("blurry", blurred.reasons)
        self.assertLess(blurred.sharpness, baseline.sharpness * 0.01)

    def test_covered_corner_identifies_the_missing_id(self) -> None:
        report = assess_quality(self.fixtures["demo-missing-marker"], self.settings)
        self.assertFalse(report.accepted)
        self.assertEqual(report.missing_marker_ids, [1])
        self.assertEqual(report.reasons, ["missing_markers"])
        self.assertEqual(report.metric_region, "frame_fallback")
        self.assertIsNone(report.brightness)
        self.assertIsNone(report.illumination_cv)

    def test_dark_and_uneven_light_produce_distinct_reasons(self) -> None:
        dark = assess_quality(self.fixtures["demo-dark"], self.settings)
        uneven = assess_quality(self.fixtures["demo-uneven-light"], self.settings)
        self.assertEqual(dark.reasons, ["too_dark"])
        self.assertLess(dark.brightness, 100)
        self.assertEqual(uneven.reasons, ["uneven_lighting"])
        self.assertGreater(uneven.illumination_cv, 0.10)
        self.assertTrue(dark.marker_geometry_valid)
        self.assertTrue(uneven.marker_geometry_valid)

    def test_configured_thresholds_control_acceptance_and_are_reported(self) -> None:
        settings = Settings(
            _env_file=None, quality_min_brightness=40, quality_max_illumination_cv=0.20
        )
        for sample in ("demo-dark", "demo-uneven-light"):
            report = assess_quality(self.fixtures[sample], settings)
            self.assertTrue(report.accepted)
            self.assertEqual(report.thresholds["min_brightness"], 40)
        strict = Settings(_env_file=None, quality_min_sharpness=10000)
        self.assertIn(
            "blurry", assess_quality(self.fixtures["demo-perfect"], strict).reasons
        )

    def test_duplicate_id_is_not_counted_as_a_valid_four_corner_page(self) -> None:
        image = self.pixels()
        image[400:490, 800:890] = 255  # Extra marker with a white quiet zone.
        dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        marker = cv2.aruco.generateImageMarker(dictionary, 0, 60)
        image[415:475, 815:875] = marker[:, :, None]
        report = assess_quality(encode(image), self.settings)
        self.assertFalse(report.accepted)
        self.assertIn("duplicate_markers", report.reasons)
        self.assertEqual(report.duplicate_marker_ids, [0])

    def test_four_markers_with_a_wrong_id_do_not_pass(self) -> None:
        image = self.pixels()
        dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        image[102:162, 690:750] = cv2.aruco.generateImageMarker(dictionary, 4, 60)[
            :, :, None
        ]
        report = assess_quality(encode(image), self.settings)
        self.assertEqual(len(report.detected_marker_ids), 4)
        self.assertFalse(report.accepted)
        self.assertEqual(report.missing_marker_ids, [0])

    def test_crossed_marker_order_is_rejected(self) -> None:
        image = self.pixels()
        left, right = image[102:162, 690:750].copy(), image[102:162, 1842:1902].copy()
        image[102:162, 690:750], image[102:162, 1842:1902] = right, left
        report = assess_quality(encode(image), self.settings)
        self.assertEqual(report.detected_marker_ids, [0, 1, 2, 3])
        self.assertFalse(report.accepted)
        self.assertIn("invalid_marker_layout", report.reasons)

    def test_empty_frame_and_invalid_pixels_never_pass(self) -> None:
        report = assess_quality(
            encode(np.full((1944, 2592), 255, np.uint8)), self.settings
        )
        self.assertFalse(report.accepted)
        self.assertIn("missing_markers", report.reasons)
        self.assertIn("blurry", report.reasons)
        with self.assertRaises(CameraError):
            assess_quality(b"not a JPEG", self.settings)
        # Valid 2592x1944 SOF header, but no compressed pixels or tables.
        header_only = bytes.fromhex("ffd8ffc000110807980a2003011100021100031100ffd9")
        with self.assertRaises(CameraError):
            assess_quality(header_only, self.settings)
        with self.assertRaisesRegex(CameraError, "not a preview"):
            assess_quality(encode(np.zeros((480, 640), np.uint8)), self.settings)

    def test_invalid_thresholds_fail_configuration(self) -> None:
        for values in (
            {"quality_min_sharpness": float("nan")},
            {"quality_min_sharpness": -1},
            {"quality_min_brightness": 256},
            {"quality_max_illumination_cv": 0},
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                Settings(_env_file=None, **values)


if __name__ == "__main__":
    unittest.main()
