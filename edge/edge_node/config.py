"""Validated edge configuration, independent of the shell's working directory."""

from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

EDGE_ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    """Environment variables override values in edge/.env."""

    model_config = SettingsConfigDict(
        env_file=EDGE_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    mock_camera: bool = False
    host: str = "0.0.0.0"
    port: int = Field(default=8001, ge=1, le=65535)
    camera_command: str = "rpicam-still"
    camera_warmup_ms: int = Field(default=500, ge=100, le=5000)
    camera_timeout_s: float = Field(default=10.0, gt=0, le=60)
    jpeg_quality: int = Field(default=95, ge=1, le=100)
    capture_dir: Path = EDGE_ROOT / "data" / "captures"
    mock_image_dir: Path = EDGE_ROOT / "demo_images"
    mock_sample: str = "demo-perfect"
    quality_min_sharpness: float = Field(default=120.0, gt=0, allow_inf_nan=False)
    quality_min_brightness: float = Field(default=100.0, gt=0, le=255)
    quality_max_illumination_cv: float = Field(default=0.10, gt=0, le=1)

    @field_validator("capture_dir", "mock_image_dir")
    @classmethod
    def resolve_capture_dir(cls, value: Path) -> Path:
        """Resolve configured relative paths from edge/, even outside that folder."""
        value = value.expanduser()
        return value if value.is_absolute() else EDGE_ROOT / value
