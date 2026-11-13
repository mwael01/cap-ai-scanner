"""Backend microservice configuration via pydantic-settings."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Runtime settings for the Hugging Face Spaces heavy AI service."""

    model_config = SettingsConfigDict(
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "0.0.0.0"
    port: int = 7860

    mock_models: bool = False
    ocr_model_id: str = "microsoft/trocr-small-handwritten"
    ocr_model_dir: Path = BACKEND_ROOT / "app" / "ml" / "assets" / "trocr-onnx"
    grader_model_id: str = "sentence-transformers/all-MiniLM-L6-v2"
    grader_model_dir: Path = BACKEND_ROOT / "app" / "ml" / "assets" / "grader-onnx"
    metrics_dir: Path = BACKEND_ROOT / "app" / "ml" / "assets"

    semantic_weight: float = Field(default=0.60, ge=0.0, le=1.0)
    keyword_weight: float = Field(default=0.40, ge=0.0, le=1.0)
    contradiction_penalty: float = Field(default=0.25, ge=0.0, le=1.0)
    fuzzy_keyword_threshold: int = Field(default=85, ge=50, le=100)
    ocr_confidence_threshold: float = Field(default=0.70, ge=0.0, le=1.0)

    supabase_url: str | None = None
    supabase_anon_key: str | None = None
    supabase_bucket: str = "exam-scans"
    supabase_timeout_s: float = Field(default=15.0, gt=0.0, le=60.0)
