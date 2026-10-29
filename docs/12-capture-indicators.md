# Capture Acceptance Indicators — Phase 4 Extension

The user requested one green LED, one red LED, and a short success sound, and
confirmed the buzzer is passive. Software and simulated feedback are implemented.
The buzzer's voltage/current rating and pin arrangement are still needed before
finalizing its power/driver wiring. **Physical light and sound acceptance is pending.**
The Pi currently uses `INDICATOR_MODE=mock`; no physical GPIO outputs are enabled.

## LED wiring

Small indicator LEDs can be driven from the Pi's 3.3 V GPIO outputs, each through
its own current-limiting resistor. Do not connect a bare LED directly across GPIO
and ground. A **680 Ω resistor per LED** is a conservative starting point for
ordinary low-current red/green indicators. For example, with a 2.0 V forward drop,
current is approximately `(3.3 - 2.0) / 680 = 1.9 mA`. Confirm the LED's ratings;
high-power LEDs need a separate driver.

Shut down and disconnect Pi power before wiring. Suggested connections on the
40-pin header (BCM numbers and physical positions are different):

| Function | BCM GPIO | Physical pin | Connection |
| --- | ---: | ---: | --- |
| Green LED | 17 | 11 | GPIO → 680 Ω → green anode (+); cathode (−) → GND |
| Red LED | 27 | 13 | GPIO → separate 680 Ω → red anode (+); cathode (−) → GND |
| Passive buzzer PWM | 18 | 12 | Transistor/driver control input; final circuit depends on buzzer rating |
| Common ground | — | 6 | LED cathodes and driver ground |

On standard new LEDs, the longer leg is usually the anode; the flat side of the
body marks the cathode. Check the part if its legs have been trimmed. These
connections use active-high outputs. GPIO pins are not 5 V tolerant; keep any
5 V buzzer power separate from the GPIO control signal.

## Passive buzzer wiring

Passive buzzers require an alternating signal; steady HIGH does not create a
controlled musical tone. The software generates a 50% duty-cycle PWM signal.
An active buzzer is a different part and is not supported by this tone driver.

For the currently unidentified buzzer, use an appropriate transistor driver rather
than assuming GPIO can supply its operating current. For a two-pin part, the
typical low-side arrangement is:

```text
GPIO18 → control resistor → transistor control
Buzzer + → supply within the buzzer's specified operating voltage range
Buzzer − → transistor switched terminal
Transistor ground terminal → shared Pi GND
```

An NPN circuit also needs a base-to-ground pull-down; a magnetic/inductive buzzer
needs suitable flyback protection. Driver part, resistor values, supply, and pinout
must be selected from the actual buzzer/transistor specifications. A bare piezo
element and a three-pin buzzer module need different considerations. The user's
voltage/pin information is pending, so this is a topology, **not a finalized
buzzer wiring instruction**. Do not enable `gpio` mode until the actual circuit
is established and wired.

## Acceptance behavior

| Event/state | Green | Red | Passive buzzer |
| --- | --- | --- | --- |
| Startup / idle | Off | Off | Silent |
| Full image acquisition/checking | Off | Off | Previous sound cancelled |
| Accepted image | On | Off | C5 (523.25 Hz) for 80 ms, then E5 (659.26 Hz) for 120 ms |
| Quality rejection | Off | On | Silent |
| Full capture/decode/provider selection error | Off | On | Silent |
| Shutdown | Off / released | Off / released | Stopped / released |

Both `POST /capture` and `POST /quality` are explicit full-image checks and trigger
this feedback. LEDs retain the latest result until another full request or
shutdown. Quality acceptance means a usable image; it says nothing about correct
exam answers. Previews and health polls never change feedback or replay sound.
Busy requests leave the current operation's feedback alone.

The two-note sequence runs asynchronously. A new check, rejection, error, or
shutdown cancels the previous sequence. Timer callbacks check their generation
before touching outputs, so an old sound cannot return after a later result.
Physical pitch/timing and audibility still need testing with the user's buzzer.

## Modes, configuration, and installation

`INDICATOR_MODE` is independent of `MOCK_CAMERA`:

- `disabled` (source default): no GPIO factory is opened; no feedback is driven.
- `mock`: GPIO Zero mock PWM pins simulate LEDs and tones without physical GPIO.
- `gpio`: GPIO Zero's explicit local `LGPIOFactory`; no silent mock fallback.

Pins default to BCM 17, 27, and 18; they must be distinct. The chip defaults to 0
for the current Pi 3B. Example settings, also in `edge/.env.example`:

```dotenv
INDICATOR_MODE=mock
GREEN_LED_PIN=17
RED_LED_PIN=27
BUZZER_PIN=18
INDICATOR_GPIO_CHIP=0
```

For laptop development, `make edge-setup` installs locked GPIO Zero alongside the
existing lightweight packages. Run `INDICATOR_MODE=mock make edge-mock` for demo
feedback. GPIO Zero uses its mock factory explicitly in this mode, irrespective
of the shell's default factory setting.

For a fresh Pi that will eventually use physical outputs, install native build
prerequisites, then let `uv` install the Python driver:

```bash
sudo apt-get update
sudo apt-get install -y --no-install-recommends gcc swig python3-dev liblgpio-dev
make edge-setup-gpio
```

`make edge-setup-gpio` runs `uv sync --locked --extra gpio`; the optional Linux
driver is `lgpio`. Use this target for subsequent environment syncs on a hardware
deployment: plain `edge-setup` omits/removes the optional driver. No raw `pip` or
system-site-package injection is used. The unit uses `--no-sync`, so boot never
compiles or downloads packages. The Pi user must have GPIO device access; `admin`
already belongs to the `gpio` group. The service runs as `admin`, not root.

Once the hardware circuit is verified, change the Pi's private `edge/.env` to
`INDICATOR_MODE=gpio`, leave `MOCK_CAMERA=true`, and restart:

```bash
sudo systemctl restart cap-edge.service
curl -sS http://192.168.0.144:8001/health
curl -sS -X POST 'http://192.168.0.144:8001/quality?sample=demo-perfect'
curl -sS -X POST 'http://192.168.0.144:8001/quality?sample=demo-dark'
```

The first full check should light green and chirp; the second should light red
silently. Mock camera images can therefore test real indicators even while the
camera remains faulty. No real GPIO activation has been performed during this
implementation.

## HTTP telemetry and failures

`/health.indicators` reports mode, availability, state, `green_on`, `red_on`,
`tone_playing`, `success_tones_started`, associated `capture_id`, BCM pins, and any
driver error. Full-image JSON reports include an indicator snapshot too. Those
snapshots describe the command issued at capture time; poll the root health field
for current tone completion. Counts represent started commands, not measured
audible sounds. Mock mode is always labeled explicitly.

Driver initialization or playback failure releases outputs where possible and
reports `unavailable`; GPIO mode health becomes 503/degraded. Quality inspection
still returns its measured result, even if the feedback peripheral failed.
No unavailable physical output is reported as simulated success. HTTP capture
timing includes feedback scheduling, not waiting for the entire sound to finish.

## Verification record — 2026-10-29

- `make check` passed on laptop and Pi; no heavy inference packages were installed.
- All **47 tests passed** on both machines (Pi: 10.085 seconds). Tests use mock
  pins, covering the two pitches, automatic tone sequence, stale callback
  cancellation, LED changes, silent errors/rejections, disabled mode, shutdown,
  failure reporting, and API integration. No physical GPIO is opened by tests.
- The Pi installed locked `gpiozero` 2.0.1.post3 and optional `lgpio` 0.2.2.0.
  Native driver import passed without constructing a hardware factory.
- The deployed service restarted in explicit mock indicator mode. LAN verification
  passed all seven quality cases, captures, previews, capture IDs, and feedback
  decisions/counts. Preview/health requests did not replay tones.
- A separate LAN check verified real asynchronous timer completion in mock mode:
  success began the chirp, stopped automatically, and left green latched; a
  rejection then selected silent red. Reports live under ignored
  `edge/data/indicator-verification/`.

Hardware acceptance still requires observing both physical LEDs, hearing the
short chirp, confirming quiet rejection, and checking the wired shutdown state.
The broader Phase 5 recovery/load work remains separate.

## Primary references

- [Raspberry Pi GPIO electrical guidance](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#gpio-pins)
- [GPIO Zero LED and TonalBuzzer APIs](https://gpiozero.readthedocs.io/en/stable/api_output.html)
- [GPIO Zero pin factories and mock pins](https://gpiozero.readthedocs.io/en/stable/api_pins.html)
