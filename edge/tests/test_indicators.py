"""Exercise synchronized feedback on mock GPIO pins; never open real hardware."""

import unittest
from builtins import __import__ as original_import
from collections.abc import Callable
from unittest.mock import patch

from gpiozero.pins.mock import MockFactory, MockPWMPin
from pydantic import ValidationError

from edge_node.config import Settings
from edge_node.indicators import Indicators


class ManualTimer:
    """Drive phase callbacks deterministically, including cancelled callbacks."""

    def __init__(
        self,
        interval: float,
        function: Callable[[int, int], None],
        args: tuple[int, int],
    ) -> None:
        self.interval, self.function, self.args = interval, function, args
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

    def assert_outputs(self, green: bool, red: bool, buzzer: bool) -> None:
        self.assertEqual(bool(self.green.state), green)
        self.assertEqual(bool(self.red.state), red)
        self.assertEqual(bool(self.buzzer.state), buzzer)
        status = self.indicators.snapshot()
        self.assertEqual(status["green_on"], green)
        self.assertEqual(status["red_on"], red)
        self.assertEqual(status["tone_playing"], buzzer)

    def test_idle_outputs_are_all_off(self) -> None:
        self.assertEqual(self.indicators.snapshot()["state"], "idle")
        self.assert_outputs(False, False, False)
        self.assertEqual(self.timers, [])

    def test_success_flashes_green_and_beeps_together_then_all_off(self) -> None:
        self.indicators.show("accepted", "scan-1")
        self.assert_outputs(True, False, True)
        self.assertIsNone(
            self.buzzer.frequency
        )  # Active buzzer: steady voltage, no PWM.
        self.assertTrue(self.timers[-1].daemon)
        self.assertEqual(self.timers[-1].interval, 0.25)
        self.timers[-1].fire()
        self.assert_outputs(False, False, False)
        status = self.indicators.snapshot()
        self.assertFalse(status["feedback_active"])
        self.assertEqual(status["state"], "accepted")
        self.assertEqual(status["capture_id"], "scan-1")
        self.assertEqual(status["success_tones_started"], 1)
        self.assertEqual(status["failure_tones_started"], 0)

    def test_failure_has_two_synchronized_red_beeps_with_a_silent_gap(self) -> None:
        self.indicators.show("rejected", "scan-2")
        self.assert_outputs(False, True, True)
        self.assertEqual(self.timers[-1].interval, 0.15)
        self.timers[-1].fire()
        self.assert_outputs(False, False, False)
        self.assertTrue(self.indicators.snapshot()["feedback_active"])
        self.assertEqual(self.timers[-1].interval, 0.12)
        self.timers[-1].fire()
        self.assert_outputs(False, True, True)
        self.timers[-1].fire()
        self.assert_outputs(False, False, False)
        status = self.indicators.snapshot()
        self.assertFalse(status["feedback_active"])
        self.assertEqual(status["state"], "rejected")
        self.assertEqual(status["success_tones_started"], 0)
        self.assertEqual(status["failure_tones_started"], 1)

    def test_new_result_cancels_the_previous_pattern_and_ignores_old_callbacks(
        self,
    ) -> None:
        self.indicators.show("accepted", "old")
        old_timer = self.timers[-1]
        self.indicators.show("rejected", "new")
        self.assertTrue(old_timer.cancelled)
        self.assert_outputs(False, True, True)
        old_timer.fire()
        self.assert_outputs(False, True, True)
        self.assertEqual(self.indicators.snapshot()["capture_id"], "new")
        self.assertEqual(len(self.timers), 2)

    def test_old_failure_timer_cannot_restore_red_during_a_new_success(self) -> None:
        self.indicators.show("rejected", "first")
        old_timer = self.timers[-1]
        self.indicators.show("accepted", "second")
        old_timer.fire()
        self.assert_outputs(True, False, True)
        self.assertEqual(self.indicators.snapshot()["capture_id"], "second")

    def test_checking_clears_feedback_and_capture_error_uses_failure_pattern(
        self,
    ) -> None:
        self.indicators.show("accepted", "old")
        old_timer = self.timers[-1]
        self.indicators.show("checking", "new")
        self.assert_outputs(False, False, False)
        old_timer.fire()
        self.assert_outputs(False, False, False)
        self.indicators.show("error", "new")
        self.assert_outputs(False, True, True)
        for _ in range(3):
            self.timers[-1].fire()
        self.assert_outputs(False, False, False)

    def test_shutdown_turns_outputs_off_and_stale_timer_is_harmless(self) -> None:
        self.indicators.show("accepted", "scan")
        timer = self.timers[-1]
        self.indicators.close()
        timer.fire()
        self.indicators.close()
        self.assert_outputs(False, False, False)
        self.assertFalse(self.indicators.snapshot()["available"])
        self.assertEqual(self.indicators.snapshot()["state"], "closed")

    def test_gpio_failure_is_reported_and_outputs_are_released(self) -> None:
        with patch.object(
            self.indicators._buzzer, "on", side_effect=OSError("lost GPIO")
        ):
            self.indicators.show("accepted", "scan")
        self.assertFalse(self.indicators.snapshot()["available"])
        self.assertEqual(self.indicators.snapshot()["state"], "unavailable")
        self.assertIn("lost GPIO", self.indicators.snapshot()["detail"])
        self.assert_outputs(False, False, False)
        self.assertEqual(self.timers, [])

    def test_callback_failure_turns_everything_off(self) -> None:
        self.indicators.show("rejected", "scan")
        self.timers[-1].fire()  # Silent gap before the second red/beep pulse.
        with patch.object(self.indicators._red, "on", side_effect=OSError("pin lost")):
            self.timers[-1].fire()
        self.assertFalse(self.indicators.snapshot()["available"])
        self.assert_outputs(False, False, False)

    def test_disabled_mode_never_imports_gpio_drivers(self) -> None:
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
            {"buzzer_type": "auto"},
            {"green_led_pin": 27},
            {"buzzer_pin": 1},
            {"red_led_pin": 40},
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                Settings(_env_file=None, **values)

    def test_led_only_patterns_end_without_constructing_or_claiming_a_buzzer(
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
        with (
            patch("gpiozero.Buzzer") as active,
            patch("gpiozero.TonalBuzzer") as passive,
        ):
            outputs = Indicators(settings, pin_factory=factory)
            self.addCleanup(outputs.close)
            for state, phases in (("accepted", 1), ("rejected", 3)):
                outputs.show(state, state)
                self.assertTrue(outputs.snapshot()["feedback_active"])
                self.assertFalse(outputs.snapshot()["tone_playing"])
                for _ in range(phases):
                    self.timers[-1].fire()
                self.assertFalse(factory.pin(24).state)
                self.assertFalse(factory.pin(25).state)
                self.assertFalse(outputs.snapshot()["feedback_active"])
            self.assertEqual({pin.number for pin in factory.pins.values()}, {24, 25})
            self.assertEqual(outputs.snapshot()["success_tones_started"], 0)
            self.assertEqual(outputs.snapshot()["failure_tones_started"], 0)
            outputs.close()
            active.assert_not_called()
            passive.assert_not_called()

    def test_passive_option_uses_pwm_and_also_turns_off_with_the_led(self) -> None:
        factory = MockFactory(pin_class=MockPWMPin)
        outputs = Indicators(
            Settings(_env_file=None, indicator_mode="mock", buzzer_type="passive"),
            pin_factory=factory,
        )
        self.addCleanup(outputs.close)
        outputs.show("accepted", "good")
        self.assertAlmostEqual(factory.pin(18).frequency, 523.25, places=1)
        self.assertEqual(factory.pin(18).state, 0.5)
        self.timers[-1].fire()
        self.assertFalse(factory.pin(17).state)
        self.assertFalse(factory.pin(18).state)
        outputs.show("rejected", "bad")
        self.assertAlmostEqual(factory.pin(18).frequency, 392.0, places=1)


if __name__ == "__main__":
    unittest.main()
