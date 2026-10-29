"""Two LEDs and a cancellable passive-buzzer chirp, with explicit mock mode."""

from __future__ import annotations

from threading import RLock, Timer
from typing import TYPE_CHECKING, Literal

from loguru import logger

from edge_node.config import Settings

if TYPE_CHECKING:
    from gpiozero import Device
    from gpiozero.pins import Factory

FeedbackState = Literal["idle", "checking", "accepted", "rejected", "error"]
SUCCESS_NOTES = (("C5", 0.08), ("E5", 0.12))


class Indicators:
    """Serialize GPIO changes and cancel stale sounds without delaying capture.

    Snapshots describe commanded outputs, not sensed LED light or audible sound.
    GPIO Zero's mock PWM pins exercise the same device API without touching GPIO.
    """

    def __init__(
        self, settings: Settings, *, pin_factory: Factory | None = None
    ) -> None:
        self.mode = settings.indicator_mode
        self._buzzer_enabled = settings.buzzer_enabled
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
        self._state = "disabled" if self.mode == "disabled" else "idle"
        self._capture_id: str | None = None
        self._detail: str | None = None
        self._tone: str | None = None
        self._success_tones_started = 0
        self._resources: list[Device | Factory] = []
        if self.mode == "disabled":
            return
        try:
            from gpiozero import LED, TonalBuzzer

            if pin_factory is None:
                if self.mode == "mock":
                    from gpiozero.pins.mock import MockFactory, MockPWMPin

                    pin_factory = MockFactory(pin_class=MockPWMPin)
                else:
                    from gpiozero.pins.lgpio import LGPIOFactory

                    pin_factory = LGPIOFactory(chip=settings.indicator_gpio_chip)
            self._resources.append(pin_factory)
            self._green = LED(settings.green_led_pin, pin_factory=pin_factory)
            self._resources.append(self._green)
            self._red = LED(settings.red_led_pin, pin_factory=pin_factory)
            self._resources.append(self._red)
            if self._buzzer_enabled:
                self._buzzer = TonalBuzzer(settings.buzzer_pin, pin_factory=pin_factory)
                self._resources.append(self._buzzer)
            self._available = True
        except Exception as exc:
            self._fail(exc)

    def _cancel_tone(self) -> None:
        self._generation += 1
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._tone = None
        if self._available and self._buzzer_enabled:
            self._buzzer.stop()

    def _close_outputs(self) -> None:
        if not self._resources:
            return
        for name in ("_green", "_red", "_buzzer"):
            device = getattr(self, name, None)
            if device is not None:
                try:
                    device.stop() if name == "_buzzer" else device.off()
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
        self._state = "unavailable"
        self._detail = str(exc)
        self._close_outputs()
        logger.error("Indicator outputs unavailable: {}", exc)

    def _play_note(self, generation: int, index: int) -> None:
        """Timer callbacks recheck generation under the lock before touching pins."""
        with self._lock:
            if (
                self._closed
                or not self._available
                or not self._buzzer_enabled
                or generation != self._generation
            ):
                return
            try:
                if index == len(SUCCESS_NOTES):
                    self._buzzer.stop()
                    self._tone = None
                    self._timer = None
                    return
                note, duration = SUCCESS_NOTES[index]
                self._buzzer.play(note)
                self._tone = note
                self._timer = Timer(duration, self._play_note, (generation, index + 1))
                self._timer.daemon = True
                self._timer.start()
            except Exception as exc:
                self._fail(exc)

    def show(self, state: FeedbackState, capture_id: str) -> None:
        with self._lock:
            if self._closed or not self._available:
                return
            try:
                self._cancel_tone()
                # Turn off the previous result before setting the next one.
                self._green.off()
                self._red.off()
                if state == "accepted":
                    self._green.on()
                elif state in ("rejected", "error"):
                    self._red.on()
                self._state = state
                self._capture_id = capture_id
                if state == "accepted" and self._buzzer_enabled:
                    self._play_note(self._generation, 0)
                    if self._available:
                        self._success_tones_started += 1
            except Exception as exc:
                self._fail(exc)

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "mode": self.mode,
                "available": self._available and not self._closed,
                "state": self._state,
                "green_on": self._available and self._state == "accepted",
                "red_on": self._available and self._state in ("rejected", "error"),
                "tone_playing": self._tone is not None,
                "buzzer_enabled": self._buzzer_enabled,
                "success_tones_started": self._success_tones_started,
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
                self._cancel_tone()
            except Exception as exc:
                logger.warning("Could not silence buzzer during shutdown: {}", exc)
            finally:
                self._available = False
                self._tone = None
                self._state = "closed"
                self._close_outputs()
