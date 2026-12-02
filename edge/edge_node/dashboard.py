"""Offline camera workspace and calibration routes on the existing LAN service."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter

import cv2
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from loguru import logger

from edge_node.calibration import (
    Board,
    CalibrationError,
    CalibrationStore,
    TestRequest,
    atomic_json,
)
from edge_node.camera import (
    Camera,
    CameraError,
    SampleSelectionError,
    UnknownSampleError,
)
from edge_node.config import Settings
from edge_node.preview_orientation import OrientationRequest, PreviewOrientation

STATIC = Path(__file__).parent / "static"
NO_CACHE = {"Cache-Control": "no-store"}


def install_dashboard(
    app: FastAPI, settings: Settings, get_camera: Callable[[], Camera]
) -> CalibrationStore:
    orientation = PreviewOrientation(settings)
    store = CalibrationStore(settings, lambda: orientation.rotation)
    app.state.preview_orientation = orientation

    @contextmanager
    def operation(*, uses_camera: bool = True) -> Iterator[None]:
        if uses_camera and not app.state.capture_lock.acquire(blocking=False):
            app.state.runtime.busy()
            raise HTTPException(
                503,
                "Camera is busy; retry after the current request.",
                headers={**NO_CACHE, "Retry-After": "1"},
            )
        try:
            yield
        except (CalibrationError, cv2.error) as exc:
            raise HTTPException(422, str(exc), headers=NO_CACHE) from exc
        except UnknownSampleError as exc:
            raise HTTPException(404, str(exc), headers=NO_CACHE) from exc
        except SampleSelectionError as exc:
            raise HTTPException(400, str(exc), headers=NO_CACHE) from exc
        except (OSError, CameraError, ValueError, KeyError) as exc:
            logger.warning("Camera workspace operation failed: {}", exc)
            raise HTTPException(503, str(exc), headers=NO_CACHE) from exc
        finally:
            if uses_camera:
                app.state.capture_lock.release()

    @app.get("/", response_class=HTMLResponse)
    def scan_workspace() -> FileResponse:
        return FileResponse(STATIC / "scan.html", headers=NO_CACHE)

    @app.get("/local-dashboard", response_class=HTMLResponse)
    @app.get("/calibration", response_class=HTMLResponse)
    @app.get("/diagnostics", response_class=HTMLResponse)
    def dashboard() -> FileResponse:
        return FileResponse(STATIC / "dashboard.html", headers=NO_CACHE)

    @app.get("/assets/scan.js")
    def scanner_script() -> FileResponse:
        return FileResponse(STATIC / "scan.js", headers=NO_CACHE)

    @app.get("/assets/dashboard.css")
    def styles() -> FileResponse:
        return FileResponse(STATIC / "dashboard.css", headers=NO_CACHE)

    @app.get("/assets/dashboard.js")
    def scripts() -> FileResponse:
        return FileResponse(STATIC / "dashboard.js", headers=NO_CACHE)

    @app.get("/assets/camera-view.js")
    def camera_view_script() -> FileResponse:
        return FileResponse(STATIC / "camera-view.js", headers=NO_CACHE)

    @app.get("/assets/roster-workspace.js")
    def roster_workspace_script() -> FileResponse:
        return FileResponse(STATIC / "roster-workspace.js", headers=NO_CACHE)

    @app.get("/camera/info")
    def camera_info() -> JSONResponse:
        devices = []
        for path in sorted(Path("/sys/class/video4linux").glob("video*")):
            try:
                devices.append(
                    {
                        "device": f"/dev/{path.name}",
                        "name": (path / "name").read_text().strip(),
                    }
                )
            except OSError:
                continue
        with operation(uses_camera=False):
            return JSONResponse(
                {
                    "source": store.source(),
                    **orientation.status(),
                    "mode": "mock" if settings.mock_camera else settings.camera_backend,
                    "device": settings.usb_camera_device
                    if settings.camera_backend == "usb"
                    else None,
                    "requested_size": [
                        settings.usb_capture_width,
                        settings.usb_capture_height,
                    ]
                    if settings.camera_backend == "usb"
                    else [2592, 1944],
                    "devices": devices,
                    "active_calibration": store.active(),
                    "calibration_override": str(settings.lens_calibration_path)
                    if settings.lens_calibration_path
                    else None,
                    "thresholds": {
                        "min_sharpness": settings.quality_min_sharpness,
                        "min_brightness": settings.quality_min_brightness,
                        "max_illumination_cv": settings.quality_max_illumination_cv,
                    },
                },
                headers=NO_CACHE,
            )

    @app.post("/camera/orientation")
    def set_orientation(request: OrientationRequest) -> JSONResponse:
        if settings.mock_camera or settings.camera_backend != "usb":
            raise HTTPException(
                409, "Mount orientation controls require the USB camera."
            )
        with operation(uses_camera=False):
            return JSONResponse(orientation.set(request), headers=NO_CACHE)

    @app.post("/camera/test")
    def camera_test(
        request: TestRequest, sample: str | None = Query(default=None, max_length=64)
    ) -> JSONResponse:
        with operation():
            app.state.store.require_capacity()
            started = perf_counter()
            with app.state.lighting.illuminate():
                image = get_camera().capture(sample=sample)
            result = store.test(image, request)
            result["total_ms"] = round((perf_counter() - started) * 1000, 2)
            atomic_json(store.directory(result["id"]) / "test.json", result)
            return JSONResponse(result, headers=NO_CACHE)

    @app.get("/calibration/tests")
    def test_history() -> JSONResponse:
        with operation(uses_camera=False):
            return JSONResponse({"tests": store.tests()}, headers=NO_CACHE)

    @app.post("/calibration/sessions", status_code=201)
    def start_session(board: Board) -> JSONResponse:
        with operation():
            app.state.store.require_capacity()
            return JSONResponse(store.start(board), status_code=201, headers=NO_CACHE)

    @app.get("/calibration/sessions/{session_id}")
    def session(session_id: str) -> JSONResponse:
        with operation(uses_camera=False):
            return JSONResponse(store.session(session_id), headers=NO_CACHE)

    @app.post("/calibration/sessions/{session_id}/samples")
    def collect(session_id: str) -> JSONResponse:
        with operation():
            app.state.store.require_capacity()
            store.session(session_id)
            with app.state.lighting.illuminate():
                image = get_camera().capture()
            return JSONResponse(store.collect(session_id, image), headers=NO_CACHE)

    @app.post("/calibration/sessions/{session_id}/solve")
    def solve(session_id: str) -> JSONResponse:
        with operation():
            app.state.store.require_capacity()
            return JSONResponse(store.solve(session_id), headers=NO_CACHE)

    @app.post("/calibration/sessions/{session_id}/activate")
    def activate(session_id: str) -> JSONResponse:
        with operation():
            return JSONResponse(store.activate(session_id), headers=NO_CACHE)

    @app.get("/calibration/evidence/{record_id}/{name}")
    def evidence(record_id: str, name: str) -> FileResponse:
        import re

        if not re.fullmatch(
            r"(?:raw|annotated|corrected|sample-(?:0[1-9]|1[0-9]|2[0-4])-(?:raw|corners))\.jpg|(?:lens|session|test)\.json",
            name,
        ):
            raise HTTPException(404, "Evidence file does not exist.")
        try:
            path = store.directory(record_id) / name
        except CalibrationError as exc:
            raise HTTPException(404, str(exc)) from exc
        if not path.is_file():
            raise HTTPException(404, "Evidence file does not exist.")
        return FileResponse(path, headers=NO_CACHE)

    @app.get("/calibration/board", response_class=HTMLResponse)
    def printable_board(
        columns: int = Query(9, ge=4, le=12),
        rows: int = Query(6, ge=4, le=10),
        square_mm: float = Query(25, ge=5, le=100),
    ) -> HTMLResponse:
        width, height = (columns + 1) * square_mm, (rows + 1) * square_mm
        if width > 277 or height > 190:
            raise HTTPException(
                422,
                "Board does not fit A4 landscape. Use smaller squares (default 25 mm).",
            )
        squares = "".join(
            f'<rect x="{(297 - width) / 2 + x * square_mm}" '
            f'y="{(210 - height) / 2 + y * square_mm}" '
            f'width="{square_mm}" height="{square_mm}"/>'
            for y in range(rows + 1)
            for x in range(columns + 1)
            if (x + y) % 2 == 0
        )
        return HTMLResponse(
            f"""<!doctype html><html lang="en"><meta charset="utf-8">
        <title>Calibration checkerboard</title>
        <style>@page{{size:A4 landscape;margin:0}}body{{margin:0}}
        svg{{width:297mm;height:210mm}}.note{{font:16px sans-serif;padding:1rem}}
        @media print{{.note{{display:none}}}}</style>
        <p class="note">Print A4 landscape, actual size / 100%, no headers or footers.
        {columns} × {rows} inner corners; {square_mm:g} mm squares.
        Measure one printed square before use.
        <button onclick="print()">Print board</button></p>
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 297 210">
        <rect width="297" height="210" fill="white"/>
        <g fill="black">{squares}</g></svg></html>""",
            headers=NO_CACHE,
        )

    return store
