"""Decoupled ST7789 display manager with background worker thread and state machine."""

from __future__ import annotations

import queue
import threading
import time
from typing import TYPE_CHECKING, Any

from loguru import logger
from PIL import Image

from edge_node import display_landscape, display_renderer
from edge_node.config import Settings
from edge_node.st7789 import BaseST7789, MockST7789Driver, ST7789Driver

if TYPE_CHECKING:
    from gpiozero.pins import Factory


class DisplayManager:
    """Manages ST7789 rendering in a background worker thread.

    Never blocks camera capture, quality checks, or local OMR grading pipelines.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        pin_factory: Factory | None = None,
    ) -> None:
        self.settings = settings
        self._renderer = (
            display_landscape
            if settings.display_layout == "right-landscape"
            else display_renderer
        )
        self.mode = settings.display_mode
        self.enabled = settings.display_enabled and self.mode != "disabled"
        self.hold_s = settings.display_hold_s
        self.current_screen = "disabled" if not self.enabled else "idle"

        self._lock = threading.RLock()
        # Keep only the newest pending state. An eight-frame FIFO at the 1 MHz
        # diagnostic clock can make the screen several seconds behind reality.
        self._queue: queue.Queue[tuple[str, Image.Image] | None] = queue.Queue(
            maxsize=1
        )
        self._hold_timer: threading.Timer | None = None
        self._closed = False
        self._render_count = 0
        self._last_render_ms = 0.0
        self._last_error: str | None = None
        self._render_errors = 0
        self._dropped_frames = 0
        self._status = "starting" if self.enabled else "disabled"
        self._init_status = "pending" if self.enabled else "disabled"
        self._cached_ip = "0.0.0.0"
        self._cached_port = settings.port
        self._cached_mode_name = "AUTO-CAPTURE"
        self._driver: BaseST7789 | None = None

        if not self.enabled:
            return

        # Initialize hardware or mock driver
        if self.mode == "hardware":
            try:
                self._driver = ST7789Driver(
                    spi_bus=settings.display_spi_bus,
                    spi_device=settings.display_spi_device,
                    dc_pin=settings.display_dc_pin,
                    rst_pin=settings.display_rst_pin,
                    cs_pin=settings.display_cs_pin,
                    speed_hz=settings.display_spi_speed_hz,
                    rotation=settings.display_rotation,
                    x_offset=settings.display_x_offset,
                    y_offset=settings.display_y_offset,
                    pin_factory=pin_factory,
                    init_profile=settings.display_init_profile,
                    bgr=settings.display_bgr,
                    spi_mode=settings.display_spi_mode,
                )
            except Exception as exc:
                logger.warning(
                    "Could not initialize hardware ST7789: {}",
                    exc,
                )
                self._last_error = str(exc)
                self._status = self._init_status = "failed"
                self.current_screen = "unavailable"
                return
        else:
            self._driver = MockST7789Driver(
                rotation=settings.display_rotation,
                x_offset=settings.display_x_offset,
                y_offset=settings.display_y_offset,
                bgr=settings.display_bgr,
                spi_mode=settings.display_spi_mode,
            )

        self._status = self._init_status = "ready"
        # Start decoupled worker thread
        self._worker_thread = threading.Thread(
            target=self._worker_loop, daemon=True, name="st7789_display_worker"
        )
        self._worker_thread.start()
        self.current_screen = "standby"

    def _worker_loop(self) -> None:
        """Background thread executing SPI pixel transmission."""
        try:
            while not self._closed:
                try:
                    item = self._queue.get(timeout=0.2)
                except queue.Empty:
                    continue
                try:
                    if item is None or self._closed:
                        break
                    screen_name, img = item
                    start_t = time.perf_counter()
                    assert self._driver is not None
                    self._driver.display_image(img)
                    with self._lock:
                        self._render_count += 1
                        self._last_render_ms = (time.perf_counter() - start_t) * 1000.0
                        self.current_screen = screen_name
                        self._status = "ready"
                except Exception as exc:
                    with self._lock:
                        self._last_error = str(exc)
                        self._render_errors += 1
                        self._status = "failed"
                    logger.warning("Error rendering frame to ST7789: {}", exc)
                finally:
                    self._queue.task_done()
        finally:
            self._close_driver()

    def _submit(self, screen_name: str, img: Image.Image) -> None:
        """Replace the pending frame without blocking an in-flight SPI write."""
        if not self.enabled or self._closed or self._driver is None:
            return

        if self.settings.display_layout == "right-landscape":
            img = display_landscape.to_panel(
                img, self.settings.display_content_rotation
            )

        with self._lock:
            # If queue is full, drop oldest frame to preserve latest UI state
            if self._queue.full():
                try:
                    self._queue.get_nowait()
                    self._queue.task_done()
                    self._dropped_frames += 1
                except (queue.Empty, ValueError):
                    pass

            try:
                self._queue.put_nowait((screen_name, img))
            except queue.Full:
                pass

    def _cancel_hold_timer(self) -> None:
        if self._hold_timer is not None:
            self._hold_timer.cancel()
            self._hold_timer = None

    def _schedule_hold_timeout(self) -> None:
        """Return to Standby screen after hold_s seconds."""
        self._cancel_hold_timer()
        self._hold_timer = threading.Timer(self.hold_s, self._on_hold_timeout)
        self._hold_timer.daemon = True
        self._hold_timer.start()

    def _on_hold_timeout(self) -> None:
        with self._lock:
            if not self._closed:
                self.show_standby(
                    ip=self._cached_ip,
                    port=self._cached_port,
                    mode_name=self._cached_mode_name,
                )

    def show_standby(
        self,
        ip: str | None = None,
        port: int | None = None,
        mode_name: str | None = None,
        is_online: bool = True,
    ) -> None:
        """Display standby alignment screen."""
        self._cancel_hold_timer()
        if ip is not None:
            self._cached_ip = ip
        if port is not None:
            self._cached_port = port
        if mode_name is not None:
            self._cached_mode_name = mode_name

        img = self._renderer.render_standby(
            ip=self._cached_ip,
            port=self._cached_port,
            mode_name=self._cached_mode_name,
            is_online=is_online,
        )
        self._submit("standby", img)

    def show_capturing(self, detail: str = "EXPOSURE ACTIVE") -> None:
        """Display camera capturing screen."""
        self._cancel_hold_timer()
        img = self._renderer.render_capturing(detail=detail)
        self._submit("capturing", img)

    def show_quality(
        self,
        sharpness: float,
        min_sharpness: float,
        aruco_count: int,
        cov: float,
        max_cov: float = 0.10,
        passed: bool = True,
    ) -> None:
        """Display image quality telemetry screen."""
        self._cancel_hold_timer()
        img = self._renderer.render_quality(
            sharpness=sharpness,
            min_sharpness=min_sharpness,
            aruco_count=aruco_count,
            cov=cov,
            max_cov=max_cov,
            passed=passed,
        )
        self._submit("quality", img)

    def show_accepted(
        self,
        student_name: str,
        student_id: str | None,
        score: float,
        max_score: float,
        breakdown: str = "",
        timing_ms: float = 0.0,
    ) -> None:
        """Display scan accepted screen and schedule return to standby."""
        img = self._renderer.render_accepted(
            student_name=student_name,
            student_id=student_id,
            score=score,
            max_score=max_score,
            breakdown=breakdown,
            timing_ms=timing_ms,
        )
        self._submit("accepted", img)
        self._schedule_hold_timeout()

    def show_rejected(
        self,
        reason: str,
        detail: str | None = None,
        advice: str = "HOLD SHEET FLAT & STILL",
    ) -> None:
        """Display scan rejected screen and schedule return to standby."""
        img = self._renderer.render_rejected(
            reason=reason,
            detail=detail,
            advice=advice,
        )
        self._submit("rejected", img)
        self._schedule_hold_timeout()

    def show_gate(self, gate_state: str, message: str) -> None:
        """Display paper gate state during automatic capture."""
        self._cancel_hold_timer()
        img = self._renderer.render_gate(gate_state=gate_state, message=message)
        self._submit(f"gate_{gate_state.lower()}", img)

    def show_test_pattern(self) -> None:
        """Display hardware diagnostic test pattern and schedule return to standby."""
        img = self._renderer.render_test_pattern(
            speed_hz=self.settings.display_spi_speed_hz
        )
        self._submit("test_pattern", img)
        self._schedule_hold_timeout()

    def show_spatial_test(self, region: str) -> None:
        """Isolate screen regions to distinguish panel aliasing from layout bugs."""
        img = self._renderer.render_spatial_pattern(region)
        self._submit(f"test_{region}", img)
        self._schedule_hold_timeout()

    def snapshot(self) -> dict[str, Any]:
        """Telemetry snapshot for /health and diagnostics."""
        with self._lock:
            return {
                "enabled": self.enabled,
                "mode": self.mode,
                "current_screen": self.current_screen,
                "render_count": self._render_count,
                "last_render_ms": round(self._last_render_ms, 2),
                "is_mock": isinstance(self._driver, MockST7789Driver),
                "actual_mode": "disabled"
                if not self.enabled
                else (
                    "mock"
                    if isinstance(self._driver, MockST7789Driver)
                    else "hardware"
                    if self._driver is not None
                    else "unavailable"
                ),
                "driver_available": self._driver is not None and not self._closed,
                "init_status": self._init_status,
                "status": "closed" if self._closed else self._status,
                "last_error": self._last_error,
                "render_errors": self._render_errors,
                "pending_frames": self._queue.qsize(),
                "dropped_frames": self._dropped_frames,
                "frame_wire_ms": round(
                    240 * 240 * 16 / self.settings.display_spi_speed_hz * 1000, 2
                ),
                "spi_device": (
                    f"/dev/spidev{self.settings.display_spi_bus}."
                    f"{self.settings.display_spi_device}"
                ),
                "spi_speed_hz": self.settings.display_spi_speed_hz,
                "init_profile": self.settings.display_init_profile,
                "spi_mode": self.settings.display_spi_mode,
                "bgr": self.settings.display_bgr,
                "rotation": self.settings.display_rotation,
                "layout": self.settings.display_layout,
                "content_rotation": self.settings.display_content_rotation
                if self.settings.display_layout == "right-landscape"
                else 0,
                "logical_size": [240, 120]
                if self.settings.display_layout == "right-landscape"
                else [240, 240],
                "active_region": [120, 0, 120, 240]
                if self.settings.display_layout == "right-landscape"
                else [0, 0, 240, 240],
                "offset": [
                    self.settings.display_x_offset,
                    self.settings.display_y_offset,
                ],
                "pins": {
                    "cs": self.settings.display_cs_pin,
                    "dc": self.settings.display_dc_pin,
                    "rst": self.settings.display_rst_pin,
                },
                "chip_select_owner": "kernel",
            }

    def close(self) -> None:
        """Cleanly close worker thread and LCD driver."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._cancel_hold_timer()
            try:
                self._queue.put_nowait(None)
            except Exception:
                pass

        if hasattr(self, "_worker_thread") and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=3.0)
            if self._worker_thread.is_alive():
                with self._lock:
                    self._last_error = (
                        "Display transfer still finishing; "
                        "worker will release hardware."
                    )
                return

        self._close_driver()

    def _close_driver(self) -> None:
        if self._driver is not None:
            try:
                self._driver.close()
            except Exception as exc:
                self._last_error = str(exc)
                logger.warning("Error closing ST7789 driver: {}", exc)
            self._driver = None
