"""CLI diagnostic tool to exercise the ST7789 display on physical hardware or mock."""

import argparse
import math
import shutil
import subprocess
import sys
import time
from typing import Literal

from loguru import logger
from PIL import Image

from edge_node import display_landscape, display_renderer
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
            "colors",
            "spatial",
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
    parser.add_argument(
        "--speed-hz", type=int, help="Override SPI clock for diagnostics"
    )
    parser.add_argument("--x-offset", type=int, help="Override column offset")
    parser.add_argument(
        "--profile",
        choices=["minimal", "lcdwiki-1541"],
        help="Initialization profile; verify reference profiles visually",
    )
    parser.add_argument("--y-offset", type=int, help="Override row offset")
    parser.add_argument(
        "--hold-final",
        type=float,
        default=0,
        help="Keep the final image visible before closing (0–600 seconds)",
    )
    parser.add_argument(
        "--cycles", type=int, default=1, help="Repeat the sequence (1–12)"
    )
    args = parser.parse_args()
    if not math.isfinite(args.delay) or not 0.1 <= args.delay <= 30:
        parser.error("--delay must be between 0.1 and 30 seconds")
    if not math.isfinite(args.hold_final) or not 0 <= args.hold_final <= 600:
        parser.error("--hold-final must be between 0 and 600 seconds")
    if not 1 <= args.cycles <= 12:
        parser.error("--cycles must be between 1 and 12")
    if args.speed_hz is not None and not 1_000_000 <= args.speed_hz <= 60_000_000:
        parser.error("--speed-hz must be between 1000000 and 60000000")
    for offset in (args.x_offset, args.y_offset):
        if offset is not None and not 0 <= offset <= 80:
            parser.error("Offsets must be between 0 and 80")

    settings = Settings()
    speed_hz = (
        args.speed_hz if args.speed_hz is not None else settings.display_spi_speed_hz
    )
    x_offset = args.x_offset if args.x_offset is not None else settings.display_x_offset
    y_offset = args.y_offset if args.y_offset is not None else settings.display_y_offset
    rot: Literal[0, 90, 180, 270] = (
        args.rotation if args.rotation is not None else settings.display_rotation
    )
    compact = settings.display_layout == "right-landscape"
    if compact and rot != 0:
        parser.error("right-landscape requires hardware rotation 0")
    renderer = display_landscape if compact else display_renderer

    driver: BaseST7789
    is_hw = args.mode == "hardware" or (
        args.mode == "auto" and settings.display_mode == "hardware"
    )
    if is_hw:
        if (
            shutil.which("systemctl")
            and subprocess.run(
                ["systemctl", "is-active", "--quiet", "cap-edge.service"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).returncode
            == 0
        ):
            logger.error(
                "Stop cap-edge.service before opening its SPI display for diagnostics."
            )
            return 1
        try:
            mhz = speed_hz / 1_000_000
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
                speed_hz=speed_hz,
                rotation=rot,
                x_offset=x_offset,
                y_offset=y_offset,
                init_profile=args.profile or settings.display_init_profile,
                bgr=settings.display_bgr,
                spi_mode=settings.display_spi_mode,
            )
        except Exception as exc:
            logger.error("Could not open hardware SPI display: {}", exc)
            return 1
    else:
        logger.info("Using MockST7789Driver (in-memory)")
        driver = MockST7789Driver(
            rotation=rot,
            bgr=settings.display_bgr,
            spi_mode=settings.display_spi_mode,
        )

    screens = []
    if args.screen == "spatial":
        for region in ("left", "right", "top", "bottom", "geometry"):
            screens.append((region.upper(), renderer.render_spatial_pattern(region)))
    if args.screen in ("all", "colors"):
        for name, color in [
            ("RED", (255, 0, 0)),
            ("GREEN", (0, 255, 0)),
            ("BLUE", (0, 0, 255)),
            ("WHITE", (255, 255, 255)),
        ]:
            screens.append(
                (name, Image.new("RGB", (240, 120) if compact else (240, 240), color))
            )
    if args.screen in ("all", "pattern", "colors"):
        screens.append(
            (
                "Test Pattern & Color Bars",
                renderer.render_test_pattern(speed_hz),
            )
        )
    if args.screen in ("all", "standby"):
        screens.append(
            (
                "Standby / Alignment Screen",
                renderer.render_standby("192.168.0.144", 8001, "AUTO-CAPTURE", True),
            )
        )
    if args.screen in ("all", "capturing"):
        screens.append(
            (
                "Capturing Screen",
                renderer.render_capturing("LED STRIP ACTIVE"),
            )
        )
    if args.screen in ("all", "quality"):
        screens.append(
            (
                "Quality Telemetry Screen",
                renderer.render_quality(148.5, 120.0, 4, 0.058, 0.10, True),
            )
        )
    if args.screen in ("all", "accepted"):
        screens.append(
            (
                "Scan Accepted Screen",
                renderer.render_accepted(
                    "Ahmed Ali", "1042", 9.0, 10.0, "MCQ: 5/5 | T/F: 4/5", 385.0
                ),
            )
        )
    if args.screen in ("all", "rejected"):
        screens.append(
            (
                "Scan Rejected Screen",
                renderer.render_rejected(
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
                renderer.render_gate("HOLD_STILL", "HOLD SHEET STILL"),
            )
        )

    try:
        for name, img in screens * args.cycles:
            logger.info("Displaying: {}", name)
            t0 = time.perf_counter()
            driver.display_image(
                display_landscape.to_panel(img, settings.display_content_rotation)
                if compact
                else img
            )
            t_ms = (time.perf_counter() - t0) * 1000
            logger.info("Rendered in {:.2f} ms", t_ms)
            time.sleep(args.delay)
        if args.hold_final:
            logger.info(
                "Holding the final image for {} seconds; inspect the LCD now.",
                args.hold_final,
            )
            time.sleep(args.hold_final)
    except KeyboardInterrupt:
        logger.info("Display test cancelled by user")
        return 130
    except Exception as exc:
        logger.error("Display transmission failed: {}", exc)
        return 1
    finally:
        logger.info("Closing the driver; the LCD will be switched off.")
        driver.close()
        logger.info("Display test finished; driver closed cleanly")

    return 0


if __name__ == "__main__":
    sys.exit(main())
