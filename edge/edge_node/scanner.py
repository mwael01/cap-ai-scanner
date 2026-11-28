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
from edge_node.layout import GradeRequest, Schema
from edge_node.local_store import StorageError
from edge_node.paper_gate import PaperGate
from edge_node.quality import page_quad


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
    ) -> None:
        self.settings, self.camera, self.process = settings, camera, process
        self.preview_rotation = preview_rotation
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
        self.stop = Event()
        self.wake = Event()
        self.condition = Condition()
        self.version = 0
        self.phase = "paused"
        self.detail: str | None = None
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
            job["score"] = result.get("grading", {}).get("objective_score")
            job["quality_accepted"] = result.get("quality", {}).get("accepted")
            job["report_url"] = f"/scanner/jobs/{job['id']}"
            job.pop("metadata")
            job.pop("result")
        with self.condition:
            self.summary = summary
            self.version += 1
            self.condition.notify_all()

    def status(self) -> dict:
        try:
            provider = self.camera()
            stream = provider.live.status() if isinstance(provider, UsbCamera) else None
        except CameraError as exc:
            stream = {"detail": str(exc), "available": False}
        with self.condition:
            return {
                "version": self.version,
                "options": self.options.model_dump(),
                "preview_rotation": self.preview_rotation(),
                "phase": self.phase,
                "detail": self.detail,
                "stream": stream,
                "outline_checks": self.gate.outline_checks,
                "marker_checks": self.gate.marker_checks,
                "queue": self.summary,
            }

    def configure(self, options: ScannerOptions) -> None:
        if options.enabled and not isinstance(self.camera(), UsbCamera):
            raise CameraError(
                "Automatic paper capture requires the physical USB camera."
            )
        with self.condition:
            self.queue.set_setting("options", options.model_dump())
            self.options = options
            self.version += 1
            self.condition.notify_all()
        self._sync_lighting()
        self.set_phase("waiting_for_paper" if options.enabled else "paused")

    def _detect(self) -> None:
        last_sequence = -1
        while not self.stop.wait(1 / self.settings.paper_detection_hz):
            if not self.options.enabled:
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
                    np.frombuffer(data, np.uint8), cv2.IMREAD_REDUCED_GRAYSCALE_8
                )
                if gray is None:
                    raise CameraError("Could not decode motion thumbnail.")
                previous_latch = self.gate.latched
                decision = self.gate.update(gray, monotonic())
                if previous_latch != self.gate.latched:
                    self.queue.set_setting("paper_latched", self.gate.latched)
                self.set_phase(decision.phase)
                if not decision.confirm_markers:
                    continue
                # Only a stationary, plausible paper candidate reaches ArUco work.
                marker_gray = cv2.imdecode(
                    np.frombuffer(data, np.uint8), cv2.IMREAD_REDUCED_GRAYSCALE_2
                )
                detector = cv2.aruco.ArucoDetector(
                    cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
                )
                corners, marker_ids, _ = detector.detectMarkers(marker_gray)
                ids = [] if marker_ids is None else marker_ids.flatten().tolist()
                if page_quad(corners, ids, marker_gray.shape) is None:
                    self.gate.missing_markers()
                    self.set_phase(
                        "markers_missing",
                        "Keep printed ArUco IDs 0–3 visible. Move the sheet to retry.",
                    )
                    continue
                self.queue.require_capacity()
                width, height = jpeg_dimensions(data)
                image = CapturedImage(data, width, height, 0, False, "usb")
                # Snapshot exactly the full-resolution frame whose corners passed.
                options = self.options
                if not options.enabled:
                    continue
                self.queue.enqueue(
                    image,
                    {
                        "exam_id": options.exam_id,
                        "frame_sequence": sequence,
                        "confirmed_marker_ids": sorted(ids),
                        "capture_method": "confirmed_stream_frame",
                        "preview_rotation": self.preview_rotation(),
                    },
                )
                self.gate.latch()
                self.set_phase(
                    "remove_paper",
                    "Captured once. Remove this sheet before inserting the next one.",
                )
                self.refresh()
                self.wake.set()
            except QueueFull as exc:
                self.set_phase("queue_full", str(exc))
            except (CameraError, StorageError, OSError, cv2.error, ValueError) as exc:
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
    scanner = Scanner(
        settings, camera, processor, lambda: app.state.preview_orientation.rotation
    )

    @app.get("/scanner/status")
    def status() -> JSONResponse:
        return JSONResponse(scanner.status(), headers={"Cache-Control": "no-store"})

    @app.post("/scanner/config")
    def configure(options: ScannerOptions) -> JSONResponse:
        if options.exam_id:
            app.state.store.resolve_exam(GradeRequest(exam_id=options.exam_id))
        try:
            scanner.configure(options)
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
