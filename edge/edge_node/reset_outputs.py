"""systemd stop hook: put configured outputs off after graceful or abrupt exit."""

import sys

from loguru import logger
from pydantic import ValidationError

from edge_node.config import Settings
from edge_node.indicators import Indicators
from edge_node.lighting import LightingController


def reset_gpio(settings: Settings) -> None:
    """Drive low, then retain pull-down bias after releasing native GPIO lines."""
    import lgpio

    pins = [
        settings.green_led_pin,
        settings.red_led_pin,
        settings.buzzer_pin,
        settings.lighting_pin,
    ]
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
    try:
        reset_gpio(settings)
        logger.info("Configured outputs reset low with pull-down bias")
        return 0
    except Exception as exc:
        logger.debug("Native GPIO reset skipped or unavailable: {}", exc)

    outputs = Indicators(settings)
    lighting = LightingController(settings)
    try:
        ready = outputs.snapshot()["available"] and lighting.snapshot()["available"]
        if not ready:
            logger.error(
                "Configured outputs could not be reset: indicators={} lighting={}",
                outputs.snapshot(),
                lighting.snapshot(),
            )
            return 1
        # Constructors initialize low/silent. Never trigger a feedback pattern.
        logger.info("Reset configured outputs (LEDs, buzzer, lighting)")
        return 0
    finally:
        lighting.close()
        outputs.close()


if __name__ == "__main__":
    raise SystemExit(main())
