"""Validate stop-hook cleanup without ever opening hardware GPIO."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from gpiozero.pins.mock import MockFactory, MockPWMPin
from pydantic import ValidationError

from edge_node.config import Settings
from edge_node.indicators import Indicators
from edge_node.lighting import LightingController
from edge_node.reset_outputs import main


class ResetOutputTests(unittest.TestCase):
    def test_stop_hook_resets_all_outputs_without_feedback(self) -> None:
        settings = Settings(
            _env_file=None,
            green_led_pin=24,
            red_led_pin=25,
            buzzer_pin=23,
            lighting_pin=12,
        )
        factory = MockFactory(pin_class=MockPWMPin)
        used: list[MockPWMPin] = []

        def create_outputs(config: Settings) -> Indicators:
            result = Indicators(config, pin_factory=factory)
            used.extend(factory.pins.values())
            return result

        def create_lighting(config: Settings) -> LightingController:
            result = LightingController(config, pin_factory=factory)
            used.extend(factory.pins.values())
            return result

        with (
            patch("edge_node.reset_outputs.Settings", return_value=settings),
            patch(
                "edge_node.reset_outputs.reset_gpio",
                side_effect=OSError("no gpiochip"),
            ),
            patch("edge_node.reset_outputs.Indicators", side_effect=create_outputs),
            patch(
                "edge_node.reset_outputs.LightingController",
                side_effect=create_lighting,
            ),
            patch("edge_node.indicators.Timer") as timer,
        ):
            self.assertEqual(main(), 0)
            timer.assert_not_called()
        self.assertEqual(
            {pin.info.name for pin in used},
            {"GPIO12", "GPIO23", "GPIO24", "GPIO25"},
        )
        self.assertTrue(all(not pin.state for pin in used))

    def test_unavailable_gpio_returns_failure_and_still_closes_resources(self) -> None:
        with (
            patch("edge_node.reset_outputs.Indicators") as outputs,
            patch("edge_node.reset_outputs.LightingController") as lighting,
            patch(
                "edge_node.reset_outputs.reset_gpio",
                side_effect=OSError("no gpiochip"),
            ),
        ):
            outputs.return_value.snapshot.return_value = {"available": False}
            lighting.return_value.snapshot.return_value = {"available": True}
            with patch(
                "edge_node.reset_outputs.Settings",
                return_value=Settings(_env_file=None),
            ):
                self.assertEqual(main(), 1)
            outputs.return_value.close.assert_called_once()
            lighting.return_value.close.assert_called_once()

    def test_invalid_configuration_cannot_open_any_gpio(self) -> None:
        try:
            Settings(_env_file=None, buzzer_pin=1)
        except ValidationError as exc:
            invalid = exc
        with (
            patch("edge_node.reset_outputs.Settings", side_effect=invalid),
            patch("edge_node.reset_outputs.Indicators") as outputs,
        ):
            self.assertEqual(main(), 1)
            outputs.assert_not_called()

    def test_native_stop_leaves_all_peripheral_pins_pulled_down(
        self,
    ) -> None:
        native = SimpleNamespace(
            SET_PULL_DOWN=64,
            gpiochip_open=Mock(return_value=7),
            gpio_claim_output=Mock(),
            gpio_free=Mock(),
            gpio_claim_input=Mock(),
            gpiochip_close=Mock(),
        )
        settings = Settings(
            _env_file=None,
            green_led_pin=24,
            red_led_pin=25,
            buzzer_pin=23,
            lighting_pin=12,
        )
        with (
            patch.dict(sys.modules, {"lgpio": native}),
            patch("edge_node.reset_outputs.Settings", return_value=settings),
        ):
            self.assertEqual(main(), 0)
        self.assertEqual(
            native.gpio_claim_output.call_args_list,
            [call(7, 24, 0), call(7, 25, 0), call(7, 23, 0), call(7, 12, 0)],
        )
        self.assertEqual(
            native.gpio_claim_input.call_args_list,
            [call(7, 24, 64), call(7, 25, 64), call(7, 23, 64), call(7, 12, 64)],
        )
        native.gpiochip_close.assert_called_once_with(7)

    def test_native_stop_closes_the_chip_when_a_pin_cannot_be_claimed(self) -> None:
        native = SimpleNamespace(
            SET_PULL_DOWN=64,
            gpiochip_open=Mock(return_value=7),
            gpio_claim_output=Mock(side_effect=OSError("line in use")),
            gpiochip_close=Mock(),
        )
        with (
            patch.dict(sys.modules, {"lgpio": native}),
            patch(
                "edge_node.reset_outputs.Settings",
                return_value=Settings(_env_file=None),
            ),
            patch("edge_node.reset_outputs.Indicators") as outputs,
            patch("edge_node.reset_outputs.LightingController") as lighting,
        ):
            outputs.return_value.snapshot.return_value = {"available": True}
            lighting.return_value.snapshot.return_value = {"available": True}
            self.assertEqual(main(), 0)
        native.gpiochip_close.assert_called_once_with(7)

    def test_native_stop_resets_hardware_display_pins(self) -> None:
        native = SimpleNamespace(
            SET_BIAS_PULL_DOWN=64,
            gpiochip_open=Mock(return_value=7),
            gpio_claim_output=Mock(),
            gpio_free=Mock(),
            gpio_claim_input=Mock(),
            gpiochip_close=Mock(),
        )
        settings = Settings(
            _env_file=None,
            display_mode="hardware",
            green_led_pin=24,
            red_led_pin=25,
            buzzer_pin=23,
            lighting_pin=12,
            display_dc_pin=27,
            display_rst_pin=17,
            display_cs_pin=8,
        )
        with (
            patch.dict(sys.modules, {"lgpio": native}),
            patch("edge_node.reset_outputs.Settings", return_value=settings),
        ):
            self.assertEqual(main(), 0)
        expected = [
            call(7, 24, 0),
            call(7, 25, 0),
            call(7, 23, 0),
            call(7, 12, 0),
            call(7, 27, 0),
            call(7, 17, 0),
        ]
        self.assertEqual(native.gpio_claim_output.call_args_list, expected)
        native.gpiochip_close.assert_called_once_with(7)


if __name__ == "__main__":
    unittest.main()
