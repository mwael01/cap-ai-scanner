"""Persist a viewing correction without changing sensor or calibration coordinates."""

from threading import Lock
from typing import Literal

from loguru import logger
from pydantic import ValidationError

from edge_node.calibration import atomic_json
from edge_node.config import Settings
from edge_node.layout import Schema


class OrientationRequest(Schema):
    rotation: Literal[0, 90, 180, 270]


class SavedOrientation(OrientationRequest):
    version: Literal[1] = 1
    device: str


class PreviewOrientation:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.path = settings.local_db_path.parent / "camera_preview.json"
        self.lock = Lock()
        self.rotation = 0
        self.detail: str | None = None
        if settings.mock_camera or settings.camera_backend != "usb":
            return
        self.rotation = settings.usb_preview_rotation
        try:
            saved = SavedOrientation.model_validate_json(self.path.read_text())
            if saved.device == settings.usb_camera_device:
                self.rotation = saved.rotation
        except FileNotFoundError:
            pass
        except (OSError, ValidationError) as exc:
            self.detail = (
                "Saved preview orientation is unreadable; using the configured default."
            )
            logger.warning("{} {}", self.detail, exc)

    def set(self, request: OrientationRequest) -> dict:
        with self.lock:
            saved = SavedOrientation(
                device=self.settings.usb_camera_device, rotation=request.rotation
            )
            atomic_json(self.path, saved.model_dump())
            self.rotation = saved.rotation
            self.detail = None
        return self.status()

    def status(self) -> dict:
        return {
            "preview_rotation": self.rotation,
            "preview_orientation_detail": self.detail,
            "rotation_scope": "display_only",
        }
