"""Horizontal ink-projection line segmenter for multi-line essay crops."""

from __future__ import annotations

import cv2
import numpy as np


def decode_image(image_bytes: bytes) -> np.ndarray:
    """Decode JPEG/PNG bytes into a BGR numpy array."""
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    image = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if image is None or image.size == 0:
        raise ValueError("Unable to decode crop image bytes.")
    return image


def segment_lines(
    image_bytes: bytes,
    *,
    min_line_height: int = 16,
    ink_ratio_threshold: float = 0.015,
    pad_y: int = 6,
    threshold_offset: int = 12,
) -> list[np.ndarray]:
    """Split a handwritten crop into horizontal text lines using ink projection.

    Single-line short-answer crops return a 1-element list containing the crop.
    Blank crops return an empty list.
    """
    bgr = decode_image(image_bytes)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (3, 3), 0)
    binary = cv2.adaptiveThreshold(
        blurred,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV,
        25,
        threshold_offset,
    )
    # Remove isolated speckle noise while keeping horizontal stroke continuity.
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 3))
    closed = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)

    row_ink = (closed > 0).mean(axis=1)
    active = row_ink >= ink_ratio_threshold
    if not np.any(active):
        return []

    height = bgr.shape[0]
    spans: list[tuple[int, int]] = []
    start: int | None = None
    gap_tolerance = 4
    gap = 0
    for y, has_ink in enumerate(active):
        if has_ink:
            if start is None:
                start = y
            gap = 0
        elif start is not None:
            gap += 1
            if gap > gap_tolerance:
                end = y - gap + 1
                if end - start >= min_line_height:
                    spans.append((start, end))
                start = None
                gap = 0
    if start is not None:
        end = height
        if end - start >= min_line_height:
            spans.append((start, end))

    if not spans:
        # A printed box edge alone should never produce invented handwriting.
        return [] if not np.any(active[pad_y:-pad_y]) else [bgr]

    # Descenders sometimes bridge two rows. Split only at a deep valley
    # between two sustained peaks, never on a single thin horizontal stroke.
    ink = np.convolve((binary > 0).mean(axis=1), np.ones(9) / 9, mode="same")
    separated = []
    for top, bottom in spans:
        while bottom - top >= 80:
            row = ink[top:bottom]
            floor = np.minimum(
                np.maximum.accumulate(row), np.maximum.accumulate(row[::-1])[::-1]
            )
            ratios = row / np.maximum(floor, 1e-6)
            ratios[floor < 0.045] = 1
            split = 35 + int(np.argmin(ratios[35:-35]))
            if ratios[split] > 0.24:
                break
            separated.append((top, top + split))
            top += split
        separated.append((top, bottom))
    spans = separated

    lines: list[np.ndarray] = []
    for y0, y1 in spans:
        top = max(0, y0 - pad_y)
        bottom = min(height, y1 + pad_y)
        lines.append(bgr[top:bottom, :])
    return lines
