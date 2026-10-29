"""Local Wi-Fi camera API with explicit physical or demo-image mode."""

import platform
import shutil
from pathlib import Path
from threading import Lock

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from loguru import logger

from edge_node.camera import (
    CameraError,
    MockCamera,
    SampleSelectionError,
    UnknownSampleError,
    create_camera,
)
from edge_node.config import Settings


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
    app = FastAPI(title="Cap AI Scanner Edge", version="0.2.0")
    app.state.capture_lock = Lock()
    camera_error: str | None = None
    try:
        camera = create_camera(settings)
    except CameraError as exc:
        camera = None
        camera_error = str(exc)
        logger.error("{}", exc)

    @app.get("/health")
    def health() -> JSONResponse:
        error = camera_error
        available: bool | None = None
        samples: list[dict[str, str]] = []
        if isinstance(camera, MockCamera):
            samples = [
                {"id": item.id, "label": item.label} for item in camera.samples.values()
            ]
            try:
                camera.check_ready()
                available = True
            except CameraError as exc:
                available = False
                error = str(exc)
        elif camera is not None and shutil.which(settings.camera_command) is None:
            available = False
            error = "Camera command is not installed."
        elif camera is None:
            available = False
        return JSONResponse(
            {
                "status": "online" if error is None else "degraded",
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
                **system_telemetry(),
            },
            status_code=200 if error is None else 503,
            headers={"Cache-Control": "no-store"},
        )

    def capture_image(*, preview: bool, sample: str | None) -> Response:
        if camera is None:
            raise HTTPException(status_code=503, detail=camera_error)
        if not app.state.capture_lock.acquire(blocking=False):
            raise HTTPException(
                status_code=503,
                detail="Camera is busy; retry after the current request.",
                headers={"Retry-After": "1"},
            )
        try:
            image = camera.capture(preview=preview, sample=sample)
        except UnknownSampleError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SampleSelectionError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (CameraError, OSError) as exc:
            logger.warning("Capture failed: {}", exc)
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        finally:
            app.state.capture_lock.release()
        headers = {
            "Cache-Control": "no-store",
            "X-Camera-Mode": image.camera_mode,
            "X-Edge-Capture-Ms": f"{image.capture_ms:.2f}",
            "X-Image-Width": str(image.width),
            "X-Image-Height": str(image.height),
        }
        if image.sample_id is not None:
            headers["X-Demo-Sample"] = image.sample_id
        return Response(image.jpeg, media_type="image/jpeg", headers=headers)

    @app.get("/preview", response_class=Response)
    def preview(sample: str | None = Query(default=None, max_length=64)) -> Response:
        return capture_image(preview=True, sample=sample)

    @app.post("/capture", response_class=Response)
    def capture(sample: str | None = Query(default=None, max_length=64)) -> Response:
        return capture_image(preview=False, sample=sample)

    return app
