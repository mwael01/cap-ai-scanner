"""Tiny motion/paper gate. Full quality and grading run only after queueing."""

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class PaperDecision:
    phase: str
    confirm_markers: bool = False
    motion_fraction: float = 0


class PaperGate:
    def __init__(self, stable_s: float = 0.8, *, latched: bool = False) -> None:
        self.stable_s = stable_s
        self.latched = latched
        self.previous: np.ndarray | None = None
        self.dirty = True
        self.quad: np.ndarray | None = None
        self.stable_since: float | None = None
        self.absent_since: float | None = None
        self.blocked_frame: np.ndarray | None = None
        self.outline_checks = 0
        self.marker_checks = 0

    def latch(self) -> None:
        self.latched = True
        self.absent_since = None

    @staticmethod
    def outline(gray: np.ndarray) -> np.ndarray | None:
        # Try a bright-page silhouette first, then its edge on a light backing.
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        threshold = max(90, min(180, float(np.percentile(gray, 90)) * 0.8))
        mask = cv2.threshold(blurred, threshold, 255, cv2.THRESH_BINARY)[1]
        quad = PaperGate._quad_in_mask(mask)
        if quad is not None:
            return quad
        return PaperGate._quad_in_mask(cv2.Canny(blurred, 20, 45))

    @staticmethod
    def _quad_in_mask(mask: np.ndarray) -> np.ndarray | None:
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        h, w = mask.shape
        for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:5]:
            area = cv2.contourArea(contour)
            if not 0.12 * w * h < area < 0.92 * w * h:
                continue
            quad = cv2.approxPolyDP(contour, 0.025 * cv2.arcLength(contour, True), True)
            if len(quad) != 4 or not cv2.isContourConvex(quad):
                continue
            points = quad.reshape(4, 2)
            if (
                np.any(points[:, 0] < 2)
                or np.any(points[:, 0] > w - 3)
                or np.any(points[:, 1] < 2)
                or np.any(points[:, 1] > h - 3)
            ):
                continue
            edges = np.linalg.norm(np.roll(points, -1, axis=0) - points, axis=1)
            if edges.min() < 15 or edges.max() / edges.min() > 2.6:
                continue
            return points.astype(np.float32)
        return None

    def update(self, gray: np.ndarray, now: float) -> PaperDecision:
        if self.previous is None or self.previous.shape != gray.shape:
            motion = 0.0
            self.dirty = True
        else:
            motion = float(np.mean(cv2.absdiff(gray, self.previous) > 18))
        self.previous = gray.copy()
        if motion > 0.025:
            self.dirty = True
            self.blocked_frame = None
            self.stable_since = self.absent_since = None
            return PaperDecision("moving", motion_fraction=round(motion, 4))
        if self.blocked_frame is not None:
            # Uncovering a marker can change far less than the whole-page
            # motion threshold. Compare against the failed frame so slow
            # adjustments accumulate while a static scene stays idle.
            if self.blocked_frame.shape == gray.shape and (
                np.mean(cv2.absdiff(gray, self.blocked_frame) > 18) < 0.001
            ):
                return PaperDecision("markers_missing")
            self.blocked_frame = None
            self.dirty = True
            self.stable_since = None
        if not self.dirty and self.quad is None and not self.latched:
            return PaperDecision("waiting_for_paper")
        if not self.dirty and self.latched and self.absent_since is None:
            return PaperDecision("remove_paper")
        self.outline_checks += 1
        quad = self.outline(gray)
        self.dirty = False
        if quad is None:
            self.quad = None
            self.stable_since = None
            if self.latched:
                self.absent_since = (
                    now if self.absent_since is None else self.absent_since
                )
                if now - self.absent_since < 1:
                    return PaperDecision("remove_paper")
                self.latched = False
                self.absent_since = None
            return PaperDecision("waiting_for_paper")
        self.absent_since = None
        if self.latched:
            self.quad = quad
            return PaperDecision("remove_paper")
        # Contour tracing can start at a different vertex on successive frames.
        # Match cyclic orders before interpreting that as physical page movement.
        if self.quad is not None:
            quad = min(
                (np.roll(quad, shift, axis=0) for shift in range(4)),
                key=lambda points: float(
                    np.linalg.norm(self.quad - points, axis=1).mean()
                ),
            )
        if (
            self.quad is None
            or float(np.linalg.norm(self.quad - quad, axis=1).mean()) > 3
        ):
            self.stable_since = now
        self.quad = quad
        self.stable_since = now if self.stable_since is None else self.stable_since
        if now - self.stable_since < self.stable_s:
            return PaperDecision("hold_still")
        self.marker_checks += 1
        return PaperDecision("confirming_markers", confirm_markers=True)

    def missing_markers(self) -> None:
        # Retry after movement; static scenes do not run full-frame detection loops.
        self.blocked_frame = self.previous
