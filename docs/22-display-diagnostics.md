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

## Slow refresh and spatial diagnostics — 2026-11-16

The team supplied the module specifications: 1.54 inch, 240×240 pixels,
27.72×27.72 mm active area, four-wire SPI, 3.3 V, ST7789. These confirm the
frame dimensions, but do not uniquely identify a panel revision. The team reports
overlapping left/right content and a visible top-to-bottom update lasting about
one second. The earlier physical-side distortion has not been declared fixed.

Read-only inspection of the running Pi found `DISPLAY_SPI_SPEED_HZ=1000000`,
`last_render_ms=933.71`, hardware mode, the reference initializer, RGB ordering,
mode 0, rotation 0 and zero offsets. A full RGB565 frame contains 921,600 bits;
at 1 MHz its theoretical wire time is 921.6 ms, explaining the slow wipe. The
clock is left over from diagnostics. An 8 MHz candidate reduces the theoretical
wire time to 115.2 ms; it still requires visible acceptance and is not a claim of
instantaneous or tear-free updates. No TE synchronization signal is connected.

The worker now retains at most one pending frame, replacing stale pending states
while letting an active write finish. The previous eight-frame FIFO could add
several seconds of latency. Diagnostics expose `pending_frames`, `dropped_frames`
and `frame_wire_ms`; the last value is a calculation, while `last_render_ms`
remains the measured conversion/transfer time.

New spatial patterns leave the opposite half entirely black. They distinguish
wrong address mapping or panel coupling from ordinary UI text placement:

| Display test state | Expected visible image |
| --- | --- |
| `left` | Red left half, black right half |
| `right` | Black left half, blue right half |
| `top` | Green top half, black bottom half |
| `bottom` | Black top half, purple bottom half |
| `geometry` | Numbered 30-pixel cells with center lines and an outer border |

Send these states to `POST /peripherals/test` with `target=display`. The local
dashboard includes Left only, Right only and Coordinate grid buttons. The CLI
also offers `--screen spatial`, cycling through all five images; its existing
active-service guard still applies. Use the live endpoint when the service owns
the panel. Each live pattern uses the configured normal display hold timeout.

All **185 local Python tests** and both camera-view JavaScript tests pass. The
29 focused display/peripheral tests pass on the Pi against staged sources with
GPIO hardware factories explicitly mocked; these are software regressions, not
physical rendering evidence. The first Pi test invocation imported the old
installed package because of its working directory. The corrected invocation
uses the staged directory and mocks GPIO explicitly; its passing log is
`/home/admin/cap-display-refresh-20261116/test-results-mock-only.log`.

The Pi's deployed API lacks this checkout's cloud-sync modules. Its staged API
and dashboard receive only the spatial-test additions against their existing
versions. The display manager, renderer, CLI and tests use the tested source.
The installer validates source hashes and test results before applying anything,
backs up affected sources and `.env`, preserves ownership/modes, changes only the
display clock setting, and restores its backup if the post-restart display
service check fails. It does not change student data or camera calibration.

Installer dry-run passed. The team then applied the update with:

```bash
sudo python3 /home/admin/cap-display-refresh-20261116/install.py
```

The SSH account needs a sudo password; noninteractive sudo is unavailable. The
staged installer and manifest are reviewable in that same directory; local copies
are under ignored `edge/data/deployment/display-refresh-20261116/`.

Post-install inspection confirms 8 MHz, ready hardware mode, zero reported render
errors and a running service with zero automatic restarts. The first frame took
130.61 ms; a later frame took 124.56 ms, compared with 933.71 ms before the update.
The team reports **the same deformation remains**. Faster writes improved transfer
time but did not resolve the distortion. Pi telemetry reports `throttled=0x0`;
that is not a measurement of the LCD's supply. No additional power, gate-voltage
or gamma settings were changed.

`applied.json` records timing/settings and the source/environment backup at
`edge/data/deployment/display-refresh-backup-20261116T173751916413Z/` on the Pi.
The software check cannot certify visible pixels on the write-only connection.
The team has been asked to report the separate-half observations; photographs
of the distorted patterns are still needed to distinguish addressing errors,
panel-specific driving requirements and physical faults.

The supplied specification text exactly matches the
[Future Electronics Egypt listing](https://store.fut-electronics.com/collections/tft-touch-lcd/products/1-54-inch-display-spi-st7789).
That listing does not provide a panel revision or its initialization table, so
the matching text alone does not justify another power/gamma profile. General
scan/addressing definitions were checked against the
[ST7789V controller datasheet](https://newhavendisplay.com/content/datasheets/ST7789V.pdf);
no new register sweep or physical rendering pass is claimed.

### Half-screen observations and bounded memory-format comparison

The team subsequently reported:

- **Right-only:** blue right half with its text, but green text also appears in
  the supposedly black left half.
- **Left-only:** red left half with blue text; the right half is completely black.

Both software labels are near-white and the opposite half contains only zero
RGB values. The observation suggests displaced/misinterpreted color-channel
information, rather than merely a misplaced UI label. It does not distinguish
an input-memory configuration problem from a panel/connection fault by itself.

An isolated A/B probe is prepared at
`/home/admin/cap-display-refresh-20261116/memory_probe.py` on the Pi, with a local
copy under ignored `edge/data/deployment/display-refresh-20261116/`. It first
draws the two halves with the current initialization (A), then draws identical
images after explicitly selecting RAMCTRL `00 F0` and COLMOD `55` (B). The
RAMCTRL values match the datasheet reset defaults and
[Espressif's ST7789 driver](https://github.com/espressif/esp-idf/blob/master/components/esp_lcd/src/esp_lcd_panel_st7789.c).
This tests an unverified possibility; relying on the documented reset default
has not been established as the cause.

The four images are held for eight seconds each at the 1 MHz diagnostic clock.
The supervisor temporarily stops the managed scanner so only one process owns
the display, runs the hardware worker as `admin`, enforces a timeout, and restarts
the normal service on completion/error. It does not edit source, environment,
power/gamma settings, student data or calibration. Normal service startup resets
the controller and restores the existing 8 MHz configuration. It needs the
operator's sudo command to control the system service:

```bash
sudo python3 /home/admin/cap-display-refresh-20261116/memory_probe.py
```

Local and Pi dry-runs passed: before/after images are byte-identical, their
inactive halves remain black, and exactly the intended two format-register
writes are recorded. Dry-runs open no hardware.

The team completed the physical comparison and reported that **neither A nor B
produced a correct left side when the right side was active**. Pixelated,
deformed lines were also visible on the left during both half-screen tests.
The Pi log contains all four comparisons; the explicit RAMCTRL/COLMOD selection
is therefore not a successful fix. The normal service was restored at 8 MHz;
the follow-up frame measured 120.38 ms, with zero reported render errors and zero
automatic service restarts. These timings are observed samples, not a sustained
benchmark or a visible rendering pass.

A further software-only trace ran the installed Pi driver's actual RGB565
conversion/window/chunking code against recorded SPI and mock GPIO. Both
patterns produced 115,200 payload bytes with the full 0..239 column/row window.
All **28,800 pixels in the intended black half were zero** in each transmitted
software buffer. The trace is saved at
`/home/admin/cap-display-refresh-20261116/frame-byte-audit.json`. It cannot
verify the electrical bytes arriving at the LCD or the controller's memory.

Taken with the earlier rotation, clock, SPI-mode and transfer-method comparisons,
the persistent physical-left fault makes panel-side circuitry/bonding, the
module's connections/supply, or an unidentified panel requirement the remaining
investigation paths. A damaged panel has not been proved. The next useful
physical checks are a complete cold power cycle, powered-off inspection/reseating
of header/jumper connections, and a comparison with another known-working
display or controller if available. Keep the specified 3.3 V supply. A photo
showing the complete distorted LCD and the connector wiring is still needed.
Further blind format/offset presets are not supported by the current evidence.

The team also removed the Pi-side CS and RST connections and confirmed that
**new dashboard patterns still appeared**, with unchanged distortion. This is
more informative than a retained static image, but disconnecting a signal does
not establish a defined high or low at the LCD. CS may remain effectively low
through floating-input behavior or module circuitry; the wire/pin identity and
continuity have not been verified electrically. No onboard pull-down, bypass,
or specific schematic has been confirmed for the actual module. Disconnected
RST does not prevent normal pixel transfers after initialization; this driver
also issues SWRESET over SPI during initialization.

Read-only Pi inspection still shows kernel-owned CS on BCM8 / physical pin 24,
RST on BCM17 / physical pin 11, and DC on BCM27 / physical pin 13. CS and RST
read high at the Pi when idle; those readings do not measure the disconnected
LCD inputs. The team has been asked whether a multimeter is available so the
next check can verify module-side signal levels. Restore connections with power
disconnected; do not infer a required driver setting from floating-input behavior.

The team confirmed no multimeter is available. A visual functional test is
prepared at `/home/admin/cap-display-refresh-20261116/pin_probe.py` (local copy
under the same ignored deployment directory). With CS and RST reconnected while
powered off, it tests A baseline-left, B an attempted right image while the
kernel drives CS high during transfers, C hardware reset held low, and D normal
reinitialization/right image. Each phase lasts eight seconds at 1 MHz. Phase B
should retain A if chip select gates transfers; phase C should blank the picture
if reset reaches the controller. A disconnected/floating input is not equivalent
to either test. Read the visual result as a functional check, not a voltage or
continuity measurement.

The test changes `spidev.cshigh` temporarily, retaining kernel ownership of CS
and leaving its pin mux unchanged. It restores active-low CS, releases reset,
and the supervisor restores the normal scanner on completion/error, including a
worker timeout. No persistent driver/environment settings are edited. Local and
Pi mock dry-runs verify phase order, reset calls, and CS-polarity restoration
even with an injected transfer failure. The physical test requires the team's
sudo command after restoring both wires:

```bash
sudo python3 /home/admin/cap-display-refresh-20261116/pin_probe.py
```

The team stopped further pin-function diagnostics before this comparison was
run, choosing the right-half landscape workaround below. The comparison has not
resolved the distortion or established that either control connection is faulty.

## Right-half landscape workaround — 2026-11-16

The team chose to cover the distorted physical left half and use the working
right half in landscape. This is a usability workaround, not a confirmed panel
repair or a proof that the panel is defective.

`DISPLAY_LAYOUT=right-landscape` renders dedicated **240×120** logical screens
for standby, capture, quality, accepted/rejected grades and automatic-capture
guidance. Student name, school ID, points, percentage and latency remain visible
in the result layout. Long text is fitted by pixel width with ellipsis; score
text reduces its font size to fit. The full square UI is not squashed or cropped.

The canvas is transposed without resampling and pasted into physical columns
120..239, rows 0..239 of a black 240×240 framebuffer. The inactive physical left
half remains black in all manager and CLI output paths, including diagnostic
requests. Electrical panel faults may still illuminate pixels beneath the cover.
Full-frame RGB565 writes and the existing 8 MHz clock are retained; this change
does not claim faster SPI transfers or a measured panel repair.

Use these settings on the attached rig:

```dotenv
DISPLAY_LAYOUT=right-landscape
DISPLAY_CONTENT_ROTATION=90
DISPLAY_ROTATION=0
```

Content rotation is clockwise. With `90`, turn the physical panel **90 degrees
counterclockwise** for horizontal reading. Use `DISPLAY_CONTENT_ROTATION=270`
if the reverse mounting direction is preferred. Hardware `DISPLAY_ROTATION`
must stay `0`; configuration validation prevents rotating the physical address
mapping away from the working right half. `DISPLAY_LAYOUT=full` remains the
default for intact panels. Neither setting rotates the camera preview or exam
images.

`/peripherals/status` and `/health.display` now expose `layout`, `logical_size`,
`active_region` (x, y, width, height) and `content_rotation`. Expected values are
`right-landscape`, `[240,120]`, `[120,0,120,240]` and `90`. Existing `rotation`
continues to mean the hardware/controller rotation.

All **191 local Python tests pass**, including checks of both rotation directions,
lossless pixel mapping with asymmetric corners, black inactive halves across all
states/CLI paths, long names/IDs and environment validation. The six dedicated
landscape tests also pass against staged Pi code, without hardware access.
Standby, capture, quality, result, rejection, gate and long-name previews were
visually inspected. Local artifacts are under ignored
`edge/data/deployment/right-landscape-20261116/`, including `preview.png` and
`physical-panel.png`.

The display-only installer is prepared and its dry-run passed:

```bash
sudo python3 /home/admin/cap-display-landscape-20261116/install.py
```

It backs up affected source/environment files, preserves ownership, installs the
new renderer and tests, adds only the new display settings to the deployed Pi's
existing configuration class, and restarts the managed scanner. A failed
post-start layout check restores the backup, including removing newly added
files. It leaves camera calibration, student data and the Pi's unrelated cloud
code unchanged. The sudo password is required to restart the managed service.
The team applied the update. Live inspection confirms `right-landscape`,
logical size `[240,120]`, active region `[120,0,120,240]`, content rotation 90,
hardware rotation 0 and 8 MHz SPI. The initial frame measured 136.84 ms. A live
API exercise completed capturing, quality, accepted, rejected and standby states
with zero reported render errors and sampled frame times from 123.68 to
132.28 ms. The service was left on standby. These samples measure conversion/
transfer completion; visible acceptance of the mounting direction remains with
the operator.

`applied.json` and `live-states.json` are retained under
`/home/admin/cap-display-landscape-20261116/` and copied into the local artifact
directory above. Source/environment backups are on the Pi under
`edge/data/deployment/display-landscape-backup-20261116T182622891416Z/`.
