"""Headless still capture using the Pi's OS-managed rpicam-still command."""

import argparse
import json
import struct
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from loguru import logger
from pydantic import ValidationError

from edge_node.config import Settings

CAPTURE_SIZE = (2592, 1944)
PREVIEW_SIZE = (640, 480)
# OV5647 full 4:3 still mode and full-field binned preview mode, respectively.
CAPTURE_SENSOR_MODE = "2592:1944:10:P"
PREVIEW_SENSOR_MODE = "1296:972:10:P"
SOF_MARKERS = {
    0xC0,
    0xC1,
    0xC2,
    0xC3,
    0xC5,
    0xC6,
    0xC7,
    0xC9,
    0xCA,
    0xCB,
    0xCD,
    0xCE,
    0xCF,
}


class CameraError(RuntimeError):
    """Capture failed or did not produce the required JPEG image."""


@dataclass(frozen=True)
class CapturedImage:
    jpeg: bytes
    width: int
    height: int
    capture_ms: float
    preview: bool


def jpeg_dimensions(data: bytes) -> tuple[int, int]:
    """Read JPEG frame dimensions without allocating a decoded 5MP image.

    This checks the envelope and frame header, not the compressed pixel stream.
    Decode real capture samples on the laptop during hardware acceptance.
    """
    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        raise CameraError("Camera output is not a complete JPEG envelope.")
    offset = 2
    while offset < len(data) - 2:
        if data[offset] != 0xFF:
            break
        while offset < len(data) and data[offset] == 0xFF:
            offset += 1
        if offset >= len(data):
            break
        marker = data[offset]
        offset += 1
        if marker in (0xDA, 0xD9):
            break
        if offset + 2 > len(data):
            break
        length = struct.unpack_from(">H", data, offset)[0]
        if length < 2 or offset + length > len(data) - 2:
            break
        if marker in SOF_MARKERS:
            if length < 8:
                break
            height, width = struct.unpack_from(">HH", data, offset + 3)
            if width and height:
                return width, height
            break
        offset += length
    raise CameraError("Camera output has no valid JPEG frame dimensions.")


class RpicamCamera:
    """One subprocess per image; no persistent stream or inference on the Pi."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def capture(self, *, preview: bool = False) -> CapturedImage:
        """Return a validated JPEG and measured capture time, without saving it."""
        if self.settings.mock_camera:
            raise CameraError(
                "MOCK_CAMERA=true: disk sample loading arrives in Phase 3. "
                "Set MOCK_CAMERA=false to use the physical camera."
            )
        width, height = PREVIEW_SIZE if preview else CAPTURE_SIZE
        command = [
            self.settings.camera_command,
            "--nopreview",
            "--encoding",
            "jpg",
            "--quality",
            str(self.settings.jpeg_quality),
            "--width",
            str(width),
            "--height",
            str(height),
            "--mode",
            PREVIEW_SENSOR_MODE if preview else CAPTURE_SENSOR_MODE,
            "--timeout",
            f"{self.settings.camera_warmup_ms}ms",
            "--output",
            "-",
        ]
        started = perf_counter()
        try:
            result = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=self.settings.camera_timeout_s,
                check=True,
            )
        except FileNotFoundError as exc:
            raise CameraError(
                f"Camera command not found: {self.settings.camera_command}. "
                "Use the Raspberry Pi with rpicam-still installed."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            detail = (exc.stderr or b"").decode("utf-8", errors="replace")[-1500:]
            raise CameraError(
                f"Camera capture timed out after {self.settings.camera_timeout_s}s. "
                f"{detail.strip()}"
            ) from exc
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or b"").decode("utf-8", errors="replace")[-1500:]
            raise CameraError(
                f"Camera command failed (exit {exc.returncode}): {detail.strip()}"
            ) from exc

        actual = jpeg_dimensions(result.stdout)
        if actual != (width, height):
            raise CameraError(
                f"Camera returned {actual[0]}x{actual[1]}; expected {width}x{height}."
            )
        capture_ms = (perf_counter() - started) * 1000
        logger.bind(capture_ms=round(capture_ms, 2), preview=preview).info(
            "Captured {}x{} JPEG in {:.2f} ms", width, height, capture_ms
        )
        return CapturedImage(result.stdout, width, height, capture_ms, preview)


def main() -> int:
    """Save captures to disk and print one JSON record per image."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true", help="Save a 640x480 JPEG.")
    parser.add_argument("--output", type=Path, help="New JPEG path; never overwrites.")
    parser.add_argument("--count", type=int, default=1, help="Capture 1–100 images.")
    args = parser.parse_args()
    if not 1 <= args.count <= 100:
        parser.error("--count must be between 1 and 100")
    if args.output is not None and args.count != 1:
        parser.error("--output requires --count 1; use CAPTURE_DIR for a batch")
    logger.remove()
    logger.add(sys.stderr, format="{level} | {message} | {extra}")
    try:
        settings = Settings()
        camera = RpicamCamera(settings)
        for _ in range(args.count):
            kind = "preview" if args.preview else "capture"
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            output = args.output or (
                settings.capture_dir / f"{kind}_{stamp}_{uuid4().hex[:8]}.jpg"
            )
            output = output.expanduser().absolute()
            if output.exists():
                raise CameraError(f"Output already exists; choose a new path: {output}")
            output.parent.mkdir(parents=True, exist_ok=True)
            image = camera.capture(preview=args.preview)
            with output.open("xb") as stream:
                stream.write(image.jpeg)
            print(
                json.dumps(
                    {
                        "path": str(output),
                        "mode": kind,
                        "width": image.width,
                        "height": image.height,
                        "bytes": len(image.jpeg),
                        "capture_ms": round(image.capture_ms, 2),
                    }
                ),
                flush=True,
            )
    except (CameraError, OSError, ValidationError) as exc:
        logger.error("{}", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
