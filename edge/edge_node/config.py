"""Validated edge configuration, independent of the shell's working directory."""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

EDGE_ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    """Environment variables override values in edge/.env."""

    model_config = SettingsConfigDict(
        env_file=(EDGE_ROOT / ".env", EDGE_ROOT / ".env.heavy"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    heavy_api_url: str = "https://cap-bio-inference.vercel.app"
    heavy_api_key: SecretStr | None = None
    mock_camera: bool = False
    camera_backend: Literal["usb", "rpicam"] = "usb"
    usb_camera_device: str = "/dev/video0"
    usb_capture_width: int = Field(default=1920, ge=640, le=4096)
    usb_capture_height: int = Field(default=1080, ge=480, le=3072)
    usb_warmup_frames: int = Field(default=3, ge=1, le=30)
    usb_stream_fps: int = Field(default=10, ge=2, le=20)
    usb_preview_quality: int = Field(default=75, ge=40, le=95)
    usb_preview_rotation: Literal[0, 90, 180, 270] = 90
    usb_lock_exposure: bool = True
    usb_exposure_value: float | None = Field(default=None, allow_inf_nan=False)
    auto_capture_enabled: bool = False
    paper_stable_s: float = Field(default=0.8, ge=0.3, le=5)
    paper_detection_hz: float = Field(default=4, ge=1, le=8)
    capture_queue_limit: int = Field(default=10, ge=1, le=50)
    host: str = "0.0.0.0"
    port: int = Field(default=8001, ge=1, le=65535)
    camera_command: str = "rpicam-still"
    camera_warmup_ms: int = Field(default=500, ge=100, le=5000)
    camera_timeout_s: float = Field(default=10.0, gt=0, le=60)
    jpeg_quality: int = Field(default=95, ge=1, le=100)
    capture_dir: Path = EDGE_ROOT / "data" / "captures"
    local_db_path: Path = EDGE_ROOT / "data" / "scanner_local.db"
    local_min_free_mb: int = Field(default=128, ge=0, le=4096)
    mock_image_dir: Path = EDGE_ROOT / "demo_images"
    mock_sample: str = "demo-perfect"
    lens_calibration_path: Path | None = None
    calibration_dir: Path = EDGE_ROOT / "data" / "calibration"
    quality_min_sharpness: float = Field(default=120.0, gt=0, allow_inf_nan=False)
    quality_min_brightness: float = Field(default=100.0, gt=0, le=255)
    quality_max_illumination_cv: float = Field(default=0.10, gt=0, le=1)
    green_led_pin: int = Field(default=24, ge=2, le=27)
    red_led_pin: int = Field(default=25, ge=2, le=27)
    buzzer_pin: int = Field(default=23, ge=2, le=27)
    buzzer_type: Literal["active", "passive"] = "active"
    indicator_gpio_chip: int = Field(default=0, ge=0)
    lighting_pin: int = Field(default=12, ge=2, le=27)
    lighting_warmup_ms: int = Field(default=80, ge=0, le=2000)
    lighting_on_preview: bool = True
    lighting_on_auto_capture: bool = True

    # 1.54" SPI ST7789 Display Subsystem (Milestone 7.8)
    display_enabled: bool = True
    display_mode: Literal["disabled", "mock", "hardware"] = "mock"
    display_spi_bus: int = Field(default=0, ge=0, le=2)
    display_spi_device: int = Field(default=0, ge=0, le=2)
    display_dc_pin: int = Field(default=27, ge=2, le=27)
    display_rst_pin: int = Field(default=17, ge=2, le=27)
    display_cs_pin: int = Field(default=8, ge=2, le=27)
    display_spi_speed_hz: int = Field(default=8_000_000, ge=1_000_000, le=60_000_000)
    display_rotation: Literal[0, 90, 180, 270] = 0
    display_layout: Literal["full", "right-landscape"] = "full"
    # Clockwise content rotation; keeps the working physical half fixed.
    display_content_rotation: Literal[90, 270] = 90
    display_x_offset: int = Field(default=0, ge=-100, le=100)
    display_y_offset: int = Field(default=0, ge=-100, le=100)
    display_hold_s: float = Field(default=5.0, ge=0.05, le=30.0)
    display_init_profile: Literal["minimal", "lcdwiki-1541"] = "lcdwiki-1541"
    display_bgr: bool = True
    display_spi_mode: Literal[0, 3] = 0

    # Supabase Cloud Sync (Milestone 8)
    supabase_url: str | None = None
    supabase_anon_key: str | None = None
    supabase_bucket: str = "exam-scans"
    sync_enabled: bool = False
    sync_interval_s: float = Field(default=30.0, ge=5.0, le=3600.0)
    sync_timeout_s: float = Field(default=10.0, ge=1.0, le=60.0)
    backend_url: str | None = None
    scanner_id: str = Field(default="cap-scanner", pattern=r"^[a-z0-9-]{1,48}$")
    cloud_bridge_enabled: bool = False
    cloud_bridge_interval_s: float = Field(default=5, ge=2, le=60)
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "https://cap-ai-scanner.vercel.app",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )

    @field_validator(
        "usb_preview_rotation",
        "display_rotation",
        "display_content_rotation",
        "display_spi_mode",
        mode="before",
    )
    @classmethod
    def parse_preview_rotation(cls, value: int | str) -> int:
        """Environment and dotenv sources provide numeric literals as strings."""
        return int(value) if isinstance(value, str) else value

    @model_validator(mode="after")
    def distinct_indicator_pins(self) -> "Settings":
        if self.display_layout == "right-landscape" and self.display_rotation != 0:
            raise ValueError("Right-half layout requires DISPLAY_ROTATION=0.")
        if self.display_enabled and self.display_mode == "hardware":
            from edge_node.st7789 import validate_spi_selection

            validate_spi_selection(
                self.display_spi_bus, self.display_spi_device, self.display_cs_pin
            )
            if {self.display_dc_pin, self.display_rst_pin} & {7, 8, 9, 10, 11}:
                raise ValueError("Display DC/RST must not use reserved SPI0 pins.")
        pins: list[tuple[str, int]] = [
            ("buzzer_pin", self.buzzer_pin),
            ("lighting_pin", self.lighting_pin),
            ("green_led_pin", self.green_led_pin),
            ("red_led_pin", self.red_led_pin),
        ]
        if self.display_enabled:
            pins.append(("display_dc_pin", self.display_dc_pin))
            pins.append(("display_rst_pin", self.display_rst_pin))
            pins.append(("display_cs_pin", self.display_cs_pin))

        seen: dict[int, str] = {}
        for name, pin in pins:
            if pin in seen:
                raise ValueError(
                    f"GPIO pin collision: {seen[pin]} and {name} both use pin {pin}"
                )
            seen[pin] = name
        return self

    @field_validator("usb_camera_device")
    @classmethod
    def valid_usb_device(cls, value: str) -> str:
        import re

        if not (
            value.isdecimal()
            or re.fullmatch(r"/dev/video[0-9]+", value)
            or re.fullmatch(r"/dev/v4l/by-id/[A-Za-z0-9][A-Za-z0-9_.:+-]*", value)
        ):
            raise ValueError("Use a camera index, /dev/videoN, or /dev/v4l/by-id/name")
        return value

    @field_validator(
        "capture_dir", "mock_image_dir", "local_db_path", "calibration_dir"
    )
    @classmethod
    def resolve_capture_dir(cls, value: Path) -> Path:
        """Resolve configured relative paths from edge/, even outside that folder."""
        value = value.expanduser()
        return value if value.is_absolute() else EDGE_ROOT / value

    @field_validator("lens_calibration_path")
    @classmethod
    def resolve_calibration(cls, value: Path | None) -> Path | None:
        return None if value is None else cls.resolve_capture_dir(value)
