"""Brief synchronized LED/buzzer feedback with explicit mock and hardware modes."""

from __future__ import annotations

from threading import RLock, Timer
from typing import TYPE_CHECKING, Literal

from loguru import logger

from edge_node.config import Settings

if TYPE_CHECKING:
    from gpiozero import Device
    from gpiozero.pins import Factory

FeedbackState = Literal["idle", "checking", "accepted", "rejected", "error"]
# LED and buzzer share the same phase clock. Both go off when the pattern ends.
FEEDBACK_PATTERNS: dict[FeedbackState, tuple[tuple[bool, float], ...]] = {
    "accepted": ((True, 0.25),),
    "rejected": ((True, 0.12), (False, 0.08), (True, 0.12)),
    "error": (
        (True, 0.08),
        (False, 0.06),
        (True, 0.08),
        (False, 0.06),
        (True, 0.08),
    ),
}
PASSIVE_TONES: dict[FeedbackState, str] = {
    "accepted": "C5",
    "rejected": "G4",
    "error": "E4",
}


class Indicators:
    """Cancel old pulses without delaying captures; retain the last result in JSON.

    Snapshots describe commanded outputs, not sensed light or audible sound.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        pin_factory: Factory | None = None,
        enabled: bool = True,
    ) -> None:
        self._buzzer_type = settings.buzzer_type
        self._pins = {
            "green_led": settings.green_led_pin,
            "red_led": settings.red_led_pin,
            "buzzer": settings.buzzer_pin,
        }
        self._lock = RLock()
        self._timer: Timer | None = None
        self._generation = 0
        self._closed = False
        self._available = False
        self._state = "idle" if enabled else "disabled"
        self._capture_id: str | None = None
        self._detail: str | None = None
        self._tone: str | None = None
        self._pulse_on = False
        self._feedback_active = False
        self._success_tones_started = 0
        self._failure_tones_started = 0
        self._resources: list[Device | Factory] = []
        self.mode = "disabled" if not enabled else "mock"
        if not enabled:
            return
        try:
            from gpiozero import LED, Buzzer, TonalBuzzer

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
            self._green = LED(settings.green_led_pin, pin_factory=pin_factory)
            self._resources.append(self._green)
            self._red = LED(settings.red_led_pin, pin_factory=pin_factory)
            self._resources.append(self._red)
            device = Buzzer if self._buzzer_type == "active" else TonalBuzzer
            self._buzzer = device(settings.buzzer_pin, pin_factory=pin_factory)
            self._resources.append(self._buzzer)
            self._available = True
        except Exception as exc:
            self._fail(exc)

    def _stop_buzzer(self) -> None:
        if self._buzzer_type == "active":
            self._buzzer.off()
        else:
            self._buzzer.stop()
        self._tone = None

    def _all_off(self) -> None:
        self._pulse_on = False
        self._green.off()
        self._red.off()
        self._stop_buzzer()

    def _cancel_feedback(self) -> None:
        self._generation += 1
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._feedback_active = False
        self._pulse_on = False
        self._tone = None
        if self._available:
            self._all_off()

    def _close_outputs(self) -> None:
        if not self._resources:
            return
        for name in ("_green", "_red", "_buzzer"):
            device = getattr(self, name, None)
            if device is not None:
                try:
                    if name == "_buzzer" and self._buzzer_type == "passive":
                        device.stop()
                    else:
                        device.off()
                except Exception as exc:
                    logger.warning("Could not turn off indicator {}: {}", name, exc)
        for resource in reversed(self._resources):
            try:
                resource.close()
            except Exception as exc:
                logger.warning("Could not release an indicator resource: {}", exc)
        self._resources.clear()

    def _fail(self, exc: Exception) -> None:
        self._generation += 1
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._available = False
        self._tone = None
        self._pulse_on = False
        self._feedback_active = False
        self._state = "unavailable"
        self._detail = str(exc)
        self._close_outputs()
        logger.error("Indicator outputs unavailable: {}", exc)

    def _advance(self, generation: int, index: int) -> None:
        """Callbacks recheck generation under the lock before changing outputs."""
        with self._lock:
            if self._closed or not self._available or generation != self._generation:
                return
            try:
                pattern = FEEDBACK_PATTERNS[self._state]
                self._all_off()
                if index == len(pattern):
                    self._feedback_active = False
                    self._timer = None
                    return
                on, duration = pattern[index]
                self._pulse_on = on
                self._feedback_active = True
                if on:
                    led = self._green if self._state == "accepted" else self._red
                    led.on()
                    if self._buzzer_type == "active":
                        self._buzzer.on()
                        self._tone = "beep"
                    else:
                        self._tone = PASSIVE_TONES[self._state]
                        self._buzzer.play(self._tone)
                self._timer = Timer(duration, self._advance, (generation, index + 1))
                self._timer.daemon = True
                self._timer.start()
            except Exception as exc:
                self._fail(exc)

    def show(self, state: FeedbackState, capture_id: str) -> None:
        with self._lock:
            if self._closed or not self._available:
                return
            try:
                self._cancel_feedback()
                self._state = state
                self._capture_id = capture_id
                if state in ("accepted", "rejected", "error"):
                    self._advance(self._generation, 0)
                    if self._available:
                        if state == "accepted":
                            self._success_tones_started += 1
                        else:
                            self._failure_tones_started += 1
            except Exception as exc:
                self._fail(exc)

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "mode": self.mode,
                "available": self._available and not self._closed,
                "state": self._state,
                "feedback_active": self._feedback_active,
                "green_on": self._available
                and self._pulse_on
                and self._state == "accepted",
                "red_on": self._available
                and self._pulse_on
                and self._state in ("rejected", "error"),
                "tone_playing": self._tone is not None,
                "buzzer_type": self._buzzer_type,
                "success_tones_started": self._success_tones_started,
                "failure_tones_started": self._failure_tones_started,
                "capture_id": self._capture_id,
                "pins_bcm": self._pins.copy(),
                "detail": self._detail,
            }

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._cancel_feedback()
            except Exception as exc:
                logger.warning("Could not stop feedback during shutdown: {}", exc)
            finally:
                self._available = False
                self._tone = None
                self._pulse_on = False
                self._feedback_active = False
                self._state = "closed"
                self._close_outputs()
