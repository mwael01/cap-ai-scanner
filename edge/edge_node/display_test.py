"""CLI diagnostic tool to exercise the ST7789 display on physical hardware or mock."""

import argparse
import sys
import time
from typing import Literal

from loguru import logger

from edge_node import display_renderer
from edge_node.config import Settings
from edge_node.st7789 import BaseST7789, MockST7789Driver, ST7789Driver


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Test ST7789 display patterns and screens."
    )
    parser.add_argument(
        "--mode",
        choices=["hardware", "mock", "auto"],
        default="auto",
        help="Display driver mode (default: auto)",
    )
    parser.add_argument(
        "--screen",
        choices=[
            "all",
            "pattern",
            "standby",
            "capturing",
            "quality",
            "accepted",
            "rejected",
            "gate",
        ],
        default="all",
        help="Screen pattern to display (default: all)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=2.5,
        help="Seconds to hold each screen (default: 2.5)",
    )
    parser.add_argument(
        "--rotation",
        type=int,
        choices=[0, 90, 180, 270],
        default=None,
        help="Display rotation (0, 90, 180, 270)",
    )
    args = parser.parse_args()

    settings = Settings()
    rot: Literal[0, 90, 180, 270] = (
        args.rotation if args.rotation is not None else settings.display_rotation
    )

    driver: BaseST7789
    is_hw = args.mode == "hardware" or (
        args.mode == "auto" and settings.display_mode == "hardware"
    )
    if is_hw:
        try:
            mhz = settings.display_spi_speed_hz // 1_000_000
            logger.info(
                "Initializing hardware ST7789 driver (SPI0, {} MHz, rot {}°)...",
                mhz,
                rot,
            )
            driver = ST7789Driver(
                spi_bus=settings.display_spi_bus,
                spi_device=settings.display_spi_device,
                dc_pin=settings.display_dc_pin,
                rst_pin=settings.display_rst_pin,
                cs_pin=settings.display_cs_pin,
                speed_hz=settings.display_spi_speed_hz,
                rotation=rot,
                x_offset=settings.display_x_offset,
                y_offset=settings.display_y_offset,
            )
        except Exception as exc:
            logger.error("Could not open hardware SPI display: {}", exc)
            if args.mode == "hardware":
                return 1
            logger.warning("Falling back to MockST7789Driver")
            driver = MockST7789Driver(rotation=rot)
    else:
        logger.info("Using MockST7789Driver (in-memory)")
        driver = MockST7789Driver(rotation=rot)

    screens = []
    if args.screen in ("all", "pattern"):
        screens.append(
            ("Test Pattern & Color Bars", display_renderer.render_test_pattern())
        )
    if args.screen in ("all", "standby"):
        screens.append(
            (
                "Standby / Alignment Screen",
                display_renderer.render_standby(
                    "192.168.0.144", 8001, "AUTO-CAPTURE", True
                ),
            )
        )
    if args.screen in ("all", "capturing"):
        screens.append(
            (
                "Capturing Screen",
                display_renderer.render_capturing("LED STRIP ACTIVE"),
            )
        )
    if args.screen in ("all", "quality"):
        screens.append(
            (
                "Quality Telemetry Screen",
                display_renderer.render_quality(148.5, 120.0, 4, 0.058, 0.10, True),
            )
        )
    if args.screen in ("all", "accepted"):
        screens.append(
            (
                "Scan Accepted Screen",
                display_renderer.render_accepted(
                    "Ahmed Ali", "1042", 9.0, 10.0, "MCQ: 5/5 | T/F: 4/5", 385.0
                ),
            )
        )
    if args.screen in ("all", "rejected"):
        screens.append(
            (
                "Scan Rejected Screen",
                display_renderer.render_rejected(
                    "Blurry focus (72.4 < 120)",
                    "Missing ArUco marker [2]",
                    "HOLD SHEET FLAT & STEADY",
                ),
            )
        )
    if args.screen in ("all", "gate"):
        screens.append(
            (
                "Paper Gate Screen",
                display_renderer.render_gate("HOLD_STILL", "HOLD SHEET STILL"),
            )
        )

    try:
        for name, img in screens:
            logger.info("Displaying: {}", name)
            t0 = time.perf_counter()
            driver.display_image(img)
            t_ms = (time.perf_counter() - t0) * 1000
            logger.info("Rendered in {:.2f} ms", t_ms)
            time.sleep(args.delay)
    except KeyboardInterrupt:
        logger.info("Display test cancelled by user")
    finally:
        driver.close()
        logger.info("Display test finished; driver closed cleanly")

    return 0


if __name__ == "__main__":
    sys.exit(main())
