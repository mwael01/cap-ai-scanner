"""Low-level driver for the 1.54" SPI ST7789 240x240 IPS LCD display."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from threading import RLock
from typing import TYPE_CHECKING, Literal

from loguru import logger

if TYPE_CHECKING:
    from gpiozero.pins import Factory
    from PIL import Image

# ST7789 controller registers
ST7789_SWRESET = 0x01
ST7789_SLPIN = 0x10
ST7789_SLPOUT = 0x11
ST7789_NORON = 0x13
ST7789_INVOFF = 0x20
ST7789_INVON = 0x21
ST7789_DISPOFF = 0x28
ST7789_DISPON = 0x29
ST7789_CASET = 0x2A
ST7789_RASET = 0x2B
ST7789_RAMWR = 0x2C
ST7789_MADCTL = 0x36
ST7789_COLMOD = 0x3A

# MADCTL rotation register values for ST7789
ROTATION_MAP = {
    0: 0x00,
    90: 0x60,
    180: 0xC0,
    270: 0xA0,
}

# Register data from LCDWiki's official MSP1541 240x240 ST7789 reference.
# https://www.lcdwiki.com/1.54inch_IPS_Module
# Opt-in: a controller/PCB revision marking alone does not identify the panel.
LCDWIKI_1541_REGISTERS = (
    (0xB2, (0x0C, 0x0C, 0x00, 0x33, 0x33)),
    (0xB7, (0x35,)),
    (0xBB, (0x19,)),
    (0xC0, (0x2C,)),
    (0xC2, (0x01,)),
    (0xC3, (0x12,)),
    (0xC4, (0x20,)),
    (0xC6, (0x0F,)),
    (0xD0, (0xA4, 0xA1)),
    (
        0xE0,
        (
            0xD0,
            0x04,
            0x0D,
            0x11,
            0x13,
            0x2B,
            0x3F,
            0x54,
            0x4C,
            0x18,
            0x0D,
            0x0B,
            0x1F,
            0x23,
        ),
    ),
    (
        0xE1,
        (
            0xD0,
            0x04,
            0x0C,
            0x11,
            0x13,
            0x2C,
            0x3F,
            0x44,
            0x51,
            0x2F,
            0x1F,
            0x1F,
            0x20,
            0x23,
        ),
    ),
)


def validate_spi_selection(bus: int, device: int, cs_pin: int) -> None:
    """Only the documented SPI0 hardware chip selects are supported."""
    if bus != 0 or device not in (0, 1) or cs_pin != {0: 8, 1: 7}.get(device):
        raise ValueError(
            "Use SPI0.0 with CS BCM8 or SPI0.1 with CS BCM7; "
            "custom chip-select mappings are not supported."
        )


class BaseST7789(ABC):
    """Abstract base class for ST7789 displays."""

    width: int = 240
    height: int = 240

    @abstractmethod
    def reset(self) -> None:
        """Issue hardware or software reset."""

    @abstractmethod
    def initialize(self) -> None:
        """Run ST7789 controller initialization sequence."""

    @abstractmethod
    def display_bytes(self, rgb565_bytes: bytes) -> None:
        """Transmit raw RGB565 framebuffer (115,200 bytes) to the LCD."""

    @abstractmethod
    def display_image(self, image: Image.Image) -> None:
        """Convert a PIL image to RGB565 and transmit to display."""

    @abstractmethod
    def close(self) -> None:
        """Release hardware resources and turn off display."""


class MockST7789Driver(BaseST7789):
    """Mock ST7789 driver for developer laptops, unit tests, and CI."""

    def __init__(
        self,
        *,
        rotation: Literal[0, 90, 180, 270] = 0,
        x_offset: int = 0,
        y_offset: int = 0,
        bgr: bool = True,
        spi_mode: int = 0,
    ) -> None:
        self.rotation = rotation
        self.x_offset = x_offset
        self.y_offset = y_offset
        self.bgr = bgr
        self.spi_mode = spi_mode
        self.is_open = True
        self.is_sleeping = False
        self.last_bytes: bytes | None = None
        self.last_image: Image.Image | None = None
        self.render_count = 0
        self.command_log: list[str] = []

    def reset(self) -> None:
        self.command_log.append("RESET")

    def initialize(self) -> None:
        self.command_log.append("INIT")

    def display_bytes(self, rgb565_bytes: bytes) -> None:
        expected_len = self.width * self.height * 2
        if len(rgb565_bytes) != expected_len:
            msg = (
                f"Expected {expected_len} bytes for "
                f"{self.width}x{self.height} RGB565, got {len(rgb565_bytes)}"
            )
            raise ValueError(msg)
        self.last_bytes = rgb565_bytes
        self.render_count += 1
        self.command_log.append(f"FRAME_{self.render_count}")

    def display_image(self, image: Image.Image) -> None:
        import numpy as np

        if image.size != (self.width, self.height):
            image = image.resize((self.width, self.height))
        self.last_image = image.copy()

        # Convert PIL RGB to big-endian RGB565 bytes
        arr = np.array(image.convert("RGB"), dtype=np.uint16)
        r = (arr[:, :, 0] >> 3) & 0x1F
        g = (arr[:, :, 1] >> 2) & 0x3F
        b = (arr[:, :, 2] >> 3) & 0x1F
        rgb565 = (r << 11) | (g << 5) | b
        self.display_bytes(rgb565.astype(">u2").tobytes())

    def close(self) -> None:
        self.is_open = False
        self.command_log.append("CLOSE")


class ST7789Driver(BaseST7789):
    """Hardware ST7789 driver via Linux /dev/spidev0.0 and GPIO."""

    def __init__(
        self,
        *,
        spi_bus: int = 0,
        spi_device: int = 0,
        dc_pin: int = 27,
        rst_pin: int = 17,
        cs_pin: int = 8,
        speed_hz: int = 8_000_000,
        rotation: Literal[0, 90, 180, 270] = 0,
        x_offset: int = 0,
        y_offset: int = 0,
        pin_factory: Factory | None = None,
        init_profile: Literal["minimal", "lcdwiki-1541"] = "minimal",
        bgr: bool = False,
        spi_mode: Literal[0, 3] = 0,
    ) -> None:
        validate_spi_selection(spi_bus, spi_device, cs_pin)
        if dc_pin == rst_pin or {dc_pin, rst_pin} & {7, 8, 9, 10, 11}:
            raise ValueError("DC and RST must be distinct and must not use SPI0 pins.")
        if rotation not in ROTATION_MAP:
            raise ValueError("Display rotation must be 0, 90, 180 or 270.")
        if init_profile not in ("minimal", "lcdwiki-1541"):
            raise ValueError("Unknown display initialization profile.")
        if not 1_000_000 <= speed_hz <= 60_000_000:
            raise ValueError("SPI speed must be between 1 MHz and 60 MHz.")
        self.spi_bus = spi_bus
        self.spi_device = spi_device
        self.dc_pin = dc_pin
        self.rst_pin = rst_pin
        self.cs_pin = cs_pin
        self.speed_hz = speed_hz
        self.rotation = rotation
        self.x_offset = x_offset
        self.y_offset = y_offset
        self.init_profile = init_profile
        self.bgr = bgr
        self.spi_mode = spi_mode
        self._io_lock = RLock()
        self._closed = False
        self._initialized = False
        self._spi = self._dc = self._rst = None

        self._ensure_spi_cs_mux()

        import spidev
        from gpiozero import OutputDevice

        try:
            self._spi = spidev.SpiDev()
            self._spi.open(spi_bus, spi_device)
            self._spi.max_speed_hz = speed_hz
            self._spi.mode = spi_mode
            self._spi.no_cs = False
            self._spi.cshigh = False
            self._spi.lsbfirst = False
            self._spi.bits_per_word = 8
            self._dc = OutputDevice(
                dc_pin, active_high=True, initial_value=False, pin_factory=pin_factory
            )
            self._rst = OutputDevice(
                rst_pin, active_high=True, initial_value=True, pin_factory=pin_factory
            )
            self.initialize()
        except BaseException:
            self._closed = True
            self._release_resources()
            raise

    def _ensure_spi_cs_mux(self) -> None:
        """Ensure the hardware SPI CS pin is in SPI alternative function mode."""
        import shutil
        import subprocess

        pinctrl = shutil.which("pinctrl")
        if pinctrl:
            try:
                subprocess.run(
                    [pinctrl, "set", str(self.cs_pin), "a0"],
                    check=False,
                    capture_output=True,
                )
            except Exception:
                pass

    def _command(self, cmd: int) -> None:
        assert self._dc is not None and self._spi is not None
        self._dc.off()
        self._spi.writebytes([cmd])

    def _data(self, val: list[int] | bytes) -> None:
        assert self._dc is not None and self._spi is not None
        self._dc.on()
        if isinstance(val, (bytes, bytearray)):
            # Row-aligned chunk size: 8 full rows of 240 pixels (8 * 480 bytes)
            chunk_size = 3840
            for i in range(0, len(val), chunk_size):
                self._spi.writebytes2(val[i : i + chunk_size])
        else:
            self._spi.writebytes(val)

    def reset(self) -> None:
        """Hardware reset via active-low RST line."""
        assert self._rst is not None
        self._rst.on()
        time.sleep(0.100)
        self._rst.off()
        time.sleep(0.100)
        self._rst.on()
        time.sleep(0.100)

    def initialize(self) -> None:
        """Run ST7789 startup register sequence."""
        self.reset()

        self._command(ST7789_SWRESET)
        time.sleep(0.150)

        if self.init_profile == "minimal":
            self._command(ST7789_SLPOUT)
            time.sleep(0.120)

        # 16-bit color (RGB 5-6-5)
        self._command(ST7789_COLMOD)
        self._data([0x05 if self.init_profile == "lcdwiki-1541" else 0x55])

        # Rotation and RGB/BGR subpixel ordering (bit 3 = 0x08 for BGR)
        madctl = ROTATION_MAP[self.rotation]
        if self.bgr:
            madctl |= 0x08
        self._command(ST7789_MADCTL)
        self._data([madctl])

        if self.init_profile == "lcdwiki-1541":
            for command, values in LCDWIKI_1541_REGISTERS:
                self._command(command)
                self._data(list(values))

        # Display Inversion ON (required for IPS panels)
        self._command(ST7789_INVON)
        time.sleep(0.010)

        if self.init_profile == "lcdwiki-1541":
            self._command(ST7789_SLPOUT)
            time.sleep(0.120)

        # Normal display mode on
        self._command(ST7789_NORON)
        time.sleep(0.010)

        # Main screen turn on
        self._command(ST7789_DISPON)
        time.sleep(0.050)
        self._initialized = True
        logger.info(
            "ST7789 initialized: SPI{}.{}, {} MHz, rot {}°, profile {}, bgr={}",
            self.spi_bus,
            self.spi_device,
            self.speed_hz // 1_000_000,
            self.rotation,
            self.init_profile,
            self.bgr,
        )

    def set_window(self, x0: int, y0: int, x1: int, y1: int) -> None:
        """Set drawing window coordinates with offsets."""
        x0 += self.x_offset
        x1 += self.x_offset
        y0 += self.y_offset
        y1 += self.y_offset

        self._command(ST7789_CASET)
        self._data([x0 >> 8, x0 & 0xFF, x1 >> 8, x1 & 0xFF])

        self._command(ST7789_RASET)
        self._data([y0 >> 8, y0 & 0xFF, y1 >> 8, y1 & 0xFF])

        self._command(ST7789_RAMWR)

    def display_bytes(self, rgb565_bytes: bytes) -> None:
        """Transmit raw RGB565 bytes to display."""
        if len(rgb565_bytes) != self.width * self.height * 2:
            raise ValueError("Expected 115200 bytes for a 240x240 RGB565 frame.")
        with self._io_lock:
            if self._closed:
                raise RuntimeError("Display driver is closed.")
            self.set_window(0, 0, self.width - 1, self.height - 1)
            self._data(rgb565_bytes)

    def display_image(self, image: Image.Image) -> None:
        """Convert PIL Image to RGB565 and send to display."""
        import numpy as np

        if image.size != (self.width, self.height):
            image = image.resize((self.width, self.height))

        arr = np.array(image.convert("RGB"), dtype=np.uint16)
        r = (arr[:, :, 0] >> 3) & 0x1F
        g = (arr[:, :, 1] >> 2) & 0x3F
        b = (arr[:, :, 2] >> 3) & 0x1F
        rgb565 = (r << 11) | (g << 5) | b
        self.display_bytes(rgb565.astype(">u2").tobytes())

    def close(self) -> None:
        """Turn display off and release SPI/GPIO handles."""
        with self._io_lock:
            if self._closed:
                return
            self._closed = True
            try:
                if self._initialized:
                    self._command(ST7789_DISPOFF)
                    self._command(ST7789_SLPIN)
            except Exception as exc:
                logger.warning("Error putting ST7789 to sleep on close: {}", exc)
            finally:
                self._release_resources()

    def _release_resources(self) -> None:
        for name in ("_spi", "_dc", "_rst"):
            resource = getattr(self, name)
            if resource is not None:
                try:
                    resource.close()
                except Exception as exc:
                    logger.warning("Error releasing display resource {}: {}", name, exc)
                setattr(self, name, None)
