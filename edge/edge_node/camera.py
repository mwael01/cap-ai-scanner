"""Explicit USB, Raspberry Pi CSI, and disk-backed camera providers."""

import argparse
import json
import re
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


class UnknownSampleError(CameraError):
    """The requested demo sample is not in the catalog."""


class SampleSelectionError(CameraError):
    """Demo selection was requested while the physical camera is active."""


@dataclass(frozen=True)
class CapturedImage:
    jpeg: bytes
    width: int
    height: int
    capture_ms: float
    preview: bool
    camera_mode: str = "rpicam"
    sample_id: str | None = None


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

    def capture(
        self, *, preview: bool = False, sample: str | None = None
    ) -> CapturedImage:
        """Return a validated JPEG and measured capture time, without saving it."""
        if self.settings.mock_camera:
            raise CameraError(
                "MOCK_CAMERA=true: use the mock camera provider for demo images."
            )
        if sample is not None:
            raise SampleSelectionError("Sample selection requires MOCK_CAMERA=true.")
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


@dataclass(frozen=True)
class DemoSample:
    id: str
    label: str
    capture_path: Path
    preview_path: Path


class MockCamera:
    """Load paired JPEGs from disk; never start a camera process or resize on Pi."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        root = settings.mock_image_dir.resolve()
        self.samples: dict[str, DemoSample] = {}
        try:
            catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
            for item in catalog["samples"]:
                sample_id = item["id"]
                if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", sample_id):
                    raise ValueError("Invalid demo sample ID")
                if sample_id in self.samples:
                    raise ValueError("Duplicate demo sample ID")
                capture_path = (root / item["capture"]).resolve()
                preview_path = (root / item["preview"]).resolve()
                if capture_path.parent != root or preview_path.parent != root:
                    raise ValueError("Demo image paths must stay in MOCK_IMAGE_DIR")
                label = item["label"]
                if not isinstance(label, str) or not label:
                    raise ValueError("Missing demo label")
                self.samples[sample_id] = DemoSample(
                    sample_id, label, capture_path, preview_path
                )
            if settings.mock_sample not in self.samples:
                raise ValueError("MOCK_SAMPLE is not in the demo catalog")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise CameraError(f"Demo catalog unavailable or invalid: {exc}") from exc

    def _read(self, sample: DemoSample, *, preview: bool) -> bytes:
        path = sample.preview_path if preview else sample.capture_path
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise CameraError(f"Demo image unavailable: {sample.id}") from exc
        expected = PREVIEW_SIZE if preview else CAPTURE_SIZE
        if jpeg_dimensions(data) != expected:
            raise CameraError(
                f"Demo image {sample.id} must be {expected[0]}x{expected[1]}"
            )
        return data

    def check_ready(self) -> None:
        """Validate the default capture/preview pair without capturing hardware."""
        sample = self.samples[self.settings.mock_sample]
        self._read(sample, preview=False)
        self._read(sample, preview=True)

    def capture(
        self, *, preview: bool = False, sample: str | None = None
    ) -> CapturedImage:
        started = perf_counter()
        sample_id = self.settings.mock_sample if sample is None else sample
        if sample_id not in self.samples:
            raise UnknownSampleError(
                "Unknown demo sample; see available_samples in /health."
            )
        data = self._read(self.samples[sample_id], preview=preview)
        width, height = PREVIEW_SIZE if preview else CAPTURE_SIZE
        elapsed = (perf_counter() - started) * 1000
        logger.bind(camera_mode="mock", sample_id=sample_id, capture_ms=elapsed).info(
            "Loaded demo JPEG; timing measures disk loading, not physical capture"
        )
        return CapturedImage(data, width, height, elapsed, preview, "mock", sample_id)


class UsbCamera:
    """Bound each V4L2 capture in a child process, including driver open/read stalls.

    A fresh device handle per request avoids stale buffered frames and is released
    on success, failure, or timeout. The API serializes all camera users.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def capture(
        self, *, preview: bool = False, sample: str | None = None
    ) -> CapturedImage:
        if sample is not None:
            raise SampleSelectionError("Sample selection requires MOCK_CAMERA=true.")
        command = [
            sys.executable,
            "-m",
            "edge_node.usb_capture",
            "--device",
            self.settings.usb_camera_device,
            "--width",
            str(self.settings.usb_capture_width),
            "--height",
            str(self.settings.usb_capture_height),
            "--frames",
            str(self.settings.usb_warmup_frames),
            "--quality",
            str(self.settings.jpeg_quality),
        ]
        if preview:
            command.append("--preview")
        started = perf_counter()
        try:
            result = subprocess.run(
                command,
                cwd=Path(__file__).resolve().parents[1],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=True,
                timeout=self.settings.camera_timeout_s,
            )
        except subprocess.TimeoutExpired as exc:
            raise CameraError(
                f"USB camera timed out after {self.settings.camera_timeout_s}s. "
                "Reconnect the camera and close other camera applications."
            ) from exc
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or b"").decode(errors="replace")[-1500:].strip()
            raise CameraError(f"USB camera capture failed: {detail}") from exc
        width, height = jpeg_dimensions(result.stdout)
        elapsed = (perf_counter() - started) * 1000
        logger.bind(camera_mode="usb", capture_ms=elapsed, preview=preview).info(
            "USB camera returned {}x{} in {:.2f} ms", width, height, elapsed
        )
        return CapturedImage(result.stdout, width, height, elapsed, preview, "usb")


Camera = RpicamCamera | MockCamera | UsbCamera


def create_camera(settings: Settings) -> Camera:
    """Select the configured provider explicitly; never fall back automatically."""
    if settings.mock_camera:
        return MockCamera(settings)
    return (
        UsbCamera(settings)
        if settings.camera_backend == "usb"
        else RpicamCamera(settings)
    )


def main() -> int:
    """Save captures to disk and print one JSON record per image."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true", help="Save a 640x480 JPEG.")
    parser.add_argument("--output", type=Path, help="New JPEG path; never overwrites.")
    parser.add_argument("--count", type=int, default=1, help="Capture 1–100 images.")
    parser.add_argument("--sample", help="Demo sample ID (requires MOCK_CAMERA=true).")
    args = parser.parse_args()
    if not 1 <= args.count <= 100:
        parser.error("--count must be between 1 and 100")
    if args.output is not None and args.count != 1:
        parser.error("--output requires --count 1; use CAPTURE_DIR for a batch")
    logger.remove()
    logger.add(sys.stderr, format="{level} | {message} | {extra}")
    try:
        settings = Settings()
        camera = create_camera(settings)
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
            image = camera.capture(preview=args.preview, sample=args.sample)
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
                        "camera_mode": image.camera_mode,
                        "demo_sample": image.sample_id,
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
