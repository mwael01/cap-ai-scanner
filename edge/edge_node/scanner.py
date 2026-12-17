"""Motion-triggered capture and one durable background analysis worker."""

import asyncio
import json
import sqlite3
from collections.abc import Callable
from threading import Condition, Event, Thread
from time import monotonic
from typing import Any

import cv2
import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from loguru import logger
from pydantic import Field

from edge_node.camera import (
    Camera,
    CameraError,
    CapturedImage,
    UsbCamera,
    jpeg_dimensions,
)
from edge_node.capture_queue import CaptureQueue, QueueFull
from edge_node.config import Settings
from edge_node.grading_timing import measured_grading_ms
from edge_node.layout import GradeRequest, Schema, Template
from edge_node.local_store import LocalStore, StorageError
from edge_node.paper_gate import PaperGate
from edge_node.quality import EXPECTED_IDS, marker_frame, page_quad
from edge_node.student_identity import read_identity_region

PAPER_ID_CHECK_INTERVAL = 1.0
PaperKey = tuple[str, str, int]


def read_page_key(
    data: bytes,
    shape: tuple[int, int],
    quad: np.ndarray,
    template: Template,
    exam_id: str,
) -> PaperKey | None:
    """Warp just the printed QR region from the marker centers."""
    qr = template.qr_zone
    if not template.packet or qr is None:
        return None
    gray = cv2.imdecode(
        np.frombuffer(data, np.uint8),
        cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION,
    )
    if gray is None:
        return None
    scale = np.array([gray.shape[1] / shape[1], gray.shape[0] / shape[0]])
    source = (quad * scale).astype(np.float32)
    target = np.float32(
        [
            np.mean(template.markers[str(marker_id)].corners(), axis=0)
            for marker_id in EXPECTED_IDS
        ]
    ) - np.float32([qr.x, qr.y])
    matrix = cv2.getPerspectiveTransform(source, target)
    region = cv2.warpPerspective(gray, matrix, (qr.width, qr.height), borderValue=255)
    paper = read_identity_region(region, packet=True).get("paper")
    if (
        paper
        and paper["exam_id"] == exam_id
        and paper["page_count"] == template.page_count
        and 1 <= paper["page"] <= template.page_count
    ):
        return paper["exam_id"], paper["attempt_id"], paper["page"]
    return None


class ScannerOptions(Schema):
    enabled: bool
    exam_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class Scanner:
    def __init__(
        self,
        settings: Settings,
        camera: Callable[[], Camera],
        process: Callable[[dict, CapturedImage], dict],
        preview_rotation: Callable[[], int] = lambda: 0,
        paper_template: Callable[[str], Template | None] = lambda _: None,
    ) -> None:
        self.settings, self.camera, self.process = settings, camera, process
        self.store: LocalStore | None = None
        self.preview_rotation = preview_rotation
        self.paper_template = paper_template
        self.queue = CaptureQueue(
            settings.local_db_path.parent / "capture_queue",
            settings.capture_queue_limit,
            settings.local_min_free_mb,
        )
        self.options = ScannerOptions(
            **self.queue.get_setting(
                "options", {"enabled": settings.auto_capture_enabled, "exam_id": None}
            )
        )
        self.gate = PaperGate(
            settings.paper_stable_s,
            latched=self.queue.get_setting("paper_latched", False),
        )
        stored_key = self.queue.get_setting("latched_paper")
        self.latched_paper: PaperKey | None = tuple(stored_key) if stored_key else None
        self.stop = Event()
        self.wake = Event()
        self.condition = Condition()
        self.version = 0
        self.phase = "paused"
        self.detail: str | None = None
        self.markers: list[dict] = []
        self.summary = self.queue.summary()
        self.threads: list[Thread] = []
        self.display: Any = None
        self.lighting: Any = None

    def _sync_lighting(self) -> None:
        if self.lighting is None or not self.settings.lighting_on_auto_capture:
            return
        if self.options.enabled:
            self.lighting.hold("auto_capture")
        else:
            self.lighting.release("auto_capture")

    def start(self) -> None:
        self.queue.recover()
        self.refresh()
        self._sync_lighting()
        self.threads = [
            Thread(target=self._detect, name="paper-gate", daemon=True),
            Thread(target=self._analyze, name="scan-analysis", daemon=True),
        ]
        for thread in self.threads:
            thread.start()

    def close(self) -> None:
        self.stop.set()
        self.wake.set()
        if self.lighting is not None:
            self.lighting.release("auto_capture")
        for thread in self.threads:
            thread.join(timeout=self.settings.camera_timeout_s + 2)

    def set_phase(self, phase: str, detail: str | None = None) -> None:
        with self.condition:
            if (phase, detail) != (self.phase, self.detail):
                self.phase, self.detail = phase, detail
                self.version += 1
                self.condition.notify_all()
                if self.display is not None:
                    nice_name = phase.replace("_", " ").upper()
                    msg = detail if detail else nice_name
                    self.display.show_gate(phase.upper(), msg)

    def refresh(self) -> None:
        summary = self.queue.summary()
        # Push compact rows. Full grading details are fetched only on demand.
        for job in summary["jobs"]:
            result = job.get("result") or {}
            grading = result.get("grading", {})
            job["score"] = grading.get("objective_score")
            job["score_max"] = grading.get("objective_max_score")
            job["exam_id"] = job["metadata"].get("exam_id")
            job["annotated_url"] = result.get("images", {}).get("annotated")
            paper = result.get("paper_status")
            job["grading_ms"] = result.get("page_grading_ms")
            if job["grading_ms"] is None and not (paper and paper.get("duplicate")):
                job["grading_ms"] = measured_grading_ms(
                    result, page=paper["page"] if paper else None
                )
            if paper:
                job["submission_id"] = paper.get("attempt_id")
                job["page"] = paper["page"]
                job["completed_packet"] = paper["complete"]
                job["annotated_url"] = result.get("images", {}).get(
                    f"page{paper['page']}_annotated", job["annotated_url"]
                )
            if result.get("quality", {}).get("guidance"):
                job["detail"] = " ".join(result["quality"]["guidance"])
            if paper and not paper["complete"]:
                missing = ", ".join(map(str, paper["missing_pages"]))
                job["grading_note"] = f"Page {paper['page']} saved. Missing {missing}"
            elif any(
                c["status"] == "pending_heavy_ai" for c in grading.get("crops", [])
            ):
                job["grading_note"] = "Written grading pending"
            elif grading.get("needs_review"):
                job["grading_note"] = "Teacher review required"
            job["quality_accepted"] = result.get("quality", {}).get("accepted")
            job["report_url"] = f"/scanner/jobs/{job['id']}"
            job.pop("metadata")
            job.pop("result")
        with self.condition:
            self.summary = summary
            self.version += 1
            self.condition.notify_all()

    def grade_changed(self) -> None:
        with self.condition:
            self.version += 1
            self.condition.notify_all()

    def set_markers(self, markers: list[dict]) -> None:
        with self.condition:
            if markers != self.markers:
                self.markers = markers
                self.version += 1
                self.condition.notify_all()

    def status(self) -> dict:
        try:
            provider = self.camera()
            stream = provider.live.status() if isinstance(provider, UsbCamera) else None
        except CameraError as exc:
            stream = {"detail": str(exc), "available": False}
        with self.condition:
            snapshot = {
                "version": self.version,
                "options": self.options.model_dump(),
                "preview_rotation": self.preview_rotation(),
                "phase": self.phase,
                "detail": self.detail,
                "markers": self.markers,
                "stream": stream,
                "outline_checks": self.gate.outline_checks,
                "marker_checks": self.gate.marker_checks,
                "queue": self.summary,
            }
        # Capture reports are immutable. Resolve the current grade independently
        # so AI completion, rechecks and corrections can update existing rows.
        if self.store:
            jobs = [dict(job) for job in snapshot["queue"]["jobs"]]
            ids = list({j["submission_id"] for j in jobs if j.get("submission_id")})
            try:
                scores = self.store.active_scores(ids)
            except StorageError:
                return snapshot
            for job in jobs:
                active = scores.get(job.get("submission_id"))
                if not active:
                    continue
                if not job["completed_packet"]:
                    job["grading_note"] = f"Page {job['page']} saved"
                    continue
                job.update(active)
                state = active["grading_status"]
                if state == "pending_heavy_ai":
                    job["grading_note"] = (
                        (
                            "Ready to grade"
                            if active["has_rubric"]
                            else "Set model answers"
                        )
                        if active["ai_attempts"] is None
                        else "Retrying AI grading"
                        if active["ai_attempts"]
                        else "AI grading in progress"
                    )
                    job["score_max"] = None
                else:
                    job["score"] = active["earned_points"]
                    job["score_max"] = active["max_points"]
                    if state == "needs_review":
                        job["grading_note"] = "Check uncertain marks"
                    elif active["grading_note"] == "AI grade · Checking handwriting":
                        job["grading_note"] = "AI graded · Checking handwriting"
                    elif active["grading_note"] == "AI grade":
                        job["grading_note"] = "AI grading complete"
                    else:
                        job["grading_note"] = "Graded"
            snapshot["queue"] = {**snapshot["queue"], "jobs": jobs}
        return snapshot

    def configure(self, options: ScannerOptions) -> None:
        if options.enabled and not isinstance(self.camera(), UsbCamera):
            raise CameraError(
                "Automatic paper capture requires the physical USB camera."
            )
        with self.condition:
            self.queue.set_setting("options", options.model_dump())
            self.options = options
            self.markers = []
            self.version += 1
            self.condition.notify_all()
        self._sync_lighting()
        self.set_phase("waiting_for_paper" if options.enabled else "paused")

    def _detect(self) -> None:
        last_sequence = -1
        last_key_check = float("-inf")
        candidate: PaperKey | None = None
        candidate_since = 0.0
        while not self.stop.wait(1 / self.settings.paper_detection_hz):
            options = self.options
            if not options.enabled:
                continue
            try:
                provider = self.camera()
                if not isinstance(provider, UsbCamera):
                    self.set_phase(
                        "unavailable", "Automatic capture needs a USB camera."
                    )
                    continue
                sequence, data = provider.live.latest(
                    timeout=self.settings.camera_timeout_s
                )
                if sequence == last_sequence:
                    continue
                last_sequence = sequence
                gray = cv2.imdecode(
                    np.frombuffer(data, np.uint8),
                    cv2.IMREAD_REDUCED_GRAYSCALE_8 | cv2.IMREAD_IGNORE_ORIENTATION,
                )
                if gray is None:
                    raise CameraError("Could not decode motion thumbnail.")
                now = monotonic()
                decision = self.gate.update(gray, now)
                if decision.phase == "moving":
                    self.set_markers([])
                    candidate = None
                if not decision.confirm_markers:
                    if decision.phase not in ("markers_missing", "remove_paper"):
                        self.set_phase(decision.phase)
                    continue
                width, height = jpeg_dimensions(data)
                marker_gray, corners, ids = marker_frame(data, width, height)
                if options is not self.options:
                    continue
                height_px, width_px = marker_gray.shape
                scale = np.array([width_px, height_px])
                self.set_markers(
                    [
                        {
                            "id": marker_id,
                            "points": (points.reshape(4, 2) / scale).round(4).tolist(),
                        }
                        for marker_id, points in zip(ids, corners, strict=True)
                        if marker_id in EXPECTED_IDS
                    ]
                )
                page_ids = set(ids).intersection(EXPECTED_IDS)
                quad = page_quad(corners, ids, marker_gray.shape)
                key = None
                checked_key = (
                    options.exam_id is not None
                    and quad is not None
                    and (
                        not self.gate.latched
                        or now - last_key_check >= PAPER_ID_CHECK_INTERVAL
                    )
                )
                if checked_key:
                    last_key_check = now
                    template = self.paper_template(options.exam_id)
                    if template is not None:
                        key = read_page_key(
                            data, marker_gray.shape, quad, template, options.exam_id
                        )
                new_page_ready = False
                if self.gate.latched and (checked_key or quad is None):
                    if key is None or key == self.latched_paper:
                        candidate = None
                    elif key != candidate:
                        candidate, candidate_since = key, now
                    else:
                        new_page_ready = (
                            now - candidate_since >= self.settings.paper_stable_s
                        )
                if self.gate.latched and not new_page_ready:
                    self.gate.observe_removal(bool(page_ids), now)
                    if not self.gate.latched:
                        try:
                            self.queue.set_setting("paper_latched", False)
                        except sqlite3.Error:
                            self.gate.latch()
                            raise
                        self.set_phase("waiting_for_paper")
                        candidate = None
                    else:
                        self.set_phase(
                            "remove_paper",
                            "Replace the captured page, keeping the next QR visible.",
                        )
                    continue
                if quad is None:
                    self.gate.missing_markers()
                    missing = sorted(set(EXPECTED_IDS) - page_ids)
                    if missing and (page_ids or self.gate.quad is not None):
                        self.set_phase(
                            "markers_missing",
                            f"Missing corner markers {', '.join(map(str, missing))}. "
                            "Keep the printed corners visible and hold the page still.",
                        )
                    elif missing:
                        self.set_phase("waiting_for_paper")
                    else:
                        self.set_phase(
                            "invalid_markers",
                            "Center one sheet closer to the camera with all four "
                            "corners visible.",
                        )
                    continue
                image = CapturedImage(data, width, height, 0, False, "usb")
                # Snapshot exactly the full-resolution frame whose corners passed.
                with self.condition:
                    if options is not self.options:
                        continue
                    self.queue.enqueue(
                        image,
                        {
                            "exam_id": options.exam_id,
                            "frame_sequence": sequence,
                            "confirmed_marker_ids": sorted(ids),
                            "capture_method": "confirmed_stream_frame",
                            "preview_rotation": self.preview_rotation(),
                            "paper_key": key,
                        },
                    )
                    self.gate.latch()
                    self.latched_paper = key
                    candidate = None
                self.set_phase(
                    "remove_paper",
                    "Page captured. Replace it with the next page.",
                )
                self.wake.set()
                self.refresh()
            except QueueFull as exc:
                self.set_phase("queue_full", str(exc))
            except (StorageError, sqlite3.Error) as exc:
                self.set_phase("storage_unavailable", str(exc))
            except (CameraError, OSError, cv2.error, ValueError) as exc:
                self.set_markers([])
                self.set_phase("unavailable", str(exc))

    def _analyze(self) -> None:
        while not self.stop.is_set():
            job = None
            try:
                job = self.queue.next()
                if job is None:
                    self.wake.wait(10)
                    self.wake.clear()
                    continue
                self.refresh()
                image = self.queue.image(job)
                result = self.process(job, image)
                quality = result.get("quality", {})
                state = (
                    "review"
                    if not quality.get("accepted", False)
                    else "graded"
                    if "grading" in result
                    else "analyzed"
                )
                self.queue.finish(job["id"], state, result)
                self.refresh()
            except HTTPException as exc:
                retry = exc.status_code == 503
                self.queue.finish(
                    job["id"],
                    "pending"
                    if retry
                    else "review"
                    if exc.status_code == 422
                    else "failed",
                    None,
                    str(exc.detail),
                )
                self.refresh()
                self.stop.wait(1)
            except Exception as exc:
                logger.exception("Background paper analysis failed")
                if job is not None:
                    try:
                        self.queue.finish(job["id"], "failed", None, str(exc))
                        self.refresh()
                    except (OSError, sqlite3.Error):
                        logger.exception(
                            "Queue storage unavailable; retaining job for recovery"
                        )
                self.stop.wait(1)


def install_scanner(
    app: FastAPI,
    settings: Settings,
    camera: Callable[[], Camera],
    processor: Callable[[dict, CapturedImage], dict],
) -> Scanner:
    def selected_paper(exam_id: str) -> Template | None:
        exam = app.state.store.get_exam(exam_id)
        if exam is None or exam["template_id"] != "a4-packet-v1":
            return None
        return Template.model_validate(exam["template"])

    scanner = Scanner(
        settings,
        camera,
        processor,
        lambda: app.state.preview_orientation.rotation,
        selected_paper,
    )
    scanner.store = app.state.store
    app.state.written.grade_changed = scanner.grade_changed

    @app.get("/scanner/status")
    def status() -> JSONResponse:
        return JSONResponse(scanner.status(), headers={"Cache-Control": "no-store"})

    @app.post("/scanner/config")
    def configure(options: ScannerOptions) -> JSONResponse:
        if options.enabled and options.exam_id:
            app.state.store.resolve_exam(GradeRequest(exam_id=options.exam_id))
        try:
            scanner.configure(options)
            if options.enabled and options.exam_id:
                app.state.written.prepare(options.exam_id)
        except CameraError as exc:
            raise HTTPException(422, str(exc)) from exc
        return status()

    @app.get("/scanner/events")
    async def events(request: Request) -> StreamingResponse:
        async def generate():
            version = -1
            heartbeat = monotonic()
            while not await request.is_disconnected():
                if version != scanner.version or monotonic() - heartbeat > 3:
                    value = scanner.status()
                    version = value["version"]
                    heartbeat = monotonic()
                    yield f"data: {json.dumps(value)}\n\n"
                await asyncio.sleep(0.25)

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.get("/scanner/jobs/{job_id}")
    def job(job_id: str) -> JSONResponse:
        value = scanner.queue.get(job_id)
        if value is None:
            raise HTTPException(404, "Queued capture does not exist.")
        return JSONResponse(value, headers={"Cache-Control": "no-store"})

    @app.get("/scanner/jobs/{job_id}/raw.jpg")
    def raw(job_id: str) -> Response:
        # Lookup first; user text never forms a filesystem path.
        value = scanner.queue.get(job_id)
        if value is None:
            raise HTTPException(404, "Queued capture does not exist.")
        return Response(
            scanner.queue.image(value).jpeg,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )

    return scanner
