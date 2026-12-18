"""Local Wi-Fi camera API with explicit physical or demo-image mode."""

import asyncio
import json
import platform
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from loguru import logger
from pydantic import BaseModel, ValidationError

from edge_node.camera import (
    Camera,
    CameraError,
    CapturedImage,
    MockCamera,
    RpicamCamera,
    SampleSelectionError,
    UnknownSampleError,
    UsbCamera,
    create_camera,
    jpeg_dimensions,
)
from edge_node.cloud_bridge import CloudBridge
from edge_node.config import Settings
from edge_node.dashboard import install_dashboard
from edge_node.display import DisplayManager
from edge_node.grading import AlignmentError, grade_sheet
from edge_node.heavy import WrittenReference, score_written
from edge_node.indicators import Indicators
from edge_node.layout import (
    TEMPLATE_IDS,
    CreateExamRequest,
    GradeRequest,
    LayoutError,
    load_template,
    resolve_key,
)
from edge_node.lighting import LightingController
from edge_node.local_store import LocalStore, StorageError, UnknownExamError
from edge_node.paper_api import paper_router
from edge_node.quality import assess_quality, inspect_quality
from edge_node.runtime import Outcome, RuntimeStats
from edge_node.scanner import install_scanner
from edge_node.student_api import router as student_router
from edge_node.student_models import StudentConflict, StudentError, StudentNotFound
from edge_node.sync_api import sync_router
from edge_node.sync_worker import SyncWorker
from edge_node.written_worker import WrittenWorker


def system_telemetry() -> dict[str, object]:
    """Read optional Linux telemetry; laptop platforms may return null values."""
    values: dict[str, object] = {
        "device": platform.node(),
        "architecture": platform.machine(),
        "ram_used_mb": None,
        "cpu_temp_c": None,
    }
    try:
        values["device"] = Path("/proc/device-tree/model").read_text().rstrip("\x00\n")
    except OSError:
        pass
    try:
        memory = dict(
            line.split(":", 1)
            for line in Path("/proc/meminfo").read_text().splitlines()
        )
        used_kb = int(memory["MemTotal"].split()[0]) - int(
            memory["MemAvailable"].split()[0]
        )
        values["ram_used_mb"] = round(used_kb / 1024, 1)
    except (OSError, KeyError, ValueError):
        pass
    try:
        values["cpu_temp_c"] = round(
            int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1
        )
    except (OSError, ValueError):
        pass
    return values


def create_app(
    settings: Settings | None = None, *, hardware_outputs: bool = True
) -> FastAPI:
    settings = settings if settings is not None else Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.indicators = Indicators(settings, enabled=hardware_outputs)
        app.state.lighting = LightingController(settings, enabled=hardware_outputs)
        app.state.display = DisplayManager(
            settings
            if hardware_outputs
            else settings.model_copy(
                update={"display_mode": "disabled", "display_enabled": False}
            )
        )
        scanner.display = app.state.display
        scanner.lighting = app.state.lighting
        app.state.display.show_standby(
            ip=settings.host if settings.host != "0.0.0.0" else "127.0.0.1",
            port=settings.port,
        )
        scanner.start()
        app.state.sync_worker.start()
        app.state.written.start()
        if scanner.options.enabled and scanner.options.exam_id:
            app.state.written.prepare(scanner.options.exam_id)
        app.state.cloud_bridge.start()
        try:
            yield
        finally:
            app.state.cloud_bridge.close()
            app.state.written.close()
            app.state.sync_worker.close()
            scanner.close()
            if isinstance(camera, UsbCamera):
                camera.close()
            app.state.lighting.close()
            app.state.indicators.close()
            app.state.display.close()

    app = FastAPI(title="Cap AI Scanner Edge", version="0.9.0", lifespan=lifespan)
    # No pin access while constructing the app; outputs open during ASGI startup.
    app.state.indicators = Indicators(settings, enabled=False)
    app.state.lighting = LightingController(settings, enabled=False)
    app.state.display = DisplayManager(
        settings.model_copy(update={"display_mode": "disabled"})
    )
    app.state.capture_lock = Lock()
    app.state.last_capture = None
    app.state.store = LocalStore(settings.local_db_path, settings.local_min_free_mb)
    app.state.sync_worker = SyncWorker(app.state.store, settings)
    app.state.written = WrittenWorker(app.state.store, settings, app.state.sync_worker)
    app.state.written.routes(app)
    app.state.cloud_bridge = CloudBridge(
        app.state.store, settings, app.state.sync_worker
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
        allow_headers=["Content-Type"],
        expose_headers=["X-Storage-Path", "X-Paper-Pages", "Content-Disposition"],
    )
    app.state.runtime = RuntimeStats()
    provider_lock = Lock()

    @app.exception_handler(StudentError)
    @app.exception_handler(StudentNotFound)
    async def student_error_handler(request: Request, exc: Exception) -> JSONResponse:
        status = (
            409
            if isinstance(exc, StudentConflict)
            else 404
            if isinstance(exc, StudentNotFound)
            else 422
        )
        return JSONResponse(
            {"detail": str(exc)},
            status_code=status,
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(StorageError)
    async def storage_error_handler(
        request: Request, exc: StorageError
    ) -> JSONResponse:
        logger.warning("Local storage unavailable: {}", exc)
        return JSONResponse(
            {"detail": str(exc)},
            status_code=503,
            headers={"Cache-Control": "no-store", "Retry-After": "1"},
        )

    try:
        camera = create_camera(settings)
    except CameraError as exc:
        camera = None
        logger.error("{}", exc)

    def get_camera() -> Camera:
        nonlocal camera
        with provider_lock:
            if camera is None:
                camera = create_camera(settings)
                logger.info("Configured camera provider recovered")
            return camera

    calibration_store = install_dashboard(app, settings, get_camera)

    @app.get("/health")
    def health() -> JSONResponse:
        try:
            provider = get_camera()
            error = None
        except CameraError as exc:
            provider = None
            error = str(exc)
        available: bool | None = None
        samples: list[dict[str, str]] = []
        if isinstance(provider, MockCamera):
            samples = [
                {"id": item.id, "label": item.label}
                for item in provider.samples.values()
            ]
            try:
                provider.check_ready()
                available = True
            except CameraError as exc:
                available = False
                error = str(exc)
        elif (
            isinstance(provider, RpicamCamera)
            and shutil.which(settings.camera_command) is None
        ):
            available = False
            error = "Camera command is not installed."
        elif isinstance(provider, UsbCamera):
            stream_status = provider.live.status()
            if stream_status["worker_starts"]:
                available = stream_status["available"]
                error = stream_status["detail"] if not available else None
        elif provider is None:
            available = False
        indicators = app.state.indicators.snapshot()
        lighting = app.state.lighting.snapshot()
        storage = app.state.store.status()
        storage["cloud_sync"] = (
            "enabled"
            if settings.sync_enabled and app.state.sync_worker.is_configured()
            else "disabled"
        )
        storage["mode"] = (
            "offline_first" if storage["cloud_sync"] == "enabled" else "local_only"
        )
        online = (
            error is None
            and storage["available"]
            and (indicators["mode"] != "gpio" or indicators["available"])
            and (lighting["mode"] != "gpio" or lighting["available"])
        )
        return JSONResponse(
            {
                "status": "online" if online else "degraded",
                "camera_mode": "mock"
                if settings.mock_camera
                else settings.camera_backend,
                "camera_available": available,
                "camera_status": (
                    "unavailable" if error else "ready" if available else "not_probed"
                ),
                "default_sample": settings.mock_sample
                if settings.mock_camera
                else None,
                "available_samples": samples,
                "detail": error,
                "last_capture": app.state.last_capture,
                "indicators": indicators,
                "lighting": lighting,
                "display": app.state.display.snapshot(),
                "sync": app.state.sync_worker.status(),
                "runtime": app.state.runtime.snapshot(),
                "storage": storage,
                **system_telemetry(),
            },
            status_code=200 if online else 503,
            headers={"Cache-Control": "no-store"},
        )

    def capture_image(
        *,
        preview: bool,
        sample: str | None,
        report_only: bool = False,
        grading_request: GradeRequest | None = None,
        captured_image: CapturedImage | None = None,
        queued_id: str | None = None,
        captured_at: str | None = None,
        captured_rotation: int | None = None,
    ) -> Response:
        if not app.state.capture_lock.acquire(blocking=False):
            app.state.runtime.busy()
            raise HTTPException(
                status_code=503,
                detail="Camera is busy; retry after the current request.",
                headers={"Retry-After": "1", "Cache-Control": "no-store"},
            )
        outcome: Outcome = "internal_error"
        error_detail: str | None = None
        capture_id = queued_id or uuid4().hex
        operation = (
            "grade"
            if grading_request is not None
            else "preview"
            if preview
            else "quality"
            if report_only
            else "capture"
        )
        app.state.runtime.begin(capture_id, operation)
        try:
            started = perf_counter()
            if grading_request is not None:
                template, answer_key, exam = app.state.store.resolve_exam(
                    grading_request
                )
                if grading_request.student_ref:
                    app.state.store.student(grading_request.student_ref, active=True)
                app.state.store.require_capacity()
                if template.packet and template.crops:
                    app.state.written.prepare(exam["id"])
            if not preview:
                app.state.indicators.show("checking", capture_id)
                app.state.display.show_capturing()
            should_light = captured_image is None and (
                not preview
                or (settings.lighting_on_preview and not settings.mock_camera)
            )
            light_ctx = (
                app.state.lighting.illuminate() if should_light else nullcontext(False)
            )
            with light_ctx:
                image = captured_image or get_camera().capture(
                    preview=preview, sample=sample
                )
            grading_started_at = captured_at or datetime.now(UTC).isoformat()
            rotation = (
                (
                    captured_rotation
                    if captured_rotation is not None
                    else app.state.preview_orientation.rotation
                )
                if image.camera_mode == "usb"
                else 0
            )
            outcome = "preview"
            headers = {
                "Cache-Control": "no-store",
                "X-Capture-Id": capture_id,
                "X-Camera-Mode": image.camera_mode,
                "X-Edge-Capture-Ms": f"{image.capture_ms:.2f}",
                "X-Image-Width": str(image.width),
                "X-Image-Height": str(image.height),
                "X-Preview-Rotation": str(rotation),
            }
            if image.sample_id is not None:
                headers["X-Demo-Sample"] = image.sample_id
            if not preview:
                quality_started = perf_counter()
                inspection = (
                    inspect_quality(image.jpeg, settings)
                    if grading_request is not None
                    else None
                )
                quality = (
                    inspection.report
                    if inspection is not None
                    else assess_quality(image.jpeg, settings)
                )
                outcome = "accepted" if quality.accepted else "rejected"
                quality_ms = (perf_counter() - quality_started) * 1000
                if grading_request is None or not quality.accepted:
                    app.state.indicators.show(
                        "accepted" if quality.accepted else "rejected", capture_id
                    )
                    if not quality.accepted:
                        reasons = []
                        if quality.sharpness < settings.quality_min_sharpness:
                            min_s = settings.quality_min_sharpness
                            reasons.append(
                                f"Blurry ({quality.sharpness:.1f} < {min_s:.0f})"
                            )
                        if len(quality.detected_marker_ids) < 4:
                            reasons.append(
                                f"Missing markers {quality.missing_marker_ids}"
                            )
                        app.state.display.show_rejected(
                            reason=", ".join(reasons) or "Quality check failed",
                            detail=f"Focus: {quality.sharpness:.1f}",
                        )
                    else:
                        app.state.display.show_quality(
                            sharpness=quality.sharpness,
                            min_sharpness=settings.quality_min_sharpness,
                            aruco_count=len(quality.detected_marker_ids),
                            cov=quality.illumination_cv or 0.0,
                            max_cov=settings.quality_max_illumination_cv,
                            passed=True,
                        )
                report = {
                    "capture_id": capture_id,
                    "captured_at": captured_at or datetime.now(UTC).isoformat(),
                    "camera_mode": image.camera_mode,
                    "preview_rotation": rotation,
                    "demo_sample": image.sample_id,
                    "width": image.width,
                    "height": image.height,
                    "capture_ms": round(image.capture_ms, 2),
                    "quality_ms": round(quality_ms, 2),
                    "total_ms": round((perf_counter() - started) * 1000, 2),
                    "quality": quality.model_dump(),
                    "indicators": app.state.indicators.snapshot(),
                }
                if captured_image is not None:
                    report["timing_scope"] = (
                        "uploaded_image"
                        if image.camera_mode == "upload"
                        else "background_processing"
                    )
                app.state.last_capture = report
                logger.bind(**report).info("Image quality pre-check completed")
                headers.update(
                    {
                        "X-Edge-Quality-Ms": str(report["quality_ms"]),
                        "X-Edge-Total-Ms": str(report["total_ms"]),
                        "X-Quality-Accepted": str(quality.accepted).lower(),
                        "X-Sharpness": str(quality.sharpness),
                        "X-Marker-Ids": ",".join(map(str, quality.detected_marker_ids)),
                    }
                )
                if quality.brightness is not None:
                    headers["X-Brightness"] = str(quality.brightness)
                    headers["X-Illumination-Cv"] = str(quality.illumination_cv)
                if report_only:
                    return JSONResponse(report, headers=headers)
                if not quality.accepted:
                    return JSONResponse(
                        {"detail": "Image quality check failed.", **report},
                        status_code=422,
                        headers=headers,
                    )
                if grading_request is not None:
                    calibration = (
                        None
                        if image.camera_mode == "upload"
                        else calibration_store.for_grading()
                    )
                    graded = grade_sheet(
                        image.jpeg,
                        template,
                        answer_key,
                        inspection,
                        calibration,
                        expected_exam_id=exam["id"],
                        on_crops=app.state.written.prefetch
                        if template.packet and not grading_request.student_ref
                        else None,
                    )
                    identity = app.state.store.resolve_identity(
                        graded.identity, grading_request.student_ref
                    )
                    report = {
                        **report,
                        "grading": graded.report,
                        "grading_started_at": grading_started_at,
                        "processing_ms": round((perf_counter() - started) * 1000, 2),
                        "exam_id": exam["id"],
                        "student_id": grading_request.student_id,
                        "student_ref": identity.get("student_ref"),
                        "identity": identity,
                        "storage": {"saved": True, "sync_status": "pending"},
                        "images": {
                            name: f"/grade/{capture_id}/images/{name}"
                            for name in graded.images
                        },
                        "image_rotations": {
                            name: rotation if name == "raw" else 0
                            for name in graded.images
                        },
                    }
                    # Archive durable results, not transient GPIO state or a
                    # fictitious duration measured before the commit completes.
                    report.pop("indicators")
                    report.pop("total_ms")
                    persistence_started = perf_counter()
                    if template.packet:
                        report = app.state.store.save_paper_page(
                            report, graded.images, exam
                        )
                        if template.crops:
                            app.state.written.page_saved(report)
                    else:
                        app.state.store.save(report, graded.images, exam)
                    app.state.sync_worker.request_sync()
                    app.state.written.wake.set()
                    persistence_ms = round(
                        (perf_counter() - persistence_started) * 1000, 2
                    )
                    app.state.indicators.show("accepted", capture_id)
                    student_name = (
                        identity.get("name")
                        or (identity.get("profile") or {}).get("name")
                        or grading_request.student_id
                        or "Unassigned"
                    )
                    if identity.get("student_ref"):
                        student_name = app.state.store.student(identity["student_ref"])[
                            "name"
                        ]
                    score = report["grading"].get("objective_score", 0.0)
                    max_score = report["grading"]["objective_max_score"]
                    breakdown = f"Score: {score:.1f}/{max_score:.1f}"
                    if template.packet and not report["paper_status"]["complete"]:
                        breakdown = (
                            f"Pages {len(report['paper_status']['received_pages'])}"
                            f"/{template.page_count} - pending"
                        )
                    elif any(
                        c["status"] == "pending_heavy_ai"
                        for c in report["grading"]["crops"]
                    ):
                        breakdown = f"Local {score:g}/{max_score:g} - AI pending"
                    st_id = identity.get("school_id") or grading_request.student_id
                    app.state.display.show_accepted(
                        student_name=str(student_name),
                        student_id=st_id,
                        score=float(score),
                        max_score=float(max_score),
                        breakdown=breakdown,
                        timing_ms=round((perf_counter() - started) * 1000, 2),
                    )
                    report = {
                        **report,
                        "page_grading_ms": graded.report["grading_ms"],
                        "total_ms": round((perf_counter() - started) * 1000, 2),
                        "persistence_ms": persistence_ms,
                        "indicators": app.state.indicators.snapshot(),
                    }
                    app.state.last_capture = report
                    headers["X-Edge-Total-Ms"] = str(report["total_ms"])
                    headers["X-Edge-Persistence-Ms"] = str(persistence_ms)
                    logger.bind(
                        capture_id=capture_id,
                        total_ms=report["total_ms"],
                        warp_ms=graded.report["warp_ms"],
                        grading_ms=graded.report["grading_ms"],
                        persistence_ms=persistence_ms,
                        objective_score=graded.report["objective_score"],
                    ).info("Local objective grading completed")
                    return JSONResponse(report, headers=headers)
        except StorageError as exc:
            outcome = "storage_error"
            error_detail = str(exc)
            app.state.indicators.show("error", capture_id)
            app.state.display.show_rejected(
                reason="Storage Error", detail=str(exc)[:30]
            )
            logger.warning("Scan could not be saved: {}", exc)
            raise HTTPException(
                status_code=503,
                detail=str(exc),
                headers={"Cache-Control": "no-store", "Retry-After": "1"},
            ) from exc
        except (StudentError, StudentNotFound) as exc:
            outcome = "client_error"
            error_detail = str(exc)
            app.state.indicators.show("error", capture_id)
            app.state.display.show_rejected(
                reason="Student Error", detail=str(exc)[:30]
            )
            status = (
                409
                if isinstance(exc, StudentConflict)
                else 404
                if isinstance(exc, StudentNotFound)
                else 422
            )
            raise HTTPException(
                status_code=status,
                detail=str(exc),
                headers={"Cache-Control": "no-store"},
            ) from exc
        except UnknownExamError as exc:
            outcome = "client_error"
            error_detail = str(exc)
            app.state.indicators.show("error", capture_id)
            app.state.display.show_rejected(
                reason="Exam Not Found", detail="Exam does not exist"
            )
            raise HTTPException(
                status_code=404, detail="Saved exam does not exist."
            ) from exc
        except (LayoutError, ValidationError) as exc:
            outcome = "client_error"
            error_detail = str(exc)
            if not preview:
                app.state.indicators.show("error", capture_id)
                app.state.display.show_rejected(
                    reason="Layout Error", detail=str(exc)[:30]
                )
            raise HTTPException(
                status_code=422, detail=str(exc), headers={"Cache-Control": "no-store"}
            ) from exc
        except AlignmentError as exc:
            outcome = "rejected"
            error_detail = str(exc)
            app.state.indicators.show("rejected", capture_id)
            app.state.display.show_rejected(
                reason="Alignment Error", detail=str(exc)[:30]
            )
            raise HTTPException(
                status_code=422, detail=str(exc), headers={"Cache-Control": "no-store"}
            ) from exc
        except UnknownSampleError as exc:
            outcome = "client_error"
            error_detail = str(exc)
            if not preview:
                app.state.indicators.show("error", capture_id)
            raise HTTPException(
                status_code=404, detail=str(exc), headers={"Cache-Control": "no-store"}
            ) from exc
        except SampleSelectionError as exc:
            outcome = "client_error"
            error_detail = str(exc)
            if not preview:
                app.state.indicators.show("error", capture_id)
            raise HTTPException(
                status_code=400, detail=str(exc), headers={"Cache-Control": "no-store"}
            ) from exc
        except (CameraError, OSError) as exc:
            outcome = "capture_error"
            error_detail = str(exc)
            if not preview:
                app.state.indicators.show("error", capture_id)
                app.state.display.show_rejected(
                    reason="Camera Error", detail=str(exc)[:30]
                )
            logger.warning("Capture failed: {}", exc)
            raise HTTPException(
                status_code=503, detail=str(exc), headers={"Cache-Control": "no-store"}
            ) from exc
        except Exception as exc:
            outcome = "internal_error"
            error_detail = str(exc)
            if not preview:
                app.state.indicators.show("error", capture_id)
                app.state.display.show_rejected(
                    reason="Internal Error", detail="Unexpected failure"
                )
            logger.exception("Unexpected image processing failure")
            raise HTTPException(
                status_code=500,
                detail="Image processing failed; see the edge service logs.",
                headers={"Cache-Control": "no-store"},
            ) from exc
        finally:
            app.state.runtime.finish(outcome, error_detail)
            app.state.capture_lock.release()
        return Response(image.jpeg, media_type="image/jpeg", headers=headers)

    @app.get("/preview", response_class=Response)
    def preview(sample: str | None = Query(default=None, max_length=64)) -> Response:
        return capture_image(preview=True, sample=sample)

    @app.get("/preview/stream")
    async def preview_stream() -> StreamingResponse:
        provider = get_camera()
        if not isinstance(provider, UsbCamera):
            raise HTTPException(
                409,
                "Live streaming requires the USB camera. Mock preview uses snapshots.",
            )
        if provider.live.status()["viewers"] >= 4:
            raise HTTPException(503, "Four preview viewers are already connected.")
        provider.live.start()

        async def frames():
            # An async generator closes its subscription immediately on HTTP
            # disconnect. No blocked thread or abandoned sync generator stays alive.
            light_ctx = (
                app.state.lighting.hold_context(f"preview:{uuid4().hex[:8]}")
                if settings.lighting_on_preview
                else nullcontext(False)
            )
            with provider.live.subscription(), light_ctx:
                sequence = -1
                while True:
                    current = provider.live.preview_after(sequence)
                    if current is not None:
                        sequence, data = current
                        yield provider.live.multipart(sequence, data)
                    await asyncio.sleep(0.02)

        return StreamingResponse(
            frames(),
            media_type="multipart/x-mixed-replace; boundary=frame",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.post("/capture", response_class=Response)
    def capture(sample: str | None = Query(default=None, max_length=64)) -> Response:
        return capture_image(preview=False, sample=sample)

    @app.post("/quality", response_class=JSONResponse)
    def quality(sample: str | None = Query(default=None, max_length=64)) -> Response:
        return capture_image(preview=False, sample=sample, report_only=True)

    @app.get("/templates")
    def templates() -> JSONResponse:
        try:
            return JSONResponse(
                {
                    "templates": [
                        load_template(item).model_dump() for item in TEMPLATE_IDS
                    ]
                },
                headers={"Cache-Control": "no-store"},
            )
        except CameraError as exc:
            raise HTTPException(
                status_code=503, detail=str(exc), headers={"Cache-Control": "no-store"}
            ) from exc

    @app.post("/grade", response_class=JSONResponse)
    def grade(
        request: GradeRequest,
        sample: str | None = Query(default=None, max_length=64),
    ) -> Response:
        return capture_image(preview=False, sample=sample, grading_request=request)

    @app.post("/api/scan/upload")
    async def upload_scan(
        request: Request,
        exam_id: str = Query(pattern=r"^[0-9a-f]{32}$"),
    ) -> Response:
        # A raw JPEG body avoids a multipart dependency. Bound it while reading.
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > 10 * 1024 * 1024:
                raise HTTPException(413, "Upload a JPEG no larger than 10 MiB")
            data.extend(chunk)
        try:
            width, height = jpeg_dimensions(bytes(data))
        except CameraError as exc:
            raise HTTPException(422, str(exc)) from exc
        if (
            width * height > 12_000_000
            or min(width, height) < 480
            or max(width, height) < 640
        ):
            raise HTTPException(422, "Use a JPEG of at least 640x480 and at most 12 MP")
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(
            capture_image,
            preview=False,
            sample=None,
            grading_request=GradeRequest(exam_id=exam_id),
            captured_image=CapturedImage(
                bytes(data), width, height, 0.0, False, camera_mode="upload"
            ),
        )

    @app.get("/grade/latest")
    def latest_grade() -> JSONResponse:
        latest = app.state.store.get_submission()
        if latest is None:
            raise HTTPException(status_code=404, detail="No locally graded scan yet.")
        return JSONResponse(latest, headers={"Cache-Control": "no-store"})

    @app.get("/grade/{capture_id}/images/{name}")
    def grading_image(capture_id: str, name: str) -> Response:
        data = app.state.store.image(capture_id, name)
        if data is None:
            raise HTTPException(
                status_code=404, detail="Stored grading image does not exist."
            )
        report = app.state.store.get_submission(capture_id) or {}
        rotation = report.get("image_rotations", {}).get(
            name, report.get("preview_rotation", 0) if name == "raw" else 0
        )
        return Response(
            data,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store", "X-Preview-Rotation": str(rotation)},
        )

    @app.get("/submissions/local")
    def submissions(
        limit: int = Query(default=20, ge=1, le=100),
        before: int | None = Query(default=None, gt=0),
        exam_id: str | None = Query(default=None, pattern=r"^[0-9a-f]{32}$"),
        student_ref: str | None = Query(default=None, pattern=r"^[0-9a-f]{32}$"),
        unassigned: bool = False,
    ) -> JSONResponse:
        return JSONResponse(
            app.state.store.list_submissions(
                limit, before, exam_id, student_ref, unassigned
            ),
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/submissions/local/{submission_id}/written/{question_id}")
    def written_draft(
        submission_id: str, question_id: str, reference: WrittenReference
    ) -> JSONResponse:
        draft = score_written(
            app.state.store, settings, submission_id, question_id, reference
        )
        return JSONResponse(draft, headers={"Cache-Control": "no-store"})

    @app.get("/submissions/local/{submission_id}")
    def submission(submission_id: str) -> JSONResponse:
        report = app.state.store.get_submission(submission_id)
        if report is None:
            raise HTTPException(
                status_code=404, detail="Stored submission does not exist."
            )
        return JSONResponse(report, headers={"Cache-Control": "no-store"})

    @app.get("/exams/local")
    def exams(
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100000),
    ) -> JSONResponse:
        return JSONResponse(
            app.state.store.list_exams(limit, offset),
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/exams/local", status_code=201)
    def create_exam(request: CreateExamRequest) -> JSONResponse:
        try:
            template = load_template(request.template_id)
            if not set(request.objective_points) <= {q.id for q in template.questions}:
                raise StudentError(
                    "Objective point overrides must use objective question IDs"
                )
            if any(not 0 < v <= 100 for v in request.objective_points.values()):
                raise StudentError(
                    "Question points must be greater than 0 and at most 100"
                )
            template = template.model_copy(
                update={
                    "questions": [
                        q.model_copy(
                            update={
                                "points": request.objective_points.get(q.id, q.points)
                            }
                        )
                        for q in template.questions
                    ]
                }
            )
            key = resolve_key(template, request.answer_key)
            exam = app.state.store.create_exam(template, key, request.title, request)
        except LayoutError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except CameraError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return JSONResponse(
            exam, status_code=201, headers={"Cache-Control": "no-store"}
        )

    @app.get("/exams/local/{exam_id}")
    def saved_exam(exam_id: str) -> JSONResponse:
        exam = app.state.store.get_exam(exam_id)
        if exam is None:
            raise HTTPException(status_code=404, detail="Saved exam does not exist.")
        return JSONResponse(exam, headers={"Cache-Control": "no-store"})

    def analyze_queued(job: dict, image: CapturedImage) -> dict:
        exam_id = job["metadata"].get("exam_id")
        # Recovery after a commit but before queue acknowledgement must not create
        # another submission or overwrite the original grading evidence.
        if exam_id:
            saved = app.state.store.get_submission(job["id"])
            if saved is not None:
                return saved
        response = capture_image(
            preview=False,
            sample=None,
            report_only=not exam_id,
            grading_request=GradeRequest(exam_id=exam_id) if exam_id else None,
            captured_image=image,
            queued_id=job["id"],
            captured_at=job["created_at"],
            captured_rotation=job["metadata"].get("preview_rotation", 0),
        )
        return json.loads(response.body)

    class PeripheralTestRequest(BaseModel):
        target: Literal["indicators", "display", "lighting", "all"] = "all"
        state: str | None = None

    @app.get("/peripherals/status")
    def peripherals_status() -> JSONResponse:
        return JSONResponse(
            {
                "indicators": app.state.indicators.snapshot(),
                "lighting": app.state.lighting.snapshot(),
                "display": app.state.display.snapshot(),
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/peripherals/test")
    def peripherals_test(request: PeripheralTestRequest) -> JSONResponse:
        target = request.target
        state = (request.state or "").strip().lower()
        test_id = f"peripheral-test-{uuid4().hex[:8]}"

        if target in ("indicators", "all"):
            ind_state = state or "accepted"
            if ind_state not in ("idle", "checking", "accepted", "rejected", "error"):
                raise HTTPException(
                    status_code=422,
                    detail=f"Unsupported indicator state: {ind_state}",
                )
            app.state.indicators.show(ind_state, test_id)

        if target in ("lighting", "all"):
            light_state = state or "pulse"
            if light_state == "on":
                app.state.lighting.turn_on()
            elif light_state == "off":
                app.state.lighting.turn_off(force=True)
            elif light_state == "pulse":
                app.state.lighting.pulse(0.5)
            else:
                raise HTTPException(
                    status_code=422,
                    detail=f"Unsupported lighting state: {light_state}",
                )

        if target in ("display", "all"):
            disp_state = state or ("pattern" if target == "display" else "accepted")
            if disp_state == "standby":
                app.state.display.show_standby(
                    ip=settings.host if settings.host != "0.0.0.0" else "127.0.0.1",
                    port=settings.port,
                )
            elif disp_state == "capturing":
                app.state.display.show_capturing("PERIPHERAL TEST")
            elif disp_state == "quality":
                app.state.display.show_quality(
                    sharpness=245.0,
                    min_sharpness=settings.quality_min_sharpness,
                    aruco_count=4,
                    cov=0.04,
                    max_cov=settings.quality_max_illumination_cv,
                    passed=True,
                )
            elif disp_state == "accepted":
                app.state.display.show_accepted(
                    student_name="PERIPHERAL TEST",
                    student_id="DASHBOARD",
                    score=10.0,
                    max_score=10.0,
                    breakdown="BUZZER + LED + LCD OK",
                )
            elif disp_state == "rejected":
                app.state.display.show_rejected(
                    reason="TEST REJECTED",
                    detail="CHECK AUDIO & RED LED",
                    advice="DASHBOARD TEST",
                )
            elif disp_state == "pattern":
                app.state.display.show_test_pattern()
            elif disp_state in ("left", "right", "top", "bottom", "geometry"):
                app.state.display.show_spatial_test(disp_state)
            else:
                raise HTTPException(
                    status_code=422,
                    detail=f"Unsupported display state: {disp_state}",
                )

        return JSONResponse(
            {
                "ok": True,
                "target": target,
                "state": state or None,
                "indicators": app.state.indicators.snapshot(),
                "lighting": app.state.lighting.snapshot(),
                "display": app.state.display.snapshot(),
            },
            headers={"Cache-Control": "no-store"},
        )

    scanner = install_scanner(app, settings, get_camera, analyze_queued)
    app.state.scanner = scanner
    app.include_router(student_router)
    app.include_router(sync_router)
    app.include_router(paper_router)
    return app
