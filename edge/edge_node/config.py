"""Validated edge configuration, independent of the shell's working directory."""

from pathlib import Path

from pydantic import Field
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
