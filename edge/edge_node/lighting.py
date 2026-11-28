"""Pre-capture scan box illumination controller on BCM12 with mock and GPIO modes."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from threading import RLock, Timer
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from loguru import logger

from edge_node.config import Settings

if TYPE_CHECKING:
    from gpiozero import Device
    from gpiozero.pins import Factory


class LightingController:
    """Manage the scan box illumination switch with concurrent named holds."""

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
        self._holders: set[str] = set()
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
        self._holders.clear()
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

    def _sync_output_locked(self) -> bool:
        if self._closed or self.mode == "disabled" or not self._available:
            self._on = False
            return False
        desired = bool(self._holders)
        if desired == self._on:
            return self._on
        try:
            if desired:
                self._output.on()
            else:
                self._output.off()
            self._on = desired
            return self._on
        except Exception as exc:
            self._fail(exc)
            return False

    def hold(self, owner: str) -> bool:
        """Keep scan box lighting energized for the named owner."""
        with self._lock:
            if self._closed or self.mode == "disabled" or not self._available:
                return False
            self._holders.add(owner)
            return self._sync_output_locked()

    def release(self, owner: str) -> None:
        """Release a named lighting hold and switch off when no holders remain."""
        with self._lock:
            if owner == "pulse":
                self._cancel_timer()
            self._holders.discard(owner)
            self._sync_output_locked()

    @contextmanager
    def hold_context(self, owner: str, *, warmup: bool = False) -> Iterator[bool]:
        """Hold lighting on for a scoped block, releasing cleanly on exit."""
        with self._lock:
            was_on = self._on
            lit = self.hold(owner)
        try:
            if lit and warmup and not was_on and self._warmup_ms > 0:
                time.sleep(self._warmup_ms / 1000.0)
            yield lit
        finally:
            if lit:
                self.release(owner)

    def turn_on(self) -> bool:
        """Energize scan box lighting manually. Returns True if turned on."""
        with self._lock:
            self._cancel_timer()
            self._holders.discard("pulse")
            if self._closed or self.mode == "disabled" or not self._available:
                return False
            self._holders.add("manual")
            return self._sync_output_locked()

    def turn_off(self, *, force: bool = False) -> None:
        """Release manual lighting hold (or clear all holds when force=True)."""
        with self._lock:
            self._cancel_timer()
            if force:
                self._holders.clear()
            else:
                self._holders.discard("manual")
                self._holders.discard("pulse")
            self._sync_output_locked()

    def pulse(self, duration_s: float = 0.5) -> bool:
        """Turn on lighting briefly and turn it off automatically."""
        with self._lock:
            self._cancel_timer()
            self._holders.discard("manual")
            if self._closed or self.mode == "disabled" or not self._available:
                return False
            self._holders.add("pulse")
            if not self._sync_output_locked():
                self._holders.discard("pulse")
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
            self._holders.discard("pulse")
            self._sync_output_locked()

    @contextmanager
    def illuminate(self) -> Iterator[bool]:
        """Ensure lighting is on during capture without clobbering steady holds."""
        with self.hold_context(f"capture:{uuid4().hex[:8]}", warmup=True) as lit:
            yield lit

    def snapshot(self) -> dict[str, Any]:
        """Return current illumination state for telemetry and dashboard UI."""
        with self._lock:
            return {
                "mode": self.mode,
                "available": self._available,
                "on": self._on,
                "pin_bcm": self._pin,
                "warmup_ms": self._warmup_ms,
                "holders": sorted(self._holders),
                "detail": self._detail,
            }

    def close(self) -> None:
        """Ensure the lighting is off and release GPIO resources."""
        with self._lock:
            if self._closed:
                return
            self._cancel_timer()
            self._holders.clear()
            if self._available and self._output is not None:
                try:
                    self._output.off()
                except Exception as exc:
                    logger.warning("Lighting shutdown failed: {}", exc)
            self._on = False
            self._available = False
            self._closed = True
            self._release_resources()
