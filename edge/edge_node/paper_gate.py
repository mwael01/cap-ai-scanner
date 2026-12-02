"""Tiny motion/paper gate. Full quality and grading run only after queueing."""

from dataclasses import dataclass

import cv2
import numpy as np

MARKER_PROBE_INTERVAL = 2.0
REMOVAL_PROBE_INTERVAL = 0.5
REMOVAL_HOLD = 1.0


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
        self.last_probe = float("-inf")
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
            self.last_probe = float("-inf")
            return PaperDecision("moving", motion_fraction=round(motion, 4))
        if self.latched:
            return self._probe(now, REMOVAL_PROBE_INTERVAL, "remove_paper")
        if self.blocked_frame is not None:
            # Uncovering a marker can change far less than the whole-page
            # motion threshold. Compare against the failed frame so slow
            # adjustments accumulate while a static scene stays idle.
            if self.blocked_frame.shape == gray.shape and (
                np.mean(cv2.absdiff(gray, self.blocked_frame) > 18) < 0.001
            ):
                return self._probe(now, MARKER_PROBE_INTERVAL, "markers_missing")
            self.blocked_frame = None
            self.dirty = True
            self.stable_since = None
            self.last_probe = float("-inf")
        # A visible outline gives earlier guidance, but paper on a light backing
        # or against the edge of the frame can still have four usable markers.
        quad = self.quad
        if self.dirty or quad is not None:
            self.outline_checks += 1
            quad = self.outline(gray)
            self.dirty = False
        # Contour tracing can start at a different vertex on successive frames.
        # Match cyclic orders before interpreting that as physical page movement.
        if quad is not None and self.quad is not None:
            quad = min(
                (np.roll(quad, shift, axis=0) for shift in range(4)),
                key=lambda points: float(
                    np.linalg.norm(self.quad - points, axis=1).mean()
                ),
            )
            if float(np.linalg.norm(self.quad - quad, axis=1).mean()) > 3:
                self.stable_since = now
        self.quad = quad
        self.stable_since = now if self.stable_since is None else self.stable_since
        phase = "hold_still" if quad is not None else "waiting_for_paper"
        if now - self.stable_since < self.stable_s:
            return PaperDecision(phase)
        return self._probe(now, MARKER_PROBE_INTERVAL, phase)

    def _probe(self, now: float, interval: float, phase: str) -> PaperDecision:
        if now - self.last_probe < interval:
            return PaperDecision(phase)
        self.last_probe = now
        self.marker_checks += 1
        return PaperDecision(phase, confirm_markers=True)

    def missing_markers(self) -> None:
        self.blocked_frame = self.previous

    def observe_removal(self, has_page_marker: bool, now: float) -> None:
        if has_page_marker:
            self.absent_since = None
            return
        if self.absent_since is None:
            self.absent_since = now
        elif now - self.absent_since >= REMOVAL_HOLD:
            self.latched = False
            self.absent_since = self.stable_since = None
            self.quad = None
            self.dirty = True
            self.last_probe = float("-inf")
