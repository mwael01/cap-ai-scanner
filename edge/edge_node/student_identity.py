"""Student QR generation and region-limited decoding; never infer identity from text."""

import re

import cv2
import numpy as np

from edge_node.layout import Box, Template

PREFIX = "cap-ai-scanner:student:v1:"
PAPER_PREFIX = "CAP:PAPER:1:"
PACKET_QR_ZONE = Box(x=1170, y=230, width=330, height=330)


def qr_image(student_ref: str, size: int = 204) -> np.ndarray:
    if not re.fullmatch(r"[0-9a-f]{32}", student_ref):
        raise ValueError(
            "Student reference must be 32 lowercase hexadecimal characters"
        )
    return encode_qr(PREFIX + student_ref, size)


def encode_qr(payload: str, size: int, *, integer_modules: bool = False) -> np.ndarray:
    params = cv2.QRCodeEncoder_Params()
    params.correction_level = cv2.QRCodeEncoder_CORRECT_LEVEL_L
    encoded = cv2.QRCodeEncoder_create(params).encode(payload)
    # OpenCV already includes a small quiet zone; add enough white margin to
    # retain at least four modules at the edge after nearest-neighbor scaling.
    encoded = cv2.copyMakeBorder(encoded, 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=255)
    if integer_modules:
        # Equal-sized modules and a centered quiet zone survive camera sampling
        # more consistently than stretching each module to fractional pixels.
        scale = size // encoded.shape[0]
        if scale < 1:
            raise ValueError("QR field is too small")
        encoded = np.repeat(np.repeat(encoded, scale, axis=0), scale, axis=1)
        result = np.full((size, size), 255, np.uint8)
        offset = (size - encoded.shape[0]) // 2
        result[
            offset : offset + encoded.shape[0], offset : offset + encoded.shape[1]
        ] = encoded
        return result
    return cv2.resize(encoded, (size, size), interpolation=cv2.INTER_NEAREST)


def read_identity(warped: np.ndarray, template: Template) -> dict:
    if template.qr_zone is None:
        return {"status": "missing", "student_ref": None}
    return read_identity_region(
        warped[template.qr_zone.slices()], packet=template.packet
    )


def read_identity_region(gray: np.ndarray, *, packet: bool) -> dict:
    detector = cv2.QRCodeDetector()
    found, values, points, _ = detector.detectAndDecodeMulti(gray)
    if points is not None and len(points) > 1:
        return {"status": "multiple", "student_ref": None}
    value = values[0] if found and values else ""
    if not value:
        value, one_points, _ = detector.detectAndDecode(gray)
        if one_points is not None:
            points = one_points
    if not value and hasattr(cv2, "QRCodeDetectorAruco"):
        # Some valid QR masks defeat the standard finder even in a lossless PDF.
        # OpenCV's alternative ArUco-based finder handles those patterns without
        # another package, a network service, or changing the printed identity.
        value, alternative_points, _ = cv2.QRCodeDetectorAruco().detectAndDecode(gray)
        if alternative_points is not None:
            points = alternative_points
    if not value:
        # A stricter finder-pattern tolerance avoids false horizontal runs
        # for some valid payload masks after projective resampling.
        detector.setEpsX(0.1)
        detector.setEpsY(0.1)
        value, stricter_points, _ = detector.detectAndDecode(gray)
        if stricter_points is not None:
            points = stricter_points
    if not value:
        # JPEG/projective resampling can blur one-module transitions. Retry
        # only the tiny identity region, leaving OMR pixels untouched.
        enlarged = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        value, _, _ = detector.detectAndDecode(enlarged)
        if not value:
            binary = cv2.adaptiveThreshold(
                enlarged,
                255,
                cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                cv2.THRESH_BINARY,
                31,
                5,
            )
            value, _, _ = detector.detectAndDecode(binary)
    if not value:
        return {
            "status": "unreadable" if points is not None else "missing",
            "student_ref": None,
        }
    if packet:
        match = re.fullmatch(
            re.escape(PAPER_PREFIX)
            + r"([0-9A-F]{32}):([0-9A-F]{32}):([0-9A-F]{32}):(\d{1,2}):(\d{1,2})",
            value,
        )
        if not match:
            return {"status": "malformed", "student_ref": None}
        exam, student, attempt, page, count = match.groups()
        exam, student, attempt = exam.lower(), student.lower(), attempt.lower()
        return {
            "status": "candidate",
            "student_ref": student,
            "paper": {
                "exam_id": exam,
                "attempt_id": attempt,
                "page": int(page),
                "page_count": int(count),
            },
        }
    match = re.fullmatch(re.escape(PREFIX) + r"([0-9a-f]{32})", value)
    return {
        "status": "candidate" if match else "malformed",
        "student_ref": match.group(1) if match else None,
    }
