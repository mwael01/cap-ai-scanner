"""Bounded local CV/OMR. No network, database, OCR, or heavy inference imports."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from time import perf_counter
from typing import Literal

import cv2
import numpy as np
from pydantic import Field, ValidationError, model_validator

from edge_node.camera import CameraError
from edge_node.layout import Schema, Template
from edge_node.quality import QualityInspection, detect_markers, page_quad
from edge_node.student_identity import PACKET_QR_ZONE, read_identity

UNMARKED_MAX = 0.08
MARKED_MIN = 0.30
MAX_ALIGNMENT_ERROR_PX = 6.0


class AlignmentError(CameraError):
    """Markers could not be mapped consistently to the selected layout."""


class Calibration(Schema):
    version: Literal[1]
    image_width: int = Field(ge=640, le=4096)
    image_height: int = Field(ge=480, le=3072)
    camera_matrix: list[list[float]]
    distortion_coefficients: list[float] = Field(min_length=4, max_length=8)

    @model_validator(mode="after")
    def valid_matrix(self) -> "Calibration":
        k = np.asarray(self.camera_matrix)
        if (
            k.shape != (3, 3)
            or not np.isfinite(k).all()
            or k[0, 0] <= 0
            or k[1, 1] <= 0
        ):
            raise ValueError("Calibration requires a 3x3 positive-focal-length matrix")
        if not np.allclose(k[2], [0, 0, 1]):
            raise ValueError("Invalid homogeneous camera matrix")
        if len(self.distortion_coefficients) not in (4, 5, 8):
            raise ValueError("Use 4, 5, or 8 OpenCV distortion coefficients")
        return self


def read_calibration(path: Path | None) -> Calibration | None:
    try:
        return (
            None if path is None else Calibration.model_validate_json(path.read_text())
        )
    except (OSError, ValidationError) as exc:
        raise CameraError(
            "Configured lens calibration is unavailable or invalid"
        ) from exc


def jpeg(pixels: np.ndarray) -> bytes:
    ok, encoded = cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise CameraError("Could not encode grading image")
    return encoded.tobytes()


@dataclass
class GradedSheet:
    report: dict
    images: dict[str, bytes]
    identity: dict


@dataclass
class _Alignment:
    matrix: np.ndarray
    max_error: float
    rms_error: float


def _ordered_corners(
    corners: tuple[np.ndarray, ...],
    ids: list[int],
    shape: tuple[int, ...],
) -> np.ndarray | None:
    if page_quad(corners, ids, shape) is None:
        return None
    by_id = dict(zip(ids, corners, strict=True))
    return np.concatenate([by_id[i].reshape(4, 2) for i in range(4)])


def _fit_sheet(source: np.ndarray | None, target: np.ndarray) -> _Alignment | None:
    if source is None:
        return None
    matrix, _ = cv2.findHomography(source, target, method=0)
    if matrix is None or not np.isfinite(matrix).all():
        return None
    projected = cv2.perspectiveTransform(source.reshape(1, -1, 2), matrix)[0]
    squared_errors = np.square(projected - target).sum(axis=1)
    if not np.isfinite(squared_errors).all():
        return None
    return _Alignment(
        matrix, float(squared_errors.max() ** 0.5), float(squared_errors.mean() ** 0.5)
    )


def _refine_corners(gray: np.ndarray, source: np.ndarray) -> np.ndarray | None:
    """Revisit just the 16 known corners in the original pixels."""
    h, w = gray.shape
    fine = source.copy().reshape(4, 4, 2)
    criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER, 15, 0.01)
    for marker in fine:
        sides = np.linalg.norm(np.roll(marker, -1, axis=0) - marker, axis=1)
        window = max(2, min(5, round(float(sides.min()) / 12)))
        if np.any(marker < window) or np.any(marker >= (w - window, h - window)):
            return None
        cv2.cornerSubPix(
            gray, marker.reshape(-1, 1, 2), (window, window), (-1, -1), criteria
        )
    return fine.reshape(-1, 2)


def _recover_radial_alignment(
    source: np.ndarray, target: np.ndarray, shape: tuple[int, int], baseline: _Alignment
) -> tuple[_Alignment, np.ndarray, np.ndarray] | None:
    """Estimate one bounded radial term while fitting the known planar marker layout."""
    if baseline.rms_error < 0.9:
        return None
    h, w = shape
    focal = max(w, h) / 2
    camera = np.array([[focal, 0, (w - 1) / 2], [0, focal, (h - 1) / 2], [0, 0, 1]])
    distortion = np.zeros(5)
    best_coefficient, best_fit = 0.0, baseline
    points = source.reshape(-1, 1, 2)
    # Coarse and fine search over one parameter, with the optical center fixed
    # to the frame center. A real calibration remains preferable.
    for step, radius in ((0.025, 6), (0.005, 5)):
        base = best_coefficient
        for offset in range(-radius, radius + 1):
            coefficient = round(base + offset * step, 3)
            if coefficient == 0 or abs(coefficient) > 0.15:
                continue
            distortion[0] = coefficient
            corrected = cv2.undistortPoints(points, camera, distortion, P=camera)
            candidate = _fit_sheet(corrected.reshape(-1, 2), target)
            if candidate is not None and candidate.rms_error < best_fit.rms_error:
                best_coefficient, best_fit = coefficient, candidate
    if (
        abs(best_coefficient) < 0.012
        or best_fit.rms_error > 0.55 * baseline.rms_error
        or best_fit.max_error > 3.0
    ):
        return None
    distortion[0] = best_coefficient
    return best_fit, camera, distortion


@lru_cache(maxsize=1)
def _lens_maps(
    size: tuple[int, int], matrix: tuple[float, ...], distortion: tuple[float, ...]
) -> tuple[np.ndarray, np.ndarray]:
    # Fixed-point maps use six bytes/pixel. Keep only the current camera profile.
    camera = np.asarray(matrix, dtype=np.float64).reshape(3, 3)
    return cv2.initUndistortRectifyMap(
        camera, np.asarray(distortion), None, camera, size, cv2.CV_16SC2
    )


def warp_sheet(
    data: bytes,
    template: Template,
    inspection: QualityInspection,
    calibration: Calibration | None,
) -> tuple[np.ndarray, float, float | None]:
    """Decode grayscale once; marker corners map to their exact print coordinates."""
    if not inspection.report.accepted:
        raise AlignmentError("Four consistent corner markers are required to grade")
    gray = cv2.imdecode(
        np.frombuffer(data, np.uint8),
        cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION,
    )
    if gray is None:
        raise CameraError("Could not decode the full-resolution grading image")
    corners, ids = inspection.corners, inspection.ids
    if calibration is not None:
        if gray.shape != (calibration.image_height, calibration.image_width):
            raise CameraError(
                "Lens calibration resolution differs from this capture. "
                "Recalibrate at the active camera resolution."
            )
        camera_matrix = np.asarray(calibration.camera_matrix, dtype=np.float64)
        coefficients = np.asarray(calibration.distortion_coefficients, dtype=np.float64)
        if gray.size <= 1920 * 1080:
            maps = _lens_maps(
                (gray.shape[1], gray.shape[0]),
                tuple(camera_matrix.ravel()),
                tuple(coefficients),
            )
            gray = cv2.remap(gray, *maps, cv2.INTER_LINEAR)
        else:
            gray = cv2.undistort(gray, camera_matrix, coefficients)
        corners = tuple(
            item.reshape(1, 4, 2)
            for item in cv2.undistortPoints(
                np.concatenate(corners).reshape(-1, 1, 2),
                camera_matrix,
                coefficients,
                P=camera_matrix,
            ).reshape(-1, 4, 2)
        )
    target = np.asarray(
        [template.markers[str(i)].corners() for i in range(4)], np.float32
    ).reshape(-1, 2)
    source = _ordered_corners(corners, ids, gray.shape)
    fit = _fit_sheet(source, target)
    radial_coefficient = None
    if template.packet and calibration is None and source is not None:
        refined = _refine_corners(gray, source)
        refined_fit = _fit_sheet(refined, target)
        if refined is not None and refined_fit is not None:
            recovered = _recover_radial_alignment(
                refined, target, gray.shape, refined_fit
            )
            if recovered is not None:
                fit, camera, distortion = recovered
                gray = cv2.undistort(gray, camera, distortion)
                radial_coefficient = float(distortion[0])
            elif fit is None or refined_fit.max_error < fit.max_error:
                fit = refined_fit
    if fit is None or fit.max_error > MAX_ALIGNMENT_ERROR_PX:
        # A small error in reduced coordinates can be amplified when
        # straightening a steeply tilted sheet. Retry with native corners.
        corners, ids = detect_markers(gray)
        fit = _fit_sheet(_ordered_corners(corners, ids, gray.shape), target)
    if fit is None or fit.max_error > MAX_ALIGNMENT_ERROR_PX:
        guidance = (
            "Check the active lens calibration with this camera."
            if calibration is not None
            else "Flatten the sheet and try lens calibration in Diagnostics."
        )
        raise AlignmentError(
            "The four corner markers could not be aligned safely to the selected "
            f"template. {guidance}"
        )
    warped = cv2.warpPerspective(
        gray, fit.matrix, (template.width, template.height), borderValue=255
    )
    return warped, round(fit.max_error, 3), radial_coefficient


def classify_mark(ratio: float) -> str:
    if ratio <= UNMARKED_MAX:
        return "unmarked"
    return "marked" if ratio >= MARKED_MIN else "ambiguous"


@lru_cache(maxsize=8)
def _bubble_kernels(
    radius: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Precompute ring-alignment kernel and circular interior/background masks."""
    half = int(round(radius + 8))
    yy, xx = np.mgrid[-half : half + 1, -half : half + 1]
    dist = np.hypot(xx, yy)
    ring = (dist >= radius - 2.5) & (dist <= radius + 1.5)
    outer = (dist >= radius + 3.5) & (dist <= radius + 7.0)
    kernel = np.zeros_like(dist, dtype=np.float32)
    kernel[ring] = 1.0 / max(int(ring.sum()), 1)
    kernel[outer] = -0.7 / max(int(outer.sum()), 1)
    inner_radius = max(8.0, radius * 0.57)
    inner = dist <= inner_radius
    return kernel, inner, np.asarray([half], dtype=np.int32)


def _measure_packet_bubble(
    warped: np.ndarray, outline_x: int, outline_y: int, outline_w: int, outline_h: int
) -> tuple[float, int, int]:
    """Micro-align a circular packet bubble (+/-10 px) and measure relative fill.

    Comparing interior pixels against the local paper background outside the
    bubble avoids adaptiveThreshold self-cancellation on pencil marks and
    prevents printed-ring bleed when paper curvature shifts bubbles slightly.
    """
    radius = (outline_w + outline_h) / 4.0
    kernel, inner_mask, half_arr = _bubble_kernels(round(radius * 2.0) / 2.0)
    half = int(half_arr[0])
    search = 10
    cx0 = int(round(outline_x + outline_w / 2.0))
    cy0 = int(round(outline_y + outline_h / 2.0))
    pad = half + search + 8
    h_img, w_img = warped.shape[:2]
    x1, y1 = max(0, cx0 - pad), max(0, cy0 - pad)
    x2, y2 = min(w_img, cx0 + pad + 1), min(h_img, cy0 + pad + 1)
    roi = warped[y1:y2, x1:x2].astype(np.float32)
    yy, xx = np.ogrid[y1:y2, x1:x2]
    dist0 = np.hypot(xx - cx0, yy - cy0)
    bg_mask = (dist0 >= radius + 7.0) & (dist0 <= radius + 23.0)
    bg_pixels = roi[bg_mask]
    paper_bg = float(np.percentile(bg_pixels, 80)) if bg_pixels.size else 200.0
    dark = np.clip((paper_bg - roi) / max(paper_bg, 60.0), 0.0, 1.0)

    # Extract search patch for cv2.matchTemplate so peak shift is exact to 1 px.
    sx1 = max(0, (cx0 - x1) - half - search)
    sy1 = max(0, (cy0 - y1) - half - search)
    sx2 = min(dark.shape[1], (cx0 - x1) + half + search + 1)
    sy2 = min(dark.shape[0], (cy0 - y1) + half + search + 1)
    patch = dark[sy1:sy2, sx1:sx2]
    dx = dy = 0
    if patch.shape[0] >= kernel.shape[0] and patch.shape[1] >= kernel.shape[1]:
        response = cv2.matchTemplate(patch, kernel, cv2.TM_CCORR)
        _, _, _, max_loc = cv2.minMaxLoc(response)
        best_cx = x1 + sx1 + max_loc[0] + half
        best_cy = y1 + sy1 + max_loc[1] + half
        dx = max(-search, min(search, best_cx - cx0))
        dy = max(-search, min(search, best_cy - cy0))

    cx, cy = cx0 + dx, cy0 + dy
    ix1, iy1 = cx - half, cy - half
    ix2, iy2 = cx + half + 1, cy + half + 1
    if ix1 < 0 or iy1 < 0 or ix2 > w_img or iy2 > h_img:
        dx = dy = 0
        cx, cy = cx0, cy0
        ix1, iy1 = max(0, cx - half), max(0, cy - half)
        ix2, iy2 = min(w_img, cx + half + 1), min(h_img, cy + half + 1)
    sub_roi = warped[iy1:iy2, ix1:ix2].astype(np.float32)
    if sub_roi.shape != inner_mask.shape:
        return 0.0, 0, 0
    inner_vals = sub_roi[inner_mask]
    drop_thresh = max(24.0, 0.13 * paper_bg)
    fill = float(((paper_bg - inner_vals) >= drop_thresh).mean())
    inner_dark = float(
        np.clip((paper_bg - inner_vals) / max(paper_bg, 60.0), 0.0, 1.0).mean()
    )
    ratio = min(1.0, min(fill, inner_dark / 0.16))
    return ratio, dx, dy


def _draw_option_tag(
    overlay: np.ndarray,
    text: str,
    x: int,
    y: int,
    color: tuple[int, int, int],
) -> None:
    """Draw a compact high-contrast pill tag near an option bubble."""
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = 0.42
    (tw, th), _ = cv2.getTextSize(text, font, scale, 1)
    tx = max(4, min(overlay.shape[1] - tw - 10, x))
    ty = max(th + 8, y)
    cv2.rectangle(overlay, (tx - 4, ty - th - 4), (tx + tw + 4, ty + 4), color, -1)
    cv2.putText(overlay, text, (tx, ty), font, scale, (255, 255, 255), 1, cv2.LINE_AA)


def grade_sheet(
    data: bytes,
    template: Template,
    answer_key: dict[str, str],
    inspection: QualityInspection,
    calibration: Calibration | None = None,
    expected_exam_id: str | None = None,
    on_crops: Callable[[dict, list[dict], dict[str, bytes]], None] | None = None,
) -> GradedSheet:
    started = perf_counter()
    warped, alignment_error, radial_coefficient = warp_sheet(
        data, template, inspection, calibration
    )
    warp_ms = (perf_counter() - started) * 1000
    qr_started = perf_counter()
    identity = read_identity(warped, template)
    paper = identity.get("paper")
    if (
        not template.packet
        and not template.synthetic_legacy
        and identity.get("student_ref") is None
    ):
        # A4 packets share their corner markers with the older fixed layouts.
        # Probe the packet QR before allowing grading with a fixed answer key.
        packet_identity = read_identity(
            warped,
            template.model_copy(update={"packet": True, "qr_zone": PACKET_QR_ZONE}),
        )
        if packet_identity.get("paper") is not None:
            raise AlignmentError("Select the saved personalized exam for this paper.")
    if template.packet:
        if paper is not None and paper["exam_id"] != expected_exam_id:
            raise AlignmentError(
                "This copy does not match the selected exam version. "
                "Select the correct exam or download a fresh PDF."
            )
        if (
            paper is None
            or paper["page_count"] != template.page_count
            or not 1 <= paper["page"] <= template.page_count
        ):
            raise AlignmentError(
                "Paper QR is unreadable or does not match the selected exam/version. "
                "Scan the correct printed page with its QR fully visible."
            )
        template = template.model_copy(
            update={
                "questions": [q for q in template.questions if q.page == paper["page"]],
                "crops": [c for c in template.crops if c.page == paper["page"]],
            }
        )
    qr_ms = (perf_counter() - qr_started) * 1000
    grading_started = perf_counter()
    answers = []
    for question in template.questions:
        options = []
        for option in question.options:
            if template.packet:
                ob = option.outline
                ratio, dx, dy = _measure_packet_bubble(
                    warped, ob.x, ob.y, ob.width, ob.height
                )
                draw_bbox = {
                    "x": ob.x + dx,
                    "y": ob.y + dy,
                    "width": ob.width,
                    "height": ob.height,
                }
            else:
                b = option.sample
                # A 25px halo preserves the full 51px Gaussian neighborhood while
                # avoiding a costly threshold of ~3.9 million unused page pixels.
                left, top = max(0, b.x - 25), max(0, b.y - 25)
                context = warped[top : b.y + b.height + 25, left : b.x + b.width + 25]
                binary = cv2.adaptiveThreshold(
                    context,
                    255,
                    cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                    cv2.THRESH_BINARY_INV,
                    51,
                    15,
                )
                patch = binary[
                    b.y - top : b.y - top + b.height,
                    b.x - left : b.x - left + b.width,
                ]
                ratio = cv2.countNonZero(patch) / patch.size
                draw_bbox = option.outline.model_dump()
            options.append(
                {
                    "label": option.label,
                    "fill_ratio": round(ratio, 4),
                    "state": classify_mark(ratio),
                    "bbox": draw_bbox,
                }
            )
        marked = [o["label"] for o in options if o["state"] == "marked"]
        ambiguous = any(o["state"] == "ambiguous" for o in options)
        if len(marked) == 1 and ambiguous:
            # A clear single solid mark with only a faint smudge elsewhere should
            # grade automatically rather than forcing teacher review.
            ranked = sorted(options, key=lambda o: o["fill_ratio"], reverse=True)
            if (
                ranked[0]["fill_ratio"] >= 0.45
                and ranked[1]["fill_ratio"] <= 0.20
                and ranked[0]["fill_ratio"] >= 3.0 * max(ranked[1]["fill_ratio"], 1e-4)
            ):
                for o in options:
                    if o["state"] == "ambiguous":
                        o["state"] = "unmarked"
                ambiguous = False
        selected = marked[0] if len(marked) == 1 and not ambiguous else None
        status = (
            "ambiguous"
            if ambiguous
            else "multiple"
            if len(marked) > 1
            else "blank"
            if not marked
            else "correct"
            if selected == answer_key[question.id]
            else "incorrect"
        )
        feedback = {
            "correct": "Correct answer.",
            "incorrect": f"Review this question. Expected {answer_key[question.id]}.",
            "blank": "No answer detected.",
            "multiple": "More than one answer detected; teacher review required.",
            "ambiguous": "Uncertain mark detected; teacher review required.",
        }[status]
        answers.append(
            {
                "question_id": question.id,
                "kind": question.kind,
                "selected": selected,
                "marked_options": marked,
                "expected": answer_key[question.id],
                "status": status,
                "needs_review": status in ("ambiguous", "multiple"),
                "awarded_points": question.points if status == "correct" else 0,
                "max_points": question.points,
                "bbox": question.bbox.model_dump(),
                "options": options,
                "feedback": feedback,
            }
        )
    total = sum(a["awarded_points"] for a in answers)
    maximum = sum(q.points for q in template.questions)
    grading_ms = (perf_counter() - grading_started) * 1000
    annotation_started = perf_counter()
    images = {"raw": data}
    for crop in template.crops:
        images[crop.id] = jpeg(warped[crop.bbox.slices()])
    if paper and on_crops and template.crops:
        written = [
            c.model_dump()
            for c in template.crops
            if c.kind in ("essay", "short_answer")
        ]
        if written:
            on_crops(paper, written, {c["id"]: images[c["id"]] for c in written})
    overlay = cv2.cvtColor(warped, cv2.COLOR_GRAY2BGR)
    for question, answer in zip(template.questions, answers, strict=True):
        color = (
            (50, 145, 25)
            if answer["status"] == "correct"
            else (0, 150, 220)
            if answer["needs_review"]
            else (45, 45, 210)
        )
        box = question.bbox
        cv2.rectangle(
            overlay, (box.x, box.y), (box.x + box.width, box.y + box.height), color, 2
        )
        label = (
            f"{question.id}: {answer['status']} "
            f"{answer['awarded_points']:g}/{question.points:g}"
        )
        label_at = (box.x + 5, box.y - 8)
        label_scale = 0.55
        if question.kind == "true_false" and not template.packet:
            # The legacy T/F rows have no room above for a second line of text.
            label = (
                f"{answer['status']} {answer['awarded_points']:g}/{question.points:g}"
            )
            label_at = (box.x + box.width + 8, box.y + box.height // 2 + 5)
            label_scale = 0.45
            text_width = cv2.getTextSize(
                label, cv2.FONT_HERSHEY_SIMPLEX, label_scale, 1
            )[0][0]
            label_scale *= min(1, (template.width - label_at[0] - 8) / text_width)
        cv2.putText(
            overlay,
            label,
            label_at,
            cv2.FONT_HERSHEY_SIMPLEX,
            label_scale,
            color,
            1 if (question.kind == "true_false" and not template.packet) else 2,
            cv2.LINE_AA,
        )
        selected_label = answer["selected"]
        expected_label = answer["expected"]
        marked_set = set(answer["marked_options"])
        for opt_result in answer["options"]:
            ob = opt_result["bbox"]
            ox, oy, ow, oh = ob["x"], ob["y"], ob["width"], ob["height"]
            opt_label = opt_result["label"]
            if opt_label == selected_label:
                sel_color = (
                    (35, 165, 35) if answer["status"] == "correct" else (35, 35, 225)
                )
                cv2.rectangle(
                    overlay,
                    (ox - 7, oy - 7),
                    (ox + ow + 7, oy + oh + 7),
                    sel_color,
                    4,
                )
                cv2.rectangle(
                    overlay,
                    (ox - 10, oy - 10),
                    (ox + ow + 10, oy + oh + 10),
                    (255, 255, 255),
                    1,
                )
                _draw_option_tag(
                    overlay,
                    "OK" if answer["status"] == "correct" else "SEL",
                    ox - 4,
                    oy - 12,
                    sel_color,
                )
            elif opt_label in marked_set or opt_result["state"] == "ambiguous":
                warn_color = (0, 150, 235)
                cv2.rectangle(
                    overlay,
                    (ox - 6, oy - 6),
                    (ox + ow + 6, oy + oh + 6),
                    warn_color,
                    3,
                )
                _draw_option_tag(overlay, "CHK", ox - 4, oy - 11, warn_color)
            elif opt_label == expected_label and answer["status"] != "correct":
                key_color = (215, 115, 20)
                cv2.rectangle(
                    overlay,
                    (ox - 5, oy - 5),
                    (ox + ow + 5, oy + oh + 5),
                    key_color,
                    3,
                )
                _draw_option_tag(overlay, "KEY", ox - 4, oy - 11, key_color)
            else:
                cv2.rectangle(
                    overlay,
                    (ox - 2, oy - 2),
                    (ox + ow + 2, oy + oh + 2),
                    (185, 185, 185),
                    1,
                )
    images["warped"] = jpeg(warped)
    crops = []
    for crop in template.crops:
        cv2.rectangle(
            overlay,
            (crop.bbox.x, crop.bbox.y),
            (crop.bbox.x + crop.bbox.width, crop.bbox.y + crop.bbox.height),
            (180, 110, 20),
            2,
        )
        crops.append(
            {
                "id": crop.id,
                "kind": crop.kind,
                "page": crop.page,
                "points": crop.points,
                "bbox": crop.bbox.model_dump(),
                "status": "not_read"
                if crop.kind == "student_id"
                else "pending_heavy_ai",
            }
        )
    images["annotated"] = jpeg(overlay)
    return GradedSheet(
        report={
            **({"paper": paper} if paper else {}),
            "template_id": template.id,
            "template_version": template.version,
            "grading_scope": "objective_only",
            "objective_score": total,
            "objective_max_score": maximum,
            "objective_percentage": round(100 * total / maximum, 2)
            if maximum > 0
            else 0.0,
            "needs_review": any(a["needs_review"] for a in answers),
            "answers": answers,
            "crops": crops,
            "width": template.width,
            "height": template.height,
            "undistortion_applied": calibration is not None
            or radial_coefficient is not None,
            "estimated_radial_coefficient": radial_coefficient,
            "max_alignment_error_px": alignment_error,
            "mark_thresholds": {"unmarked_max": UNMARKED_MAX, "marked_min": MARKED_MIN},
            "warp_ms": round(warp_ms, 2),
            "qr_ms": round(qr_ms, 2),
            "grading_ms": round(grading_ms, 2),
            "ocr_ms": 0.0,
            "annotation_ms": round((perf_counter() - annotation_started) * 1000, 2),
        },
        images=images,
        identity=identity,
    )
