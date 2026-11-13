"""Unified CLI self-test for edge peripherals (buzzer, LEDs, BCM12 light, ST7789)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

from edge_node.config import Settings
from edge_node.display import DisplayManager
from edge_node.indicators import Indicators
from edge_node.lighting import LightingController


def run_peripherals_test(
    settings: Settings, *, pulse_s: float = 0.35
) -> dict[str, Any]:
    """Exercise configured indicators, lighting, and ST7789 display."""
    indicators = Indicators(settings)
    lighting = LightingController(settings)
    display = DisplayManager(settings)
    try:
        if settings.display_enabled and settings.display_mode != "disabled":
            display.show_test_pattern()
            time.sleep(0.25)
            display.show_accepted(
                student_name="PERIPHERAL TEST",
                student_id="SELF-TEST",
                score=10.0,
                max_score=10.0,
                breakdown="BUZZER + LED + LCD",
            )

        with lighting.illuminate():
            time.sleep(pulse_s)

        indicators.show("accepted", "peripherals-test-accept")
        time.sleep(pulse_s)
        indicators.show("rejected", "peripherals-test-reject")
        time.sleep(pulse_s)
        indicators.show("idle", "peripherals-test-idle")

        ind_snap = indicators.snapshot()
        light_snap = lighting.snapshot()
        disp_snap = display.snapshot()

        ok = ind_snap["available"] and light_snap["available"]
        if (
            settings.display_enabled
            and settings.display_mode != "disabled"
            and not disp_snap["driver_available"]
        ):
            ok = False

        return {
            "ok": ok,
            "indicators": ind_snap,
            "lighting": light_snap,
            "display": disp_snap,
        }
    finally:
        indicators.close()
        lighting.close()
        display.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run self-test for buzzer, LEDs, BCM12 lighting, and ST7789 display."
        )
    )
    parser.add_argument(
        "--display-mode",
        choices=("disabled", "mock", "hardware"),
        default=None,
        help="Override DISPLAY_MODE from edge/.env",
    )
    parser.add_argument(
        "--pulse-s",
        type=float,
        default=0.35,
        help="Wait time in seconds for each peripheral pulse (default: 0.35)",
    )
    args = parser.parse_args(argv)

    updates: dict[str, Any] = {}
    if args.display_mode is not None:
        updates["display_mode"] = args.display_mode

    settings = Settings()
    if updates:
        settings = settings.model_copy(update=updates)

    result = run_peripherals_test(settings, pulse_s=args.pulse_s)
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
