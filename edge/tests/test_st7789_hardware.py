"""Exercise the real driver protocol without opening GPIO or SPI hardware."""

import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from gpiozero.pins.mock import MockFactory
from PIL import Image
from pydantic import ValidationError

from edge_node.config import Settings
from edge_node.display import DisplayManager
from edge_node.display_test import main as display_test
from edge_node.st7789 import ST7789Driver


class RecordingSPI:
    def __init__(self, factory: MockFactory) -> None:
        self.factory = factory
        self.writes: list[tuple[bool, bytes]] = []
        self.close = Mock()
        self.open = Mock()

    def writebytes(self, data) -> None:
        self.writes.append((bool(self.factory.pin(27).state), bytes(data)))

    writebytes2 = writebytes


class HardwareDisplayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.factory = MockFactory()
        self.spi = RecordingSPI(self.factory)
        self.enterContext(
            patch.dict(
                sys.modules, {"spidev": SimpleNamespace(SpiDev=lambda: self.spi)}
            )
        )
        self.sleep = self.enterContext(patch("edge_node.st7789.time.sleep"))

    def driver(self, **kwargs) -> ST7789Driver:
        driver = ST7789Driver(pin_factory=self.factory, **kwargs)
        self.addCleanup(driver.close)
        return driver

    def test_reset_startup_commands_and_kernel_chip_select(self) -> None:
        reset_levels = []
        self.sleep.side_effect = lambda delay: reset_levels.append(
            (delay, bool(self.factory.pin(17).state))
        )
        self.driver(speed_hz=1_000_000)
        self.spi.open.assert_called_once_with(0, 0)
        self.assertFalse(self.spi.no_cs)
        self.assertFalse(self.spi.cshigh)
        self.assertEqual(self.spi.mode, 0)
        self.assertEqual(self.spi.bits_per_word, 8)
        self.assertEqual(reset_levels[:3], [(0.1, True), (0.1, False), (0.1, True)])
        self.assertEqual(
            [data[0] for dc, data in self.spi.writes if not dc],
            [0x01, 0x11, 0x3A, 0x36, 0x21, 0x13, 0x29],
        )
        self.assertEqual(
            [data for dc, data in self.spi.writes if dc], [b"\x55", b"\x00"]
        )
        self.assertIn(0.15, [call.args[0] for call in self.sleep.call_args_list])
        self.assertIn(0.12, [call.args[0] for call in self.sleep.call_args_list])
        self.assertEqual(
            {pin.info.name for pin in self.factory.pins.values()}, {"GPIO17", "GPIO27"}
        )

    def test_driver_never_overrides_kernel_chip_select_mux(self) -> None:
        # spi-bcm2835 uses cs-gpios: forcing ALT0 disconnects GPIO-controlled CS.
        with (
            patch("shutil.which", return_value="/usr/bin/pinctrl"),
            patch("subprocess.run") as command,
        ):
            self.driver()
        command.assert_not_called()

    def test_spi_mode_environment_and_dotenv_parse_and_reject_invalid_modes(
        self,
    ) -> None:
        import tempfile
        from pathlib import Path

        for mode in (0, 3):
            with patch.dict(
                "os.environ",
                {"DISPLAY_MODE": "hardware", "DISPLAY_SPI_MODE": str(mode)},
            ):
                self.assertEqual(Settings(_env_file=None).display_spi_mode, mode)
        for mode in (1, 2):
            with patch.dict("os.environ", {"DISPLAY_SPI_MODE": str(mode)}):
                with self.assertRaises(ValidationError):
                    Settings(_env_file=None)
            with self.assertRaises(ValueError):
                self.driver(spi_mode=mode)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text(
                "DISPLAY_MODE=hardware\nDISPLAY_SPI_MODE=0\nDISPLAY_BGR=true\n"
            )
            settings = Settings(_env_file=path)
            self.assertEqual(settings.display_spi_mode, 0)
            self.assertTrue(settings.display_bgr)

    def test_frame_window_and_rgb565_byte_order_and_length_guard(self) -> None:
        driver = self.driver()
        self.spi.writes.clear()
        with self.assertRaises(ValueError):
            driver.display_bytes(b"short")
        self.assertEqual(self.spi.writes, [])
        image = Image.new("RGB", (240, 240))
        for x, color in enumerate(
            [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)]
        ):
            image.putpixel((x, 0), color)
        driver.display_image(image)
        self.assertEqual(
            self.spi.writes[:5],
            [
                (False, b"\x2a"),
                (True, b"\x00\x00\x00\xef"),
                (False, b"\x2b"),
                (True, b"\x00\x00\x00\xef"),
                (False, b"\x2c"),
            ],
        )
        pixels = b"".join(data for _, data in self.spi.writes[5:])
        self.assertEqual(len(pixels), 115200)
        self.assertEqual(pixels[:8], b"\xf8\x00\x07\xe0\x00\x1f\xff\xff")
        driver.close()
        driver.close()
        self.spi.close.assert_called_once()

    def test_lcdwiki_reference_profile_programs_panel_before_sleep_out(self) -> None:
        self.driver(init_profile="lcdwiki-1541", speed_hz=1_000_000)
        commands = [data[0] for dc, data in self.spi.writes if not dc]
        self.assertLess(commands.index(0xE1), commands.index(0x11))
        self.assertEqual(commands[-4:], [0x21, 0x11, 0x13, 0x29])
        register_data = {}
        for dc, data in self.spi.writes:
            if not dc:
                current = data[0]
            else:
                register_data[current] = data
        self.assertEqual(register_data[0x3A], b"\x55")
        self.assertEqual(register_data[0xB2], b"\x0c\x0c\x00\x33\x33")
        self.assertEqual(register_data[0xBB], b"\x19")
        self.assertEqual(register_data[0xD0], b"\xa4\xa1")
        self.assertEqual(len(register_data[0xE0]), 14)
        self.assertEqual(len(register_data[0xE1]), 14)

    def test_unsupported_cs_and_reserved_gpio_fail_before_open(self) -> None:
        for kwargs in ({"cs_pin": 7}, {"spi_bus": 1}, {"dc_pin": 10}):
            with self.assertRaises(ValueError):
                self.driver(**kwargs)
        self.spi.open.assert_not_called()
        with self.assertRaises(ValidationError):
            Settings(_env_file=None, display_mode="hardware", display_cs_pin=7)
        selected = Settings(
            _env_file=None,
            display_mode="hardware",
            display_spi_device=1,
            display_cs_pin=7,
        )
        self.assertEqual(selected.display_cs_pin, 7)

    def test_failed_spi_open_and_partial_gpio_initialization_release_resources(
        self,
    ) -> None:
        self.spi.open.side_effect = OSError("SPI unavailable")
        with self.assertRaises(OSError):
            self.driver()
        self.spi.close.assert_called_once()
        self.spi.open.side_effect = None
        self.spi.close.reset_mock()
        dc = Mock()
        with patch("gpiozero.OutputDevice", side_effect=[dc, OSError("RST busy")]):
            with self.assertRaises(OSError):
                self.driver()
        dc.close.assert_called_once()
        self.spi.close.assert_called_once()

    def test_failed_controller_initialization_releases_gpio_and_spi(self) -> None:
        with patch.object(
            self.spi, "writebytes", side_effect=OSError("transfer failed")
        ):
            with self.assertRaises(OSError):
                self.driver()
        self.spi.close.assert_called_once()
        self.assertTrue(
            all(pin.function == "input" for pin in self.factory.pins.values())
        )

    def test_hardware_initialization_failure_is_visible_without_mock_fallback(
        self,
    ) -> None:
        with patch(
            "edge_node.display.ST7789Driver", side_effect=OSError("SPI unavailable")
        ):
            manager = DisplayManager(Settings(_env_file=None, display_mode="hardware"))
        self.addCleanup(manager.close)
        manager.show_capturing()
        result = manager.snapshot()
        self.assertEqual(result["init_status"], "failed")
        self.assertEqual(result["actual_mode"], "unavailable")
        self.assertFalse(result["is_mock"])
        self.assertFalse(result["driver_available"])
        self.assertEqual(result["render_count"], 0)
        self.assertEqual(result["last_error"], "SPI unavailable")

    def test_write_failure_does_not_count_as_rendered_frame(self) -> None:
        manager = DisplayManager(Settings(_env_file=None, display_mode="mock"))
        self.addCleanup(manager.close)
        with patch.object(
            manager._driver, "display_image", side_effect=OSError("wire fault")
        ):
            manager.show_capturing()
            manager._queue.join()
        result = manager.snapshot()
        self.assertEqual(result["render_count"], 0)
        self.assertEqual(result["render_errors"], 1)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["last_error"], "wire fault")

    def test_shutdown_finishes_active_frame_before_closing_driver(self) -> None:
        manager = DisplayManager(Settings(_env_file=None, display_mode="mock"))
        driver = manager._driver
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        self.addCleanup(manager.close)

        def transfer(image):
            entered.set()
            self.assertTrue(release.wait(2))

        with (
            patch.object(driver, "display_image", side_effect=transfer),
            patch.object(driver, "close") as closed,
        ):
            manager.show_capturing()
            self.assertTrue(entered.wait(1))
            stopping = threading.Thread(target=manager.close)
            stopping.start()
            closed.assert_not_called()
            release.set()
            stopping.join(timeout=2)
            self.assertFalse(stopping.is_alive())
            closed.assert_called_once()

    def test_spatial_cli_writes_all_five_regions_and_closes(self) -> None:
        with (
            patch.object(
                sys,
                "argv",
                ["display_test", "--mode", "mock", "--screen", "spatial"],
            ),
            patch("edge_node.display_test.time.sleep"),
            patch("edge_node.display_test.MockST7789Driver") as opened,
        ):
            self.assertEqual(display_test(), 0)
            self.assertEqual(opened.return_value.display_image.call_count, 5)
            opened.return_value.close.assert_called_once()

    def test_cli_refuses_active_service_and_closes_after_transfer_failure(self) -> None:
        with (
            patch.object(sys, "argv", ["display_test", "--mode", "hardware"]),
            patch("edge_node.display_test.shutil.which", return_value="/bin/systemctl"),
            patch(
                "edge_node.display_test.subprocess.run",
                return_value=SimpleNamespace(returncode=0),
            ),
            patch("edge_node.display_test.ST7789Driver") as opened,
        ):
            self.assertEqual(display_test(), 1)
            opened.assert_not_called()
        with (
            patch.object(
                sys,
                "argv",
                [
                    "display_test",
                    "--mode",
                    "mock",
                    "--screen",
                    "colors",
                    "--speed-hz",
                    "1000000",
                ],
            ),
            patch("edge_node.display_test.MockST7789Driver") as opened,
        ):
            opened.return_value.display_image.side_effect = OSError("write failed")
            self.assertEqual(display_test(), 1)
            opened.return_value.close.assert_called_once()

    def test_diagnostic_keeps_final_image_alive_until_the_hold_ends(self) -> None:
        timeline = []
        self.sleep.side_effect = lambda delay: timeline.append(delay)
        with (
            patch.object(
                sys,
                "argv",
                [
                    "display_test",
                    "--mode",
                    "mock",
                    "--screen",
                    "pattern",
                    "--delay",
                    "0.1",
                    "--hold-final",
                    "300",
                ],
            ),
            patch("edge_node.display_test.MockST7789Driver") as opened,
        ):
            opened.return_value.display_image.side_effect = lambda image: (
                timeline.append("frame")
            )
            opened.return_value.close.side_effect = lambda: timeline.append("close")
            self.assertEqual(display_test(), 0)
        self.assertEqual(timeline, ["frame", 0.1, 300, "close"])
