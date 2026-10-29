"""Exercise GPIO Zero mock PWM pins; no hardware is opened by these tests."""

import unittest
from builtins import __import__ as original_import
from collections.abc import Callable
from unittest.mock import patch

from gpiozero.pins.mock import MockFactory, MockPWMPin
from pydantic import ValidationError

from edge_node.config import Settings
from edge_node.indicators import Indicators


class ManualTimer:
    """Drive elapsed-note callbacks deterministically, including cancelled ones."""

    def __init__(
        self,
        interval: float,
        function: Callable[[int, int], None],
        args: tuple[int, int],
    ) -> None:
        self.interval = interval
        self.function = function
        self.args = args
        self.daemon = False
        self.cancelled = False

    def start(self) -> None:
        pass

    def cancel(self) -> None:
        self.cancelled = True

    def fire(self) -> None:
        self.function(*self.args)


class IndicatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.factory = MockFactory(pin_class=MockPWMPin)
        self.timers: list[ManualTimer] = []

        def timer(
            interval: float, function: Callable[[int, int], None], args: tuple[int, int]
        ) -> ManualTimer:
            result = ManualTimer(interval, function, args)
            self.timers.append(result)
            return result

        self.enterContext(patch("edge_node.indicators.Timer", side_effect=timer))
        self.indicators = Indicators(
            Settings(_env_file=None, indicator_mode="mock"), pin_factory=self.factory
        )
        self.addCleanup(self.indicators.close)
        self.green, self.red, self.buzzer = (
            self.factory.pin(pin) for pin in (17, 27, 18)
        )

    def test_idle_outputs_are_all_off(self) -> None:
        self.assertEqual(self.indicators.snapshot()["state"], "idle")
        self.assertFalse(self.green.state)
        self.assertFalse(self.red.state)
        self.assertFalse(self.buzzer.state)
        self.assertEqual(self.timers, [])

    def test_success_plays_two_rising_notes_then_stops_with_green_latched(self) -> None:
        self.indicators.show("accepted", "scan-1")
        self.assertTrue(self.green.state)
        self.assertFalse(self.red.state)
        self.assertAlmostEqual(self.buzzer.frequency, 523.25, places=1)
        self.assertEqual(self.buzzer.state, 0.5)
        self.assertTrue(self.timers[-1].daemon)
        self.timers[-1].fire()
        self.assertAlmostEqual(self.buzzer.frequency, 659.26, places=1)
        self.timers[-1].fire()
        self.assertEqual(self.buzzer.state, 0)
        self.assertTrue(self.green.state)
        self.assertFalse(self.indicators.snapshot()["tone_playing"])
        self.assertEqual(self.indicators.snapshot()["success_tones_started"], 1)

    def test_rejection_cancels_tone_and_stale_callbacks_cannot_restore_it(self) -> None:
        self.indicators.show("accepted", "old")
        old_timer = self.timers[-1]
        self.indicators.show("rejected", "new")
        self.assertTrue(old_timer.cancelled)
        self.assertFalse(self.green.state)
        self.assertTrue(self.red.state)
        self.assertEqual(self.buzzer.state, 0)
        old_timer.fire()
        self.assertEqual(self.buzzer.state, 0)
        self.assertEqual(self.indicators.snapshot()["capture_id"], "new")
        self.assertEqual(len(self.timers), 1)

    def test_old_timer_cannot_stop_or_change_a_new_success_tone(self) -> None:
        self.indicators.show("accepted", "first")
        old_timer = self.timers[-1]
        self.indicators.show("accepted", "second")
        self.assertEqual(self.indicators.snapshot()["success_tones_started"], 2)
        old_timer.fire()
        self.assertAlmostEqual(self.buzzer.frequency, 523.25, places=1)
        self.assertEqual(self.buzzer.state, 0.5)
        self.assertEqual(self.indicators.snapshot()["capture_id"], "second")

    def test_checking_clears_previous_result_and_error_is_silent_red(self) -> None:
        self.indicators.show("accepted", "old")
        self.indicators.show("checking", "new")
        self.assertFalse(self.green.state)
        self.assertFalse(self.red.state)
        self.assertEqual(self.buzzer.state, 0)
        self.indicators.show("error", "new")
        self.assertFalse(self.green.state)
        self.assertTrue(self.red.state)
        self.assertEqual(self.buzzer.state, 0)

    def test_shutdown_turns_outputs_off_and_stale_timer_is_harmless(self) -> None:
        self.indicators.show("accepted", "scan")
        timer = self.timers[-1]
        self.indicators.close()
        timer.fire()
        self.indicators.close()  # Closing twice is harmless.
        self.assertFalse(self.green.state)
        self.assertFalse(self.red.state)
        self.assertEqual(self.buzzer.state, 0)
        self.assertFalse(self.indicators.snapshot()["available"])
        self.assertEqual(self.indicators.snapshot()["state"], "closed")

    def test_gpio_failure_is_reported_and_outputs_are_released(self) -> None:
        with patch.object(
            self.indicators._buzzer, "play", side_effect=OSError("lost GPIO")
        ):
            self.indicators.show("accepted", "scan")
        self.assertFalse(self.indicators.snapshot()["available"])
        self.assertEqual(self.indicators.snapshot()["state"], "unavailable")
        self.assertIn("lost GPIO", self.indicators.snapshot()["detail"])
        self.assertFalse(self.green.state)
        self.assertFalse(self.red.state)
        self.assertEqual(self.buzzer.state, 0)
        self.assertEqual(self.timers, [])

    def test_disabled_mode_never_opens_a_pin_factory(self) -> None:
        def guarded_import(name: str, *args, **kwargs):
            if name == "lgpio" or name.startswith("gpiozero"):
                raise AssertionError("Disabled mode must not import GPIO drivers")
            return original_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=guarded_import):
            disabled = Indicators(Settings(_env_file=None, indicator_mode="disabled"))
            disabled.show("accepted", "scan")
            disabled.close()

    def test_invalid_modes_and_duplicate_or_reserved_pins_are_rejected(self) -> None:
        for values in (
            {"indicator_mode": "auto"},
            {"green_led_pin": 27},
            {"buzzer_pin": 1},
            {"red_led_pin": 40},
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                Settings(_env_file=None, **values)

    def test_disabled_buzzer_is_never_constructed_or_claimed_with_custom_led_pins(
        self,
    ) -> None:
        factory = MockFactory(pin_class=MockPWMPin)
        settings = Settings(
            _env_file=None,
            indicator_mode="mock",
            green_led_pin=24,
            red_led_pin=25,
            buzzer_pin=23,
            buzzer_enabled=False,
        )
        with patch("gpiozero.TonalBuzzer") as buzzer_constructor:
            outputs = Indicators(settings, pin_factory=factory)
            self.addCleanup(outputs.close)
            self.assertTrue(outputs.snapshot()["available"])
            outputs.show("accepted", "good")
            self.assertTrue(factory.pin(24).state)
            self.assertFalse(factory.pin(25).state)
            self.assertFalse(outputs.snapshot()["buzzer_enabled"])
            self.assertFalse(outputs.snapshot()["tone_playing"])
            self.assertEqual(outputs.snapshot()["success_tones_started"], 0)
            outputs.show("rejected", "bad")
            self.assertFalse(factory.pin(24).state)
            self.assertTrue(factory.pin(25).state)
            self.assertEqual({pin.number for pin in factory.pins.values()}, {24, 25})
            outputs.close()
            buzzer_constructor.assert_not_called()


if __name__ == "__main__":
    unittest.main()
