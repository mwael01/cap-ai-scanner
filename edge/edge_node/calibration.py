"""Local calibration evidence. Images live on disk; only corner arrays enter RAM."""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
from pydantic import Field

from edge_node.camera import CameraError, CapturedImage
from edge_node.config import Settings
from edge_node.grading import Calibration, jpeg, read_calibration
from edge_node.layout import Schema
from edge_node.quality import inspect_quality


class CalibrationError(ValueError):
    """An actionable calibration or evidence error."""


class Board(Schema):
    columns: int = Field(default=9, ge=4, le=12)
    rows: int = Field(default=6, ge=4, le=10)
    square_mm: float = Field(default=25, ge=5, le=100)


class TestRequest(Schema):
    distance_cm: float | None = Field(default=None, ge=5, le=150)


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False))
    temporary.replace(path)


def pixels(image: CapturedImage) -> np.ndarray:
    frame = cv2.imdecode(np.frombuffer(image.jpeg, np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise CameraError("Could not decode camera pixels.")
    return frame


class CalibrationStore:
    """Called under the API's shared camera lock for all mutations."""

    def __init__(
        self, settings: Settings, preview_rotation: Callable[[], int] = lambda: 0
    ) -> None:
        self.settings = settings
        self.root = settings.calibration_dir
        self.preview_rotation = preview_rotation

    def source(self) -> str:
        if self.settings.mock_camera:
            return "mock"
        return (
            f"usb:{self.settings.usb_camera_device}"
            if self.settings.camera_backend == "usb"
            else "rpicam"
        )

    def directory(self, record_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}", record_id):
            raise CalibrationError("Invalid calibration record ID.")
        return self.root / record_id

    def session(self, session_id: str) -> dict:
        path = self.directory(session_id) / "session.json"
        if not path.exists():
            raise CalibrationError("Calibration session does not exist.")
        return json.loads(path.read_text())

    def start(self, board: Board) -> dict:
        session_id = uuid4().hex
        session = {
            "id": session_id,
            "created_at": datetime.now(UTC).isoformat(),
            "source": self.source(),
            "preview_rotation": self.preview_rotation(),
            "board": board.model_dump(),
            "samples": [],
            "result": None,
        }
        atomic_json(self.directory(session_id) / "session.json", session)
        return session

    def collect(self, session_id: str, image: CapturedImage) -> dict:
        session = self.session(session_id)
        if session["source"] != self.source():
            raise CalibrationError(
                "Camera source changed. Start a new calibration session."
            )
        if image.camera_mode == "mock":
            raise CalibrationError(
                "Lens calibration requires a physical checkerboard and camera."
            )
        if session["result"] is not None:
            raise CalibrationError(
                "This session is solved. Start a new session to collect more views."
            )
        if len(session["samples"]) >= 24:
            raise CalibrationError(
                "Session has 24 views. Solve it or start another session."
            )
        size = [image.width, image.height]
        if session.get("image_size", size) != size:
            raise CalibrationError(
                "Resolution changed. Start a new calibration session."
            )
        board = Board(**session["board"])
        frame = pixels(image)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        scale = min(1280 / image.width, 960 / image.height, 1.0)
        small = cv2.resize(
            gray, (round(image.width * scale), round(image.height * scale))
        )
        found, corners = cv2.findChessboardCorners(
            small,
            (board.columns, board.rows),
            cv2.CALIB_CB_ADAPTIVE_THRESH
            | cv2.CALIB_CB_NORMALIZE_IMAGE
            | cv2.CALIB_CB_FAST_CHECK,
        )
        if not found:
            raise CalibrationError(
                "Checkerboard not found. Show the entire board, check inner-corner "
                "counts, and improve focus or lighting."
            )
        corners *= np.array(
            [image.width / small.shape[1], image.height / small.shape[0]], np.float32
        )
        corners = cv2.cornerSubPix(
            gray,
            corners,
            (11, 11),
            (-1, -1),
            (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER, 30, 0.001),
        )
        for previous in session["samples"]:
            difference = np.asarray(previous["corners"]) - corners.reshape(-1, 2)
            if np.sqrt(np.mean(difference**2)) < min(size) * 0.015:
                raise CalibrationError(
                    "This view repeats an earlier view. "
                    "Tilt or move the board before collecting again."
                )
        sample_id = f"sample-{len(session['samples']) + 1:02d}"
        directory = self.directory(session_id)
        (directory / f"{sample_id}-raw.jpg").write_bytes(image.jpeg)
        cv2.drawChessboardCorners(frame, (board.columns, board.rows), corners, True)
        (directory / f"{sample_id}-corners.jpg").write_bytes(jpeg(frame))
        session["image_size"] = size
        session["samples"].append(
            {
                "id": sample_id,
                "corners": corners.reshape(-1, 2).tolist(),
                "capture_ms": image.capture_ms,
                "captured_at": datetime.now(UTC).isoformat(),
                "preview_rotation": self.preview_rotation(),
            }
        )
        atomic_json(directory / "session.json", session)
        return session

    def solve(self, session_id: str) -> dict:
        session = self.session(session_id)
        if session["result"] is not None:
            return session
        if len(session["samples"]) < 8:
            raise CalibrationError(
                "Collect at least 8 distinct views (12–20 recommended), "
                "covering the center, edges, and different tilts."
            )
        board = Board(**session["board"])
        objects = np.zeros((board.columns * board.rows, 3), np.float32)
        objects[:, :2] = (
            np.mgrid[: board.columns, : board.rows].T.reshape(-1, 2) * board.square_mm
        )
        points = [
            np.asarray(item["corners"], np.float32).reshape(-1, 1, 2)
            for item in session["samples"]
        ]
        object_points = [objects] * len(points)
        size = tuple(session["image_size"])
        rms, matrix, distortion, rotations, translations = cv2.calibrateCamera(
            object_points, points, size, None, None
        )
        if (
            not np.isfinite(rms)
            or rms > 1
            or not np.isfinite(matrix).all()
            or not (
                size[0] * 0.1 < matrix[0, 0] < size[0] * 10
                and size[1] * 0.1 < matrix[1, 1] < size[1] * 10
            )
        ):
            raise CalibrationError(
                "Calibration is unstable or RMS exceeds 1 px. "
                "Start again with sharper views and varied board tilts."
            )
        calibration = Calibration(
            version=1,
            image_width=size[0],
            image_height=size[1],
            camera_matrix=matrix.tolist(),
            distortion_coefficients=distortion.ravel().tolist(),
        )
        errors = []
        for corners, rotation, translation in zip(
            points, rotations, translations, strict=True
        ):
            projected, _ = cv2.projectPoints(
                objects, rotation, translation, matrix, distortion
            )
            errors.append(
                round(
                    float(np.sqrt(np.mean(np.sum((projected - corners) ** 2, axis=2)))),
                    4,
                )
            )
        directory = self.directory(session_id)
        atomic_json(directory / "lens.json", calibration.model_dump())
        raw = cv2.imdecode(
            np.frombuffer((directory / "sample-01-raw.jpg").read_bytes(), np.uint8),
            cv2.IMREAD_COLOR,
        )
        (directory / "corrected.jpg").write_bytes(
            jpeg(cv2.undistort(raw, matrix, distortion))
        )
        session["result"] = {
            "preview_rotation": session["samples"][0].get(
                "preview_rotation", session.get("preview_rotation", 0)
            ),
            "rms_px": round(rms, 4),
            "per_view_rms_px": errors,
            "target_rms_px": 0.35,
            "target_met": rms < 0.35,
            "solved_at": datetime.now(UTC).isoformat(),
            "calibration": calibration.model_dump(),
        }
        atomic_json(directory / "session.json", session)
        return session

    def activate(self, session_id: str) -> dict:
        session = self.session(session_id)
        if self.settings.lens_calibration_path is not None:
            raise CalibrationError(
                "LENS_CALIBRATION_PATH overrides dashboard profiles. "
                "Unset it and restart to use a dashboard calibration."
            )
        if (
            session["source"] != self.source()
            or session["source"] == "mock"
            or session["result"] is None
        ):
            raise CalibrationError(
                "Solve a calibration for this physical camera before activating it."
            )
        atomic_json(
            self.root / "active.json", {"id": session_id, "source": self.source()}
        )
        return {"active_session": session_id}

    def active(self) -> dict | None:
        path = self.root / "active.json"
        if not path.exists():
            return None
        try:
            active = json.loads(path.read_text())
            self.directory(active["id"])
            if not isinstance(active["source"], str):
                raise ValueError("Invalid calibration source")
            return active
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise CameraError(
                "Active calibration record is invalid or unreadable."
            ) from exc

    def for_grading(self) -> Calibration | None:
        if self.settings.lens_calibration_path is not None:
            return read_calibration(self.settings.lens_calibration_path)
        if self.settings.mock_camera:
            return None
        active = self.active()
        if active is None:
            return None
        if active["source"] != self.source():
            raise CameraError(
                "Active lens calibration belongs to a different camera. "
                "Recalibrate this camera."
            )
        return read_calibration(self.directory(active["id"]) / "lens.json")

    def test(self, image: CapturedImage, request: TestRequest) -> dict:
        inspection = inspect_quality(image.jpeg, self.settings)
        frame = pixels(image)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        grid = [
            [round(float(cell.mean()), 2) for cell in np.array_split(row, 3, axis=1)]
            for row in np.array_split(gray, 3)
        ]
        for points, marker_id in zip(inspection.corners, inspection.ids, strict=True):
            polygon = points.reshape(4, 2).astype(np.int32)
            cv2.polylines(frame, [polygon], True, (50, 180, 30), 3)
            x, y = polygon[0]
            cv2.putText(
                frame,
                str(marker_id),
                (int(x), int(y) - 8),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (50, 180, 30),
                2,
            )
        record_id = uuid4().hex
        directory = self.directory(record_id)
        directory.mkdir(parents=True)
        (directory / "raw.jpg").write_bytes(image.jpeg)
        (directory / "annotated.jpg").write_bytes(jpeg(frame))
        report = {
            "id": record_id,
            "captured_at": datetime.now(UTC).isoformat(),
            "camera_mode": image.camera_mode,
            "preview_rotation": self.preview_rotation()
            if image.camera_mode == "usb"
            else 0,
            "source": self.source(),
            "distance_cm": request.distance_cm,
            "width": image.width,
            "height": image.height,
            "capture_ms": round(image.capture_ms, 2),
            "quality": inspection.report.model_dump(),
            "frame_luminance_grid": grid,
            "grid_note": "Whole-frame mean brightness, including ink and background; "
            "page acceptance uses paper patches.",
            "raw_url": f"/calibration/evidence/{record_id}/raw.jpg",
            "annotated_url": f"/calibration/evidence/{record_id}/annotated.jpg",
        }
        atomic_json(directory / "test.json", report)
        return report

    def tests(self) -> list[dict]:
        paths = sorted(
            self.root.glob("*/test.json"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )[:100]
        return [json.loads(path.read_text()) for path in paths]
