"""Short-lived OpenCV USB worker; the parent enforces a hard capture deadline."""

import argparse
import sys

import cv2


def capture_usb(
    device: str, width: int, height: int, frames: int, quality: int, preview: bool
) -> bytes:
    source = int(device) if device.isdecimal() else device
    camera = cv2.VideoCapture(
        source, cv2.CAP_V4L2 if sys.platform == "linux" else cv2.CAP_ANY
    )
    try:
        if not camera.isOpened():
            raise RuntimeError(
                f"Cannot open {device}. Check USB_CAMERA_DEVICE, USB connection, "
                "video-group permissions, and other apps using the camera."
            )
        camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        for _ in range(frames):
            ok, frame = camera.read()
            if not ok or frame is None or frame.size == 0:
                raise RuntimeError("USB camera returned no frame. Reconnect and retry.")
        actual_height, actual_width = frame.shape[:2]
        if (
            actual_width < 640
            or actual_height < 480
            or actual_width > 4096
            or actual_height > 3072
            or actual_width * actual_height > 4096 * 3072
        ):
            raise RuntimeError(
                f"Unsupported USB frame size: {actual_width}x{actual_height}."
            )
        # Keep the capture field of view; never stretch a widescreen USB image.
        if preview:
            scale = min(640 / actual_width, 480 / actual_height, 1.0)
            frame = cv2.resize(
                frame, (round(actual_width * scale), round(actual_height * scale))
            )
        ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            raise RuntimeError("Could not encode the USB camera frame.")
        return encoded.tobytes()
    finally:
        camera.release()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", required=True)
    for name in ("width", "height", "frames", "quality"):
        parser.add_argument(f"--{name}", required=True, type=int)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    try:
        data = capture_usb(
            args.device,
            args.width,
            args.height,
            args.frames,
            args.quality,
            args.preview,
        )
        sys.stdout.buffer.write(data)
    except (RuntimeError, cv2.error) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
