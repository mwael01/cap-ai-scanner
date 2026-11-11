"""systemd stop hook: put configured outputs off after graceful or abrupt exit."""

import sys

from loguru import logger
from pydantic import ValidationError

from edge_node.config import Settings
from edge_node.indicators import Indicators


def reset_gpio(settings: Settings) -> None:
    """Drive low, then retain pull-down bias after releasing native GPIO lines."""
    import lgpio

    pins = []
    if settings.indicator_mode == "gpio":
        pins.extend([settings.green_led_pin, settings.red_led_pin])
        if settings.buzzer_enabled:
            pins.append(settings.buzzer_pin)
    if settings.display_enabled and settings.display_mode == "hardware":
        pins.extend(
            [
                settings.display_dc_pin,
                settings.display_rst_pin,
            ]
        )
    pull_down = getattr(lgpio, "SET_PULL_DOWN", None)
    if pull_down is None:
        pull_down = lgpio.SET_BIAS_PULL_DOWN
    handle = lgpio.gpiochip_open(settings.indicator_gpio_chip)
    try:
        for pin in pins:
            lgpio.gpio_claim_output(handle, pin, 0)
            lgpio.gpio_free(handle, pin)
            lgpio.gpio_claim_input(handle, pin, pull_down)
    finally:
        lgpio.gpiochip_close(handle)


def main() -> int:
    logger.remove()
    logger.add(sys.stderr, serialize=True, diagnose=False, backtrace=False)
    try:
        settings = Settings()
    except ValidationError as exc:
        logger.error("Cannot reset outputs with invalid configuration: {}", exc)
        return 1
    if settings.indicator_mode == "gpio" or (
        settings.display_enabled and settings.display_mode == "hardware"
    ):
        try:
            reset_gpio(settings)
        except Exception as exc:
            logger.error("Could not reset native GPIO: {}", exc)
            return 1
        logger.info("Configured outputs reset low with pull-down bias")
        if settings.indicator_mode == "gpio":
            return 0
    outputs = Indicators(settings)
    try:
        ready = settings.indicator_mode == "disabled" or outputs.snapshot()["available"]
        if not ready:
            logger.error(
                "Configured outputs could not be reset: {}", outputs.snapshot()
            )
            return 1
        # Constructors initialize low/silent. Never trigger a feedback pattern.
        logger.info(
            "Reset configured outputs; buzzer enabled={}", settings.buzzer_enabled
        )
        return 0
    finally:
        outputs.close()


if __name__ == "__main__":
    raise SystemExit(main())
