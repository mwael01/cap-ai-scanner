"""One persistent V4L2 handle. Send native MJPEG with bounded binary framing."""

import argparse
import json
import struct
import sys
from time import monotonic

import cv2


def packet(kind: bytes, payload: bytes) -> None:
    sys.stdout.buffer.write(struct.pack("!I", len(payload) + 1) + kind + payload)
    sys.stdout.buffer.flush()


def native_jpeg(data: bytes) -> bytes:
    """UVC drivers can return padded MJPEG buffers; retain only the JPEG envelope."""
    end = data.rfind(b"\xff\xd9")
    if not data.startswith(b"\xff\xd8") or end < 2:
        raise RuntimeError(
            "Camera returned an incomplete MJPEG frame "
            f"(start={data[:4].hex()}, tail={data[-4:].hex()})."
        )
    return data[: end + 2]


def run(args: argparse.Namespace) -> None:
    cv2.setNumThreads(1)
    source = int(args.device) if args.device.isdecimal() else args.device
    camera = cv2.VideoCapture(source, cv2.CAP_V4L2)
    try:
        if not camera.isOpened():
            raise RuntimeError(
                "Cannot open USB camera. Check connection, permissions, "
                "and other camera apps."
            )
        camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)
        camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        raw = camera.set(cv2.CAP_PROP_CONVERT_RGB, 0)
        locked = (
            camera.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)
            if args.lock_exposure
            else False
        )
        exposure_set = (
            camera.set(cv2.CAP_PROP_EXPOSURE, args.exposure)
            if locked and args.exposure is not None
            else False
        )
        packet(
            b"I",
            json.dumps(
                {
                    "native_mjpeg": raw,
                    "exposure_lock_requested": args.lock_exposure,
                    "exposure_lock_supported": locked,
                    "exposure_value_applied": exposure_set,
                    "exposure_detail": "Firmware exposure remains automatic."
                    if args.lock_exposure and not locked
                    else None,
                }
            ).encode(),
        )
        next_frame = 0.0
        started = monotonic()
        while True:
            ok, frame = camera.read()
            if not ok or frame is None or frame.size == 0:
                raise RuntimeError("USB camera stopped returning frames. Reconnecting.")
            now = monotonic()
            # Drain the hardware continuously, dropping frames before decode/IPC.
            if now < next_frame or now - started < 1.0:
                continue
            next_frame = max(next_frame + 1 / args.fps, now)
            if frame.ndim == 2 and frame.shape[0] == 1:
                data = native_jpeg(frame.tobytes())
            else:
                ok, encoded = cv2.imencode(
                    ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 90]
                )
                if not ok:
                    raise RuntimeError("Could not encode camera frame.")
                data = encoded.tobytes()
            packet(b"F", data)
    finally:
        camera.release()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", required=True)
    for name in ("width", "height", "fps"):
        parser.add_argument(f"--{name}", required=True, type=int)
    parser.add_argument("--lock-exposure", action="store_true")
    parser.add_argument("--exposure", type=float)
    try:
        run(parser.parse_args())
    except BrokenPipeError:
        return 0
    except (RuntimeError, cv2.error) as exc:
        packet(b"E", str(exc).encode())
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
