"""Pre-capture scan box illumination controller on BCM12 with mock and GPIO modes."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from threading import RLock, Timer
from typing import TYPE_CHECKING, Any

from loguru import logger

from edge_node.config import Settings

if TYPE_CHECKING:
    from gpiozero import Device
    from gpiozero.pins import Factory


class LightingController:
    """Manage the scan box LED strip switch without leaving it energized on exit."""

    def __init__(
        self,
        settings: Settings,
        *,
        pin_factory: Factory | None = None,
        enabled: bool = True,
    ) -> None:
        self._pin = settings.lighting_pin
        self._warmup_ms = settings.lighting_warmup_ms
        self._lock = RLock()
        self._timer: Timer | None = None
        self._generation = 0
        self._closed = False
        self._available = False
        self._on = False
        self._detail: str | None = None
        self._output: Any = None
        self._resources: list[Device | Factory] = []
        self.mode = "disabled" if not enabled else "mock"
        if not enabled:
            return
        try:
            from gpiozero import DigitalOutputDevice

            if pin_factory is not None:
                self.mode = (
                    "mock"
                    if pin_factory.__class__.__name__.startswith("Mock")
                    else "gpio"
                )
            else:
                try:
                    from gpiozero.pins.lgpio import LGPIOFactory

                    pin_factory = LGPIOFactory(chip=settings.indicator_gpio_chip)
                    self.mode = "gpio"
                except Exception:
                    from gpiozero.pins.mock import MockFactory, MockPWMPin

                    pin_factory = MockFactory(pin_class=MockPWMPin)
                    self.mode = "mock"
            self._resources.append(pin_factory)
            self._output = DigitalOutputDevice(
                self._pin, initial_value=False, pin_factory=pin_factory
            )
            self._resources.append(self._output)
            self._available = True
        except Exception as exc:
            self._fail(exc)

    def _fail(self, exc: Exception) -> None:
        self._available = False
        self._on = False
        self._detail = str(exc)
        logger.error("Scan box lighting unavailable: {}", exc)
        self._release_resources()

    def _release_resources(self) -> None:
        for resource in reversed(self._resources):
            try:
                resource.close()
            except Exception as exc:
                logger.warning("Lighting cleanup failed: {}", exc)
        self._resources.clear()
        self._output = None

    def _cancel_timer(self) -> None:
        self._generation += 1
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def turn_on(self) -> bool:
        """Energize the LED strip if available. Returns True if turned on."""
        with self._lock:
            self._cancel_timer()
            if self._closed or self.mode == "disabled" or not self._available:
                return False
            try:
                self._output.on()
                self._on = True
                return True
            except Exception as exc:
                self._fail(exc)
                return False

    def turn_off(self) -> None:
        """Turn off the LED strip safely."""
        with self._lock:
            self._cancel_timer()
            if self._closed or self.mode == "disabled" or not self._available:
                self._on = False
                return
            try:
                self._output.off()
                self._on = False
            except Exception as exc:
                self._fail(exc)

    def pulse(self, duration_s: float = 0.5) -> bool:
        """Turn on the LED strip briefly and turn it off automatically."""
        with self._lock:
            if not self.turn_on():
                return False
            gen = self._generation
            timer = Timer(duration_s, self._on_pulse_timeout, args=(gen,))
            timer.daemon = True
            self._timer = timer
            timer.start()
            return True

    def _on_pulse_timeout(self, generation: int) -> None:
        with self._lock:
            if self._closed or generation != self._generation:
                return
            self._timer = None
            if self._available and self._output is not None:
                try:
                    self._output.off()
                    self._on = False
                except Exception as exc:
                    self._fail(exc)

    @contextmanager
    def illuminate(self) -> Iterator[bool]:
        """Turn on illumination, wait warmup_ms, and always turn off on exit."""
        lit = self.turn_on()
        try:
            if lit and self._warmup_ms > 0:
                time.sleep(self._warmup_ms / 1000.0)
            yield lit
        finally:
            if lit:
                self.turn_off()

    def snapshot(self) -> dict[str, Any]:
        """Return current illumination state for telemetry and dashboard UI."""
        with self._lock:
            return {
                "mode": self.mode,
                "available": self._available,
                "on": self._on,
                "pin_bcm": self._pin,
                "warmup_ms": self._warmup_ms,
                "detail": self._detail,
            }

    def close(self) -> None:
        """Ensure the LED strip is off and release GPIO resources."""
        with self._lock:
            if self._closed:
                return
            self._cancel_timer()
            if self._available and self._output is not None:
                try:
                    self._output.off()
                except Exception as exc:
                    logger.warning("Lighting shutdown failed: {}", exc)
            self._on = False
            self._available = False
            self._closed = True
            self._release_resources()
