# ST7789 wiring and initialization diagnostics

The target is the generic 1.54-inch 240×240 ST7789 module with a CS pin. The
backlight was on but no image was visible. SPI0 was already enabled and the
service's hardware driver reported successful writes at 32 MHz. Those writes
are not an acknowledgement from the panel: this connection has no display
readback, so visible operation needs a physical check.

## Confirmed wiring

Match the printed signal names, not the module connector's pin order. The team
confirmed these connections during the wiring review:

| Display signal | Pi physical pin | BCM / function |
| --- | --- | --- |
| VCC | 1 | 3.3 V rail |
| BLK / BL | 1 | 3.3 V rail, always-on backlight |
| GND | 6 | Ground |
| SDA / DIN / MOSI | 19 | BCM10 / SPI0 MOSI |
| SCL / CLK | 23 | BCM11 / SPI0 SCLK |
| CS | 24 | BCM8 / SPI0 CE0 |
| RES / RST | 11 | BCM17 |
| DC | 13 | BCM27 |

Turn power off before reseating or checking jumper continuity. Backlight power
does not prove the controller's VCC, ground, reset and SPI connections are sound.
SDA and SCL are SPI data/clock labels here, not the Pi's I²C pins. No MISO wire is
needed for these write-only diagnostics. Pin mapping reference:
[Raspberry Pi SPI0 documentation](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html).
The generic eight-pin signal definitions and BLK connection are documented in
[the LCDWiki module reference](https://www.lcdwiki.com/1.54inch_IPS_Module);
the exact panel identity is still unconfirmed.

## Driver behavior

The driver defaults to mode 0, 8-bit MSB-first SPI with kernel-owned active-low
chip select; mode 3 is available for controlled diagnostics.
Supported selections are SPI0.0/BCM8 and SPI0.1/BCM7. Other mappings fail clearly;
DC and RST cannot overlap each other or the reserved SPI0 pins. Kernel-owned CE
pins are never claimed, remuxed or reset by the driver. The stop hook resets
DC and RST even when the separate indicator subsystem is disabled.

Reset now holds high, low and high for 100 ms each. Software reset waits 150 ms,
sleep-out waits 120 ms, then RGB565, rotation, inversion, normal-display and
display-on commands are sent. The `minimal` profile retains that sequence.
The current default `lcdwiki-1541` profile uses the official MSP1541 1.54-inch
ST7789 register table linked from the LCDWiki reference, programming porch,
gate, power and gamma before sleep-out. This is a reference compatibility test,
not a claim that a PCB marked `ST7789 V1.1` is an MSP1541. The driver checks the 115,200-byte framebuffer before
writing, uses explicit big-endian RGB565, releases resources on partial startup
failure, and serializes frame writes with shutdown.

Hardware failures remain hardware failures; they do not silently switch to a
mock screen. `/health.display` retains configured `mode`, and adds `actual_mode`,
`driver_available`, `init_status`, `status`, `last_error`, `render_errors`,
`spi_device`, `spi_speed_hz`, `spi_mode`, `bgr`, `rotation`, `offset`, `pins` and
`chip_select_owner`. Successful frame writes increment `render_count`; failed
writes do not. `init_profile` identifies the selected register sequence.
The last error remains available after a later successful
frame, while `status` shows the current state. The camera service can continue
when the display is unavailable.

## Physical test

Only one process should own the display. Stop `cap-edge.service` before running
hardware diagnostics; the CLI refuses to open hardware while that service is
active. Run inside `edge/` using the existing `uv` environment:

```bash
uv run --locked --no-sync python -m edge_node.display_test \
  --mode hardware --screen colors --speed-hz 1000000 \
  --rotation 0 --x-offset 0 --y-offset 0 --delay 5 --cycles 1 --hold-final 300
```

The sequence is solid RED, GREEN, BLUE, WHITE, then color bars with an
outer border and TL/TR/BL/BR labels. The printed clock matches the selected
speed. The final image stays visible for five minutes before the driver closes.
Check that colors are correct, every corner is visible, and text is stable.
The driver sleeps the panel on exit, so inspect it during the test. Hardware
initialization and transfer failures exit nonzero; mock mode is only used when
explicitly selected by configuration or `--mode mock`.

After a visible pass at 1 MHz, repeat at 4 MHz and then 8 MHz. Save only the
highest visually stable tested speed, capped at 8 MHz for this rig. The new
service default is 8 MHz, but that default is not a physical acceptance claim.
Restore the original service after each test, including failures. Keep a trap in
an SSH diagnostic wrapper so disconnects also restore it.

For a controlled reference-profile comparison, add `--profile lcdwiki-1541` to
the 1 MHz command. The current service default is `lcdwiki-1541`; this default
does not establish compatibility with every board marked ST7789 V1.1.

If the panel stays blank at 1 MHz, check module-side supply, reset and CS/CLK/
MOSI/DC signaling. Do not blindly swap DC/RST, apply 5 V, or cycle unknown
power/gamma profiles. Obtain the exact module identifier before selecting
panel-specific initialization or memory offsets.

## Regression and acceptance

Hardware-driver tests use recorded SPI writes and mock GPIO. They verify reset
timing, startup command/data order, CE ownership, pixel byte order, frame length,
partial initialization cleanup, retained failures and shutdown serialization.
They also check that diagnostics refuse an active service. Run the Python suite
with `make test`; no real GPIO is opened by the tests.

Physical acceptance requires a visible color/border pass, service restart,
reboot recovery, and normal scanner-state updates. Record the chosen speed,
rotation and offsets separately from simulated tests. Camera calibration,
student schema-v2 records, saved images and earlier verification evidence must
be preserved during deployment.

## Verification — 2026-11-11

The initial 155 tests passed locally in 37.061 s and on the Pi in 94.898 s. The recorded
SPI/GPIO tests do not establish that the physical panel works.

The team reported the marking `ST7789 V1.1` and confirmed the wiring above.
Hardware initialization and solid red, green, blue and white frame writes ran at
1 MHz without reported SPI errors, but the team still observed a blank screen.
There is no visible color, border or text pass. The log does not establish a
completed border-pattern cycle. This rules out lowering SPI speed as a sufficient
fix; it does not prove continuity or module-side supply, reset or signaling.
No faster speed or reboot acceptance test has been claimed.

The corrected code was deployed with the Pi's existing `DISPLAY_MODE=disabled`
state retained. `/health` exposes the new diagnostics. The scanner service is
online and automatic capture waits for paper; the camera reports about 10 FPS.
All 17 retained image/calibration evidence files kept their checksums, and the
student SQLite logical contents matched their backup. The Pi reported
`throttled=0x0` during the follow-up inspection; this does not measure LCD VCC.

Source, environment and SQLite backups are retained on the Pi under
`edge/data/deployment/st7789-backup-20261111T200401Z/`. Tests and the hardware
diagnostic log are in `edge/data/deployment/st7789-repair-stage/`, with local
copies in `edge/data/verification/st7789-repair-2026-11-11/`.

The follow-up reference-profile version passed all 156 tests locally in 37.017 s
and on the Pi in 91.269 s. The opt-in `lcdwiki-1541` profile was tested at 1 MHz:
both complete color/border cycles transmitted without errors and the driver
closed cleanly, but the team still reported a blank screen. The display remained
disabled after deployment; no initialization profile has passed physically.
The follow-up backup is `st7789-backup-20261111T201406Z` under the same deployment
directory. The team confirmed that the header is soldered or uses a fitted
connector. An initial answer reported about 3.3 V at the display, but the team
later clarified that no multimeter is currently available. Treat current
module-side voltage/continuity checks as unverified.

The Pi's existing `/home/admin/test_bgr.py` recipe was also reproduced at 8 MHz,
using its extended initializer, COLMOD 0x55 and MADCTL 0x08. The image was held
with RES and DC outputs high while the team inspected it; they still reported
blank. Therefore the earlier tests sleeping the LCD on exit do not fully explain
the fault. A separate static HIGH check verified the Pi-side BCM17 and BCM27
outputs, but the team could not measure the levels at the LCD connector. None of
these software checks establishes the physical signal path.

Physical repair remains pending. The marking alone has not identified an exact
manufacturer profile. Obtain the product link or a clear photo of the PCB back,
connector labels and actual wiring before selecting a panel-specific power/gamma
table or changing supply voltage. The separate untracked `edge/test_bgr.py`
experiment was preserved; reproducing it did not produce a confirmed working
panel. The scanner service was restored after each diagnostic.

The final version, including `--hold-final`, passed all 157 tests locally in
37.087 s and on the Pi in 92.231 s. The hold option keeps a final image alive
until its timer ends or the operator interrupts it; a regression test verifies
that the driver is closed only afterward. This is a diagnostic usability fix,
not a physical display pass. Reboot recovery and the 4/8 MHz acceptance sweep
remain pending because no visible baseline has passed.

## Follow-up recovery — 2026-11-11

The blank-screen fault was traced to a driver regression that ran
`pinctrl set 8 a0` at startup. This Pi's live device tree assigns BCM8 to
`cs-gpios`, with GPIO output function, while the SPI controller manages MOSI
and clock in ALT0. Forcing CS to ALT0 disconnected the kernel's chip-select
signals. The driver no longer changes the pin mux. This matches the
[Raspberry Pi kernel driver's GPIO chip-select implementation](https://github.com/raspberrypi/linux/blob/rpi-6.18.y/drivers/spi/spi-bcm2835.c).

A one-time restoration of BCM8 to its device-tree GPIO output state recovered
selection. Read-only GPIO sampling during actual display writes changed from
0 LOW / 2,778 HIGH samples before recovery to 216 LOW / 2,552 HIGH samples
afterward. The team then confirmed a visible scanner screen. This fixes the
blank screen; it does not establish correct panel rendering.

The audit also found a failed systemd unit and a separate manually launched
server. The managed unit's earlier logs contained numeric environment parsing
errors for `DISPLAY_SPI_MODE`. The current settings parse numeric strings before
validating modes 0 and 3. The manual server was stopped cleanly and the enabled
`cap-edge.service` was restored, with no competing scanner process. Both
profiles now explicitly select COLMOD 0x55 for the big-endian RGB565 payload.

The following controlled comparisons did **not** clear the remaining distortion:

| Comparison | Team observation |
| --- | --- |
| 8 MHz to 1 MHz, SPI mode 0 | Same duplicated text / colored fringes |
| Explicit RGB565 COLMOD 0x55 | Same duplication |
| SPI mode 3 at 1 MHz | Same duplication |
| RGB666 / 18-bit test | Mixed colors and distorted blocks; no pass |
| RGB565 with separately addressed eight-row tiles | Distortion remains |
| One 115,200-byte kernel write with temporary 131,072-byte SPI buffer | Distortion remains |
| Slow software SPI on the same pins | Physical right side still correct; left side remains wrong |
| Minimal initializer with RGB color order | Left-side distortion remains |
| Minimal initializer, image rotated 180°, row offset 80 | Distortion stays on the physical left side |

The last observation separates the image's orientation from the affected
physical region. A panel-specific initialization requirement or a panel-side
fault remains possible; the tests do not establish a broken panel or a wiring
fault. The controller has no connected readback, and the exact panel supplier
has not been identified. A photograph of the visible corruption and the product
link are the next useful evidence. Do not claim that changing byte packing,
transfer fragmentation or SPI mode has fixed it.

The normal scanner service was restored after diagnostics. The attached Pi
uses hardware mode, `lcdwiki-1541`, 1 MHz, mode 0, `DISPLAY_BGR=false`, rotation
0 and zero offsets. RGB color order matches the correctly rendered right-side
blocks; the entire screen still has no physical acceptance pass. The temporary
SPI buffer change was reverted to 4,096 bytes and MOSI/clock were restored to
ALT0. Reboot acceptance and faster-clock acceptance remain pending.

The final local suite passed 159 tests in 37.329 s. The Pi passed the 159-test
recovery suite before the COLMOD change, then all 13 updated hardware protocol
tests in 0.779 s afterward. The restored live stream delivered 49 JPEG frames
in 5.04 s (9.73 FPS), the service had zero automatic restarts, all 12 original
calibration files retained their hashes and the SQLite logical contents matched
the backup. `recovery-final.json` records these checks. Simulated protocol checks
do not verify the LCD's visible output. Source/environment and SQLite backups, the original
calibration hashes and chip-select samples are retained under
`edge/data/verification/display-kernel-cs-2026-11-11/` on the Pi. Staged source,
test logs and the repeatable comparison pattern are under
`edge/data/deployment/display-cs-recovery/`.
