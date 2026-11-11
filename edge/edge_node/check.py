"""Read-only environment smoke check; does not open the camera or start a server."""

import argparse
import json
import platform
import shutil
import sys
from importlib.metadata import distributions, version
from pathlib import Path

import cv2
import fastapi
import gpiozero
import numpy as np
import uvicorn
from loguru import logger
from pydantic import ValidationError

from edge_node.camera import CameraError, MockCamera, create_camera
from edge_node.config import Settings

REQUIRED_PACKAGES = (
    "fastapi",
    "gpiozero",
    "loguru",
    "numpy",
    "opencv-python-headless",
    "pydantic-settings",
    "uvicorn",
)
FORBIDDEN_PACKAGES = {
    "torch",
    "torchvision",
    "torchaudio",
    "transformers",
    "ultralytics",
    "onnxruntime",
    "onnxruntime-gpu",
    "optimum",
    "sentence-transformers",
    "tensorflow",
    "keras",
    "jax",
}


def main() -> int:
    """Report dependencies and configuration; optionally require Pi hardware tools."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--require-camera-tools",
        action="store_true",
        help="For the rpicam backend, also require the configured camera command.",
    )
    args = parser.parse_args()
    logger.remove()
    logger.add(sys.stderr, format="{level} | {message}")

    try:
        settings = Settings()
    except ValidationError as exc:
        logger.error("Invalid edge configuration: {}", exc)
        return 1

    installed = {
        (dist.metadata.get("Name") or "").lower().replace("_", "-")
        for dist in distributions()
    }
    forbidden = sorted(installed & FORBIDDEN_PACKAGES)
    aruco_available = hasattr(cv2, "aruco") and hasattr(cv2.aruco, "ArucoDetector")
    # Exercise the compiled OpenCV/NumPy interface, not just package metadata.
    gray = cv2.cvtColor(np.zeros((8, 8, 3), dtype=np.uint8), cv2.COLOR_BGR2GRAY)
    imports_ok = bool(
        fastapi.FastAPI and uvicorn.Config and gpiozero.LED and gray.shape == (8, 8)
    )
    camera_command = shutil.which(settings.camera_command)
    demo_ready: bool | None = None
    demo_error: str | None = None
    if settings.mock_camera:
        try:
            camera = create_camera(settings)
            if isinstance(camera, MockCamera):
                camera.check_ready()
                demo_ready = True
        except CameraError as exc:
            demo_ready = False
            demo_error = str(exc)
    model_path = Path("/proc/device-tree/model")
    model = model_path.read_text().rstrip("\x00\n") if model_path.exists() else None
    passed = (
        imports_ok
        and aruco_available
        and not forbidden
        and (
            not args.require_camera_tools
            or settings.mock_camera
            or settings.camera_backend == "usb"
            or camera_command is not None
        )
        and demo_ready is not False
    )
    print(
        json.dumps(
            {
                "status": "pass" if passed else "fail",
                "python": platform.python_version(),
                "architecture": platform.machine(),
                "device_model": model,
                "packages": {name: version(name) for name in REQUIRED_PACKAGES},
                "aruco_available": aruco_available,
                "opencv_numpy_ok": imports_ok,
                "forbidden_packages": forbidden,
                "camera_command": camera_command,
                "demo_camera_ready": demo_ready,
                "demo_error": demo_error,
                "settings": settings.model_dump(mode="json"),
            },
            indent=2,
        )
    )
    if passed:
        logger.success(
            "Edge environment check passed; no camera capture was attempted."
        )
    else:
        logger.error("Edge environment check failed; inspect the JSON report.")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
