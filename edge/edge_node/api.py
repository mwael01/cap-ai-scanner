"""Local Wi-Fi camera API with explicit physical or demo-image mode."""

import platform
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from loguru import logger

from edge_node.camera import (
    CameraError,
    MockCamera,
    RpicamCamera,
    SampleSelectionError,
    UnknownSampleError,
    create_camera,
)
from edge_node.config import Settings
from edge_node.indicators import Indicators
from edge_node.quality import assess_quality
from edge_node.runtime import Outcome, RuntimeStats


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


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.indicators = Indicators(settings)
        try:
            yield
        finally:
            app.state.indicators.close()

    app = FastAPI(title="Cap AI Scanner Edge", version="0.6.0", lifespan=lifespan)
    # No pin access while constructing the app; outputs open during ASGI startup.
    app.state.indicators = Indicators(
        settings.model_copy(update={"indicator_mode": "disabled"})
    )
    app.state.capture_lock = Lock()
    app.state.last_capture = None
    app.state.runtime = RuntimeStats()
    provider_lock = Lock()
    try:
        camera = create_camera(settings)
    except CameraError as exc:
        camera = None
        logger.error("{}", exc)

    def get_camera() -> MockCamera | RpicamCamera:
        nonlocal camera
        with provider_lock:
            if camera is None:
                camera = create_camera(settings)
                logger.info("Configured camera provider recovered")
            return camera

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
        elif provider is not None and shutil.which(settings.camera_command) is None:
            available = False
            error = "Camera command is not installed."
        elif provider is None:
            available = False
        indicators = app.state.indicators.snapshot()
        online = error is None and (
            settings.indicator_mode != "gpio" or indicators["available"]
        )
        return JSONResponse(
            {
                "status": "online" if online else "degraded",
                "camera_mode": "mock" if settings.mock_camera else "rpicam",
                "camera_available": available,
                "camera_status": (
                    "unavailable"
                    if error
                    else "ready"
                    if settings.mock_camera
                    else "not_probed"
                ),
                "default_sample": settings.mock_sample
                if settings.mock_camera
                else None,
                "available_samples": samples,
                "detail": error,
                "last_capture": app.state.last_capture,
                "indicators": indicators,
                "runtime": app.state.runtime.snapshot(),
                **system_telemetry(),
            },
            status_code=200 if online else 503,
            headers={"Cache-Control": "no-store"},
        )

    def capture_image(
        *, preview: bool, sample: str | None, report_only: bool = False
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
        capture_id = uuid4().hex
        operation = "preview" if preview else "quality" if report_only else "capture"
        app.state.runtime.begin(capture_id, operation)
        try:
            started = perf_counter()
            if not preview:
                app.state.indicators.show("checking", capture_id)
            image = get_camera().capture(preview=preview, sample=sample)
            outcome = "preview"
            headers = {
                "Cache-Control": "no-store",
                "X-Capture-Id": capture_id,
                "X-Camera-Mode": image.camera_mode,
                "X-Edge-Capture-Ms": f"{image.capture_ms:.2f}",
                "X-Image-Width": str(image.width),
                "X-Image-Height": str(image.height),
            }
            if image.sample_id is not None:
                headers["X-Demo-Sample"] = image.sample_id
            if not preview:
                quality_started = perf_counter()
                quality = assess_quality(image.jpeg, settings)
                outcome = "accepted" if quality.accepted else "rejected"
                quality_ms = (perf_counter() - quality_started) * 1000
                app.state.indicators.show(
                    "accepted" if quality.accepted else "rejected", capture_id
                )
                report = {
                    "capture_id": capture_id,
                    "captured_at": datetime.now(UTC).isoformat(),
                    "camera_mode": image.camera_mode,
                    "demo_sample": image.sample_id,
                    "width": image.width,
                    "height": image.height,
                    "capture_ms": round(image.capture_ms, 2),
                    "quality_ms": round(quality_ms, 2),
                    "total_ms": round((perf_counter() - started) * 1000, 2),
                    "quality": quality.model_dump(),
                    "indicators": app.state.indicators.snapshot(),
                }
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
            logger.warning("Capture failed: {}", exc)
            raise HTTPException(
                status_code=503, detail=str(exc), headers={"Cache-Control": "no-store"}
            ) from exc
        except Exception as exc:
            outcome = "internal_error"
            error_detail = str(exc)
            if not preview:
                app.state.indicators.show("error", capture_id)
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

    @app.post("/capture", response_class=Response)
    def capture(sample: str | None = Query(default=None, max_length=64)) -> Response:
        return capture_image(preview=False, sample=sample)

    @app.post("/quality", response_class=JSONResponse)
    def quality(sample: str | None = Query(default=None, max_length=64)) -> Response:
        return capture_image(preview=False, sample=sample, report_only=True)

    return app
