"""Small, measured capture pre-checks (sharpness, ArUco IDs 0-3, 3x3 lighting).

Warping and local OMR belong in separate edge modules (Milestone 6); heavy model
inference never runs on the Pi.
"""

from collections import Counter
from dataclasses import dataclass

import cv2
import numpy as np
from pydantic import BaseModel

from edge_node.camera import CameraError, jpeg_dimensions
from edge_node.config import Settings

EXPECTED_IDS = (0, 1, 2, 3)  # clockwise from the template's upper-left corner
ANALYSIS_SIZE = (1296, 972)


class QualityReport(BaseModel):
    accepted: bool
    reasons: list[str]
    guidance: list[str]
    analysis_width: int = ANALYSIS_SIZE[0]
    analysis_height: int = ANALYSIS_SIZE[1]
    metric_region: str
    sharpness: float
    brightness: float | None
    illumination_cv: float | None
    detected_marker_ids: list[int]
    missing_marker_ids: list[int]
    duplicate_marker_ids: list[int]
    marker_geometry_valid: bool
    thresholds: dict[str, float]


@dataclass
class QualityInspection:
    report: QualityReport
    # Full-frame coordinates, retained so grading need not detect markers twice.
    corners: tuple[np.ndarray, ...]
    ids: list[int]


def page_quad(
    corners: tuple[np.ndarray, ...], ids: list[int], shape: tuple[int, ...]
) -> np.ndarray | None:
    """Require one of each ID, a convex clockwise template, and useful page area."""
    counts = Counter(ids)
    if any(counts[item] != 1 for item in EXPECTED_IDS) or any(
        count > 1 for count in counts.values()
    ):
        return None
    centers = {
        marker_id: points.reshape(4, 2).mean(axis=0)
        for marker_id, points in zip(ids, corners, strict=True)
    }
    quad = np.array([centers[item] for item in EXPECTED_IDS], dtype=np.float32)
    edges = np.roll(quad, -1, axis=0) - quad
    following = np.roll(edges, -1, axis=0)
    crosses = edges[:, 0] * following[:, 1] - edges[:, 1] * following[:, 0]
    area = (
        float(
            np.sum(quad[:, 0] * np.roll(quad[:, 1], -1))
            - np.sum(quad[:, 1] * np.roll(quad[:, 0], -1))
        )
        / 2
    )
    if not np.all(crosses > 0) or area < shape[0] * shape[1] * 0.10:
        return None
    return quad


def page_sharpness(gray: np.ndarray, quad: np.ndarray | None) -> float:
    """Exclude the table and outer marker borders when the page is located."""
    laplacian = cv2.Laplacian(gray, cv2.CV_32F)
    if quad is None:
        h, w = gray.shape
        return float(laplacian[h // 10 : -h // 10, w // 10 : -w // 10].var())
    center = quad.mean(axis=0)
    inset = center + (quad - center) * 0.90
    y, x = np.ogrid[: gray.shape[0], : gray.shape[1]]
    mask = np.ones(gray.shape, dtype=bool)
    for start, end in zip(inset, np.roll(inset, -1, axis=0), strict=True):
        mask &= (end[0] - start[0]) * (y - start[1]) - (end[1] - start[1]) * (
            x - start[0]
        ) >= 0
    return float(laplacian[mask].var())


def page_lighting(gray: np.ndarray, quad: np.ndarray) -> tuple[float, float]:
    """Nine paper-background patch estimates; avoid treating dark ink as lighting."""
    radius = max(
        2, int(np.linalg.norm(np.roll(quad, -1, axis=0) - quad, axis=1).min() / 24)
    )
    levels = []
    for v in (0.18, 0.50, 0.82):
        left = (1 - v) * quad[0] + v * quad[3]
        right = (1 - v) * quad[1] + v * quad[2]
        for u in (0.18, 0.50, 0.82):
            x, y = np.rint((1 - u) * left + u * right).astype(int)
            patch = gray[
                max(0, y - radius) : min(gray.shape[0], y + radius + 1),
                max(0, x - radius) : min(gray.shape[1], x + radius + 1),
            ]
            levels.append(float(np.percentile(patch, 90)))
    mean = float(np.mean(levels))
    return mean, float(np.std(levels) / max(mean, 1.0))


def detect_markers(gray: np.ndarray) -> tuple[tuple[np.ndarray, ...], list[int]]:
    detector = cv2.aruco.ArucoDetector(
        cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    )
    corners, marker_ids, _ = detector.detectMarkers(gray)
    return tuple(corners), [] if marker_ids is None else marker_ids.flatten().tolist()


def marker_frame(
    jpeg: bytes, width: int, height: int
) -> tuple[np.ndarray, tuple[np.ndarray, ...], list[int]]:
    """Use the same bounded ArUco input for auto-capture and final quality."""
    if (
        min(width, height) < 480
        or max(width, height) < 640
        or width * height > 4096 * 3072
    ):
        raise CameraError("Quality checks require a 640x480 to 12MP capture.")
    try:
        pixels = np.frombuffer(jpeg, dtype=np.uint8)
        limit_w, limit_h = ANALYSIS_SIZE
        reduction = 2 if width > limit_w or height > limit_h else 1
        mode = (
            cv2.IMREAD_REDUCED_GRAYSCALE_2 if reduction == 2 else cv2.IMREAD_GRAYSCALE
        )
        gray = cv2.imdecode(pixels, mode | cv2.IMREAD_IGNORE_ORIENTATION)
        if gray is None:
            raise CameraError("JPEG pixels could not be decoded for quality checks.")
        scale = min(limit_w / gray.shape[1], limit_h / gray.shape[0], 1.0)
        if scale < 1:
            gray = cv2.resize(
                gray, (round(gray.shape[1] * scale), round(gray.shape[0] * scale))
            )
        corners, ids = detect_markers(gray)
        page_ids = set(ids).intersection(EXPECTED_IDS)
        if reduction == 2 and 2 <= len(page_ids) < 4 and len(ids) == len(set(ids)):
            # Perspective can make the far markers disappear at reduced
            # resolution. Use one native pass, keeping quality metrics on
            # their original analysis grid and all IDs from a single pass.
            native = cv2.imdecode(
                pixels, cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION
            )
            if native is None:
                raise CameraError("JPEG pixels could not be decoded at native size.")
            finer, finer_ids = detect_markers(native)
            if page_ids < set(finer_ids).intersection(EXPECTED_IDS):
                ratio = np.array([gray.shape[1] / width, gray.shape[0] / height])
                corners = tuple((item * ratio).astype(np.float32) for item in finer)
                ids = finer_ids
    except cv2.error as exc:
        raise CameraError("OpenCV could not inspect the captured JPEG.") from exc
    return gray, corners, ids


def inspect_quality(jpeg: bytes, settings: Settings) -> QualityInspection:
    """Bound analysis to 1296x972 while keeping native USB frame coordinates."""
    width, height = jpeg_dimensions(jpeg)
    gray, corners, ids = marker_frame(jpeg, width, height)
    try:
        quad = page_quad(corners, ids, gray.shape)
        sharpness = page_sharpness(gray, quad)
        brightness, illumination_cv = (
            (None, None) if quad is None else page_lighting(gray, quad)
        )
    except cv2.error as exc:
        raise CameraError("OpenCV could not inspect the captured JPEG.") from exc
    missing = sorted(set(EXPECTED_IDS) - set(ids))
    duplicates = sorted(item for item, count in Counter(ids).items() if count > 1)
    reasons: list[str] = []
    guidance: list[str] = []

    def reject(reason: str, instruction: str) -> None:
        reasons.append(reason)
        guidance.append(instruction)

    if missing:
        reject("missing_markers", "Keep all four corner markers (IDs 0-3) visible.")
    if duplicates:
        reject("duplicate_markers", "Place only one exam sheet under the camera.")
    if quad is None and not missing and not duplicates:
        reject(
            "invalid_marker_layout",
            "Use the template's corner order and fill the frame.",
        )
    if sharpness < settings.quality_min_sharpness:
        reject("blurry", "Hold the page still and adjust the camera focus or distance.")
    if brightness is not None and brightness < settings.quality_min_brightness:
        reject("too_dark", "Increase the light on the entire page.")
    if (
        illumination_cv is not None
        and illumination_cv >= settings.quality_max_illumination_cv
    ):
        reject("uneven_lighting", "Remove shadows and light the page evenly.")
    report = QualityReport(
        analysis_width=gray.shape[1],
        analysis_height=gray.shape[0],
        accepted=not reasons,
        reasons=reasons,
        guidance=guidance,
        metric_region="page" if quad is not None else "frame_fallback",
        sharpness=round(sharpness, 2),
        brightness=None if brightness is None else round(brightness, 2),
        illumination_cv=None if illumination_cv is None else round(illumination_cv, 4),
        detected_marker_ids=sorted(ids),
        missing_marker_ids=missing,
        duplicate_marker_ids=duplicates,
        marker_geometry_valid=quad is not None,
        thresholds={
            "min_sharpness": settings.quality_min_sharpness,
            "min_brightness": settings.quality_min_brightness,
            "max_illumination_cv": settings.quality_max_illumination_cv,
        },
    )
    coordinate_scale = np.array([width / gray.shape[1], height / gray.shape[0]])
    return QualityInspection(
        report,
        tuple((item * coordinate_scale).astype(np.float32) for item in corners),
        ids,
    )


def assess_quality(jpeg: bytes, settings: Settings) -> QualityReport:
    return inspect_quality(jpeg, settings).report
