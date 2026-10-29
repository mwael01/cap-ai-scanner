# Capture Acceptance Indicators — Phase 4 Extension

> [!NOTE]
> **Architecture Update (Milestone 7.8 Migration):**
> Discrete green/red LEDs on BCM24 and BCM25 are retired in Milestone 7.8. Visual feedback
> is migrated completely to the 1.54" SPI ST7789 full-color display ($240 \times 240$ IPS LCD),
> which renders color-coded acceptance/rejection banners, real-time focus scores, and local OMR grades.
> Auditory feedback is provided exclusively by the BCM23 buzzer via its 2N2222 transistor driver.
> See [Hardware Peripherals (18-hardware-peripherals.md)](18-hardware-peripherals.md) for the active specification.

The Pi previously drove acceptance LEDs on **BCM24 (green)** and **BCM25 (red)**.
The user confirmed their wiring and correct colours. They share a **220 Ω resistor
in the common LED ground return**. The buzzer on **BCM23** is now identified as
**TMB12A05**, an active magnetic buzzer; physical sound remains disabled until a
suitable driver is connected. The camera continues to use demo images.

## Brief visual and sound feedback

| Result | LED | Sound when buzzer enabled | Duration |
| --- | --- | --- | --- |
| Accepted image | Green pulse | One beep, synchronized with green | 250 ms, then all off |
| Rejected image or capture error | Red pulse | One beep, synchronized with red | 250 ms, then all off |
| Idle, checking, preview, or health poll | Both off, except an already running result pattern | No new sound | No persistent light |

Green and red never intentionally light together. Each illuminated phase starts
and stops the selected LED and buzzer from the same callback. After a pattern,
**both LEDs and the buzzer are off**, including when sound is disabled. HTTP
requests return without waiting for the pattern to finish. A new full-image check
cancels any old pattern; stale timer callbacks cannot restore an old output.
Shutdown cancels feedback, switches outputs off, and releases the GPIO resources.
The systemd stop hook also resets enabled native pins to low inputs with pull-down
bias after graceful exit or crash; see [Phase 5 recovery](13-edge-reliability.md).
Acceptance, rejection, and processing errors now use the same single-pulse clock:
**250 ms on**, then off. This replaces the earlier two-pulse rejection pattern at
the user's request for equal LED on-time. Linux timer scheduling can add small
timing variation; the configured durations are identical.

`POST /capture` and `POST /quality` trigger feedback. Preview and health polling
never start or extend a pattern. Busy requests leave the current operation alone.
Acceptance means image quality passed; it does not mean exam answers were correct.

## Pin mapping and current LED wiring

BCM GPIO numbers differ from physical header positions. Disconnect Pi power before
changing the circuit. For the complete multi-peripheral map including scan box lighting
(BCM12) and the ST7789 display (SPI0), see [Hardware Peripherals (18-hardware-peripherals.md)](18-hardware-peripherals.md).

| Function | BCM GPIO | Physical pin | Current connection |
| --- | ---: | ---: | --- |
| Green LED | 24 | 18 | Anode (+); cathode joins common LED resistor return |
| Red LED | 25 | 22 | Anode (+); cathode joins common LED resistor return |
| Buzzer control | 23 | 16 | NPN low-side transistor driver (2N2222 + 1N4148 diode + 1kΩ/10kΩ resistors) |
| Scan box lighting | 12 | 32 | TIP122 Darlington power switch (+ 1kΩ/10kΩ resistors); powers on pre-capture |
| Ground | — | 6 (example) | Common ground; any Pi GND pin works |

```text
GPIO24 → green LED → ┐
                    ├→ shared 220 Ω resistor → GND
GPIO25 → red LED   → ┘
```

With a typical 2.0 V LED drop, one lit LED draws approximately
`(3.3 - 2.0) / 220 = 5.9 mA`. The controller switches both colours off before
selecting a colour. Separate current-limiting resistors remain the preferred
general wiring for independently controlled LEDs, especially simultaneous use.
For ordinary indicators, 680 Ω per LED is a conservative starting point. Do not
connect a bare LED across GPIO and ground without current limiting.

## Identified TMB12A05 buzzer and required driver

The user initially described the part as passive, then reported a continuous sound
on steady 3.3 V and supplied the marking **TMB12A05**. Published manufacturer
specifications identify an **active magnetic buzzer**, rated **5 V**, with operating
current **up to 30 mA**. It generates its own pitch and needs on/off control.
The earlier passive two-note configuration has been replaced by beep patterns.

The Pi's documented per-GPIO supply limit is **16 mA**. Sounding on the 3.3 V power
pin proves voltage operation, not suitability for power directly from a GPIO.
The model's published current budget exceeds that limit, so the direct connection
is not enabled. GPIO23 remains an input. The user currently has neither a current
meter nor a driver; no additional electrical measurements or audible tests are
claimed.

Use a low-side transistor driver powered from the Pi's 5 V rail. A concrete small
load circuit uses an **NPN transistor such as P2N2222A**, a **1 kΩ base resistor**,
a **10 kΩ base-to-ground pull-down**, and a **1N4148 flyback diode**:

| Connection | Goes to |
| --- | --- |
| GPIO23, physical pin 16 | 1 kΩ resistor, then transistor base |
| Transistor base | 10 kΩ resistor to GND |
| Transistor emitter | Pi GND directly |
| Transistor collector | Buzzer negative (−) |
| Buzzer positive (+) | Pi 5 V, physical pin 2 or 4 |
| Diode striped end (cathode) | Buzzer positive / 5 V |
| Diode other end (anode) | Buzzer negative / transistor collector |

Check the actual transistor's datasheet for collector/base/emitter positions;
2N2222-family package pinouts vary. **Do not connect 5 V to GPIO23.** Driver ground
goes directly to Pi GND, not through the LEDs' shared resistor. Keep the existing
LED circuit separate. An equivalent driver module must accept a 3.3 V active-high
control input and handle this load. Physical buzzer acceptance resumes after the
driver is wired; no GPIO power test has been performed on the TMB12A05.

## Modes and settings

`INDICATOR_MODE` is independent of `MOCK_CAMERA`:

- `disabled` (source default): no GPIO factory or outputs opened.
- `mock`: explicit GPIO Zero mock PWM pins; no physical GPIO, including if the
  shell's default GPIO factory is set to hardware.
- `gpio`: explicit local `LGPIOFactory`; no silent mock fallback.

The current Pi's private `edge/.env` contains these overrides:

```dotenv
MOCK_CAMERA=true
INDICATOR_MODE=gpio
GREEN_LED_PIN=24
RED_LED_PIN=25
BUZZER_PIN=23
BUZZER_TYPE=active
BUZZER_ENABLED=false
INDICATOR_GPIO_CHIP=0
```

`BUZZER_ENABLED=false` prevents even constructing or claiming the buzzer device;
LEDs still pulse and time out normally. `BUZZER_TYPE=active` uses GPIO Zero `Buzzer`
for steady on/off voltage. The optional `passive` type uses `TonalBuzzer` PWM (C5
for success, G4 for failure) with the same pulse clock. Use `active` for TMB12A05.
Source defaults and `.env.example` now match this wiring (BCM24/25/23).
All three configured pin numbers must be distinct.

After the driver is wired, set `BUZZER_ENABLED=true` and restart the service.
Until then, the LED demo is silent:

```bash
sudo systemctl restart cap-edge.service
curl -sS -X POST 'http://192.168.0.144:8001/quality?sample=demo-perfect'
curl -sS -X POST 'http://192.168.0.144:8001/quality?sample=demo-dark'
```

## Installation and telemetry

For laptop development, `make edge-setup` installs locked GPIO Zero; run
`INDICATOR_MODE=mock make edge-mock` to exercise simulated feedback. For a fresh Pi
using real outputs, install build prerequisites, then the optional native driver:

```bash
sudo apt-get update
sudo apt-get install -y --no-install-recommends gcc swig python3-dev liblgpio-dev
make edge-setup-gpio
```

`edge-setup-gpio` uses `uv sync --locked --extra gpio`; use it for subsequent
hardware environment syncs because plain `edge-setup` omits/removes that optional
driver. No raw pip or system-site-package injection is used. The existing systemd
unit runs as `admin` with GPIO group access and uses offline `uv --no-sync` at
boot. GPIO Zero and native lgpio are already installed on this Pi.

`/health.indicators` reports current mode, availability, latest result `state`,
`capture_id`, `feedback_active`, actual commanded `green_on`/`red_on`,
`tone_playing`, `buzzer_enabled`, `buzzer_type`, pins, and driver errors. Last-result
state/ID remain available after the outputs turn off. Thus `state: accepted` does
**not** mean green remains lit; use the output flags. Full-image JSON reports
contain an immutable capture-time snapshot; poll the root health field for live
feedback completion.

`success_tones_started` and `failure_tones_started` count started sound sequences,
not individual beeps or measured audible sounds. Both stay zero with the buzzer
disabled. GPIO initialization/playback errors release outputs where possible and
make GPIO-mode health degraded (503). Image quality measurements remain available
independently of feedback hardware failure. Capture timing includes scheduling
feedback, not waiting for its completion.

## Verification record — 2026-10-29

- The user confirmed physical green/red colours and order during a native GPIO
  test on BCM24/25. The shared resistor was reported as 220 Ω.
- Ruff and all **53 tests pass on laptop and Pi** (Pi: 12.313 seconds). Tests cover
  active on/off beeps, synchronized success/failure phases, automatic all-off,
  retained scan results, cancellation/stale callbacks, shutdown, driver failures,
  disabled-buzzer isolation, optional passive PWM, and HTTP integration.
- Hardware tests use real LEDs while keeping the TMB12A05 disabled. Simulated
  buzzer tests establish software signals, not physical sound or drive safety.
- All seven deployed LAN cases passed with automatic feedback expiry and both
  LED outputs off afterward. Native register checks on an accepted and rejected
  image confirmed the selected LED initially high and both GPIO24/25 low after
  700 ms; GPIO23 stayed an input. Reports are under ignored
  `edge/data/indicator-verification/brief-feedback-*.json`.
- Run `make edge-verify-quality EDGE_URL=http://192.168.0.144:8001` to check all
  seven image cases, LED/sound command consistency, no polling retriggers, and
  automatic return to off. It refuses physical camera mode and writes ignored
  reports under `edge/data/phase4-verification/`.

Camera hardware acceptance and audible buzzer verification with its driver remain
pending. [Phase 5 recovery/load checks](13-edge-reliability.md) have since passed
with the buzzer disabled.

## Equal-duration feedback verification — 2026-10-29

The user's example selected `sample=demo-perfect` and saved its response over a
file named `demo-blurry.jpg`. Green is correct for that input; saving a different
filename does not change the checked pixels. The deployed perfect/blurry files
were checked against repository hashes and already matched. See the
[safe quality-check commands](11-edge-image-quality.md#select-the-input-sample-and-keep-downloads-outside-the-fixture-directory).

The controller now shares one **250 ms** pulse pattern across accepted, rejected,
and error states. **77 tests pass on both development machine and Pi**, including
pixel-based quality decisions despite a misleading filename, identical pulse
durations, automatic all-off, cancellation, and callback-error cleanup. Ruff
lint/format checks pass on both machines. All seven deployed quality cases pass.

Read-only `pinctrl` sampling during three accepted and three rejected captures
observed mean on-time estimates of **248.53 ms green** and **256.96 ms red**.
Sampling bounds were approximately ±13 ms and included 250 ms for every pulse;
these are approximate GPIO-level observations, not precision optical timings.
The configured durations are identical, with normal Linux scheduling variation.
Perfect captures returned 200; blurry captures returned 422. No opposite-color
output was high during a pulse, GPIO24/25 finished low, and GPIO23 remained an
input. Evidence is in ignored
`edge/data/indicator-verification/equal-pulses-native.json`.

## Primary references

- [TMB12A05 manufacturer specification, hosted by LCSC](https://datasheet.lcsc.com/lcsc/2304261046_Jiangsu-Huaneng-Elec-TMB12A05_C96093.pdf)
- [Raspberry Pi GPIO electrical guidance](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html)
- [GPIO Zero Buzzer and TonalBuzzer APIs](https://gpiozero.readthedocs.io/en/stable/api_output.html)
- [GPIO Zero pin factories](https://gpiozero.readthedocs.io/en/stable/api_pins.html)
- [onsemi P2N2222A datasheet and pinout](https://www.onsemi.com/pdf/datasheet/p2n2222a-d.pdf)
