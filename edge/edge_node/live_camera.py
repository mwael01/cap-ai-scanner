"""Shared latest-frame cache; slow clients never build a backlog or open V4L2."""

import json
import os
import selectors
import struct
import subprocess
import sys
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Condition, Event, Lock, Thread
from time import monotonic, perf_counter

import cv2
import numpy as np

from edge_node.camera import CameraError, CapturedImage, jpeg_dimensions
from edge_node.config import Settings

MAX_PACKET = 8 * 1024 * 1024


class PacketReader:
    """Validate framing before allowing an untrusted driver payload into memory."""

    def __init__(self) -> None:
        self.buffer = bytearray()

    def feed(self, data: bytes) -> list[tuple[bytes, bytes]]:
        self.buffer.extend(data)
        result = []
        while len(self.buffer) >= 4:
            length = struct.unpack_from("!I", self.buffer)[0]
            if not 1 <= length <= MAX_PACKET:
                raise CameraError("Invalid USB worker frame length.")
            if len(self.buffer) < length + 4:
                break
            kind = bytes(self.buffer[4:5])
            result.append((kind, bytes(self.buffer[5 : 4 + length])))
            del self.buffer[: 4 + length]
        return result


class UsbStream:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.condition = Condition()
        self.lifecycle = Lock()
        self.stop = Event()
        self.thread: Thread | None = None
        self.process: subprocess.Popen | None = None
        self.raw: bytes | None = None
        self.preview: bytes | None = None
        self.sequence = 0
        self.preview_sequence = 0
        self.received_at = 0.0
        self.last_used = 0.0
        self.viewers = 0
        self.starts = 0
        self.error: str | None = None
        self.info: dict = {}
        self.arrivals: deque[float] = deque(maxlen=32)

    def start(self) -> None:
        with self.lifecycle:
            if self.stop.is_set():
                raise CameraError("Camera stream is stopped.")
            self.last_used = monotonic()
            if self.thread is None:
                self.thread = Thread(target=self._run, name="usb-stream", daemon=True)
                self.thread.start()

    def _command(self) -> list[str]:
        args = [
            sys.executable,
            "-m",
            "edge_node.usb_stream_worker",
            "--device",
            self.settings.usb_camera_device,
            "--width",
            str(self.settings.usb_capture_width),
            "--height",
            str(self.settings.usb_capture_height),
            "--fps",
            str(self.settings.usb_stream_fps),
        ]
        if self.settings.usb_lock_exposure:
            args.append("--lock-exposure")
        if self.settings.usb_exposure_value is not None:
            args.extend(["--exposure", str(self.settings.usb_exposure_value)])
        return args

    def _publish(self, jpeg: bytes) -> None:
        width, height = jpeg_dimensions(jpeg)
        if not (640 <= width <= 4096 and 480 <= height <= 3072):
            raise CameraError(f"Unsupported USB frame: {width}x{height}.")
        # Only encode a preview when at least one client needs it. All clients share it.
        preview = self._preview(jpeg) if self.viewers else None
        with self.condition:
            self.raw = jpeg
            self.sequence += 1
            self.received_at = monotonic()
            self.arrivals.append(self.received_at)
            self.error = None
            if preview is not None:
                self.preview = preview
                self.preview_sequence = self.sequence
            self.condition.notify_all()

    def _preview(self, jpeg: bytes) -> bytes:
        frame = cv2.imdecode(
            np.frombuffer(jpeg, np.uint8),
            cv2.IMREAD_REDUCED_COLOR_2 | cv2.IMREAD_IGNORE_ORIENTATION,
        )
        if frame is None:
            raise CameraError("Could not decode camera preview.")
        scale = min(640 / frame.shape[1], 480 / frame.shape[0], 1)
        if scale < 1:
            frame = cv2.resize(
                frame, (round(frame.shape[1] * scale), round(frame.shape[0] * scale))
            )
        ok, encoded = cv2.imencode(
            ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self.settings.usb_preview_quality]
        )
        if not ok:
            raise CameraError("Could not encode preview.")
        return encoded.tobytes()

    def _run(self) -> None:
        while not self.stop.is_set():
            if not self.viewers and monotonic() - self.last_used > 15:
                self.stop.wait(0.25)
                continue
            try:
                self.process = subprocess.Popen(
                    self._command(),
                    cwd=Path(__file__).resolve().parents[1],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    bufsize=0,
                )
                self.starts += 1
                with self.condition:
                    self.raw = self.preview = None
                    self.arrivals.clear()
                self._read(self.process)
            except (OSError, CameraError, ValueError, cv2.error) as exc:
                with self.condition:
                    self.raw = self.preview = None
                    self.error = str(exc)
                    self.condition.notify_all()
            finally:
                process = self.process
                if process is not None:
                    if process.poll() is None:
                        process.kill()
                    process.wait(timeout=3)
                    if process.stdout is not None:
                        process.stdout.close()
                self.process = None
            self.stop.wait(1)

    def _read(self, process: subprocess.Popen) -> None:
        assert process.stdout is not None
        os.set_blocking(process.stdout.fileno(), False)
        reader = PacketReader()
        last_frame = monotonic()
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while not self.stop.is_set():
                if not self.viewers and monotonic() - self.last_used > 15:
                    return
                if monotonic() - last_frame > self.settings.camera_timeout_s:
                    raise CameraError(
                        "USB stream stalled; restarting the camera worker."
                    )
                for key, _ in selector.select(timeout=0.25):
                    data = os.read(key.fd, 65536)
                    if not data:
                        raise CameraError("USB camera disconnected; reconnecting.")
                    for kind, payload in reader.feed(data):
                        if kind == b"F":
                            self._publish(payload)
                            last_frame = monotonic()
                        elif kind == b"I":
                            self.info = json.loads(payload)
                        elif kind == b"E":
                            raise CameraError(payload.decode(errors="replace"))
                        else:
                            raise CameraError("Unexpected USB worker packet.")

    def latest(
        self, *, after: int = -1, timeout: float | None = None
    ) -> tuple[int, bytes]:
        self.start()
        deadline = monotonic() + (timeout or self.settings.camera_timeout_s)
        with self.condition:
            while not self.stop.is_set():
                if (
                    self.raw is not None
                    and self.sequence > after
                    and monotonic() - self.received_at < 1
                ):
                    return self.sequence, self.raw
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise CameraError(
                        self.error or "Waiting for USB camera frames timed out."
                    )
                self.condition.wait(min(remaining, 0.25))
        raise CameraError("Camera stream stopped.")

    def capture(self, *, preview: bool = False) -> CapturedImage:
        started = perf_counter()
        _, data = self.latest(after=self.sequence)
        if preview:
            data = self._preview(data)
        width, height = jpeg_dimensions(data)
        return CapturedImage(
            data, width, height, (perf_counter() - started) * 1000, preview, "usb"
        )

    @contextmanager
    def subscription(self) -> Iterator[None]:
        self.start()
        with self.condition:
            if self.viewers >= 4:
                raise CameraError("At most four live preview viewers are supported.")
            self.viewers += 1
        try:
            yield
        finally:
            with self.condition:
                self.viewers -= 1

    def preview_after(self, sequence: int) -> tuple[int, bytes] | None:
        with self.condition:
            if (
                self.preview is not None
                and self.preview_sequence > sequence
                and monotonic() - self.received_at < 1
            ):
                return self.preview_sequence, self.preview
        return None

    @staticmethod
    def multipart(sequence: int, data: bytes) -> bytes:
        return (
            b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
            + str(len(data)).encode()
            + b"\r\nX-Frame-Sequence: "
            + str(sequence).encode()
            + b"\r\n\r\n"
            + data
            + b"\r\n"
        )

    def frames(self) -> Iterator[bytes]:
        with self.subscription():
            sequence = -1
            while not self.stop.is_set():
                with self.condition:
                    self.condition.wait_for(
                        lambda sequence=sequence: (
                            self.stop.is_set()
                            or (
                                self.preview is not None
                                and self.preview_sequence > sequence
                            )
                        ),
                        timeout=1,
                    )
                    if self.preview is None or self.preview_sequence <= sequence:
                        continue
                    data = self.preview
                    sequence = self.preview_sequence
                yield self.multipart(sequence, data)

    def status(self) -> dict:
        with self.condition:
            fps = (
                (len(self.arrivals) - 1) / (self.arrivals[-1] - self.arrivals[0])
                if len(self.arrivals) > 1
                else 0
            )
            return {
                "available": self.raw is not None
                and monotonic() - self.received_at < 1,
                "fps": round(fps, 1),
                "viewers": self.viewers,
                "worker_starts": self.starts,
                "worker_pid": self.process.pid if self.process else None,
                "frame_sequence": self.sequence,
                "detail": self.error,
                **self.info,
            }

    def close(self) -> None:
        self.stop.set()
        with self.condition:
            self.condition.notify_all()
        if self.thread is not None:
            self.thread.join(timeout=4)
