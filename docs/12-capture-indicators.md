# Capture Acceptance Indicators — Phase 4 Extension

The user requested one green LED, one red LED, and a short success sound, and
confirmed the buzzer is passive and unmarked. Software, simulated tones, and
physical LED feedback are verified. **Physical buzzer acceptance is pending.**
The Pi currently uses `INDICATOR_MODE=gpio` with `BUZZER_ENABLED=false`: real LEDs
are driven, while the buzzer pin is neither claimed nor driven.
The user confirmed BCM wiring: green on GPIO24 (physical 18), red on GPIO25
(physical 22), and buzzer on GPIO23 (physical 16). The Pi's private configuration
has been updated accordingly. The LEDs share a resistor in their common ground
return with a confirmed **220 Ω resistor**. The buzzer is connected directly
between GPIO23 and ground; its type/current/voltage ratings remain unidentified.

## LED wiring

Small indicator LEDs can be driven from the Pi's 3.3 V GPIO outputs with current
limiting. Separate resistors are the preferred general wiring; the current shared
resistor arrangement is described below. Do not connect a bare LED directly across
GPIO and ground. A **680 Ω resistor per LED** is a conservative starting point for
ordinary low-current red/green indicators. For example, with a 2.0 V forward drop,
current is approximately `(3.3 - 2.0) / 680 = 1.9 mA`. Confirm the LED's ratings;
high-power LEDs need a separate driver.

Shut down and disconnect Pi power before changing wiring. The user's selected
connections on the 40-pin header (BCM numbers and physical positions differ):

| Function | BCM GPIO | Physical pin | Connection |
| --- | ---: | ---: | --- |
| Green LED | 24 | 18 | Green anode (+); cathode (−) joins shared LED resistor return |
| Red LED | 25 | 22 | Red anode (+); cathode (−) joins shared LED resistor return |
| Passive buzzer PWM | 23 | 16 | Directly connected to buzzer; GPIO remains an input with buzzer disabled |
| Common ground | — | 6 (example) | Shared LED resistor return and buzzer ground; any Pi GND pin is suitable |

The reported LED circuit is:

```text
GPIO24 → green LED → ┐
                    ├→ shared 220 Ω resistor → GND
GPIO25 → red LED   → ┘
```

A shared resistor can limit the LED current in this mutually exclusive indicator
application. With a typical 2.0 V LED drop, the user's 220 Ω resistor gives about
`(3.3 - 2.0) / 220 = 5.9 mA` with one LED on. The controller turns both outputs
off before lighting one, and never intentionally lights both. Separate resistors
remain the preferred general wiring, especially for independent or simultaneous
LED operation. The user confirmed both physical LEDs lit in the correct order.

On standard new LEDs, the longer leg is usually the anode; the flat side of the
body marks the cathode. Check the part if its legs have been trimmed. These
connections use active-high outputs. GPIO pins are not 5 V tolerant; keep any
5 V buzzer power separate from the GPIO control signal.

## Passive buzzer wiring

Passive buzzers require an alternating signal; steady HIGH does not create a
controlled musical tone. The software generates a 50% duty-cycle PWM signal.
An active buzzer is a different part and is not supported by this tone driver.
The current unmarked, directly connected buzzer is disabled because its electrical
load has not been established. A low-current piezo element and a magnetic coil
buzzer can have different GPIO drive requirements; do not infer ratings from the
word "passive" alone.

For the currently unidentified buzzer, use an appropriate transistor driver rather
than assuming GPIO can supply its operating current. For a two-pin part, the
typical low-side arrangement is:

```text
GPIO23 → control resistor → transistor control
Buzzer + → supply within the buzzer's specified operating voltage range
Buzzer − → transistor switched terminal
Transistor ground terminal → shared Pi GND
```

An NPN circuit also needs a base-to-ground pull-down; a magnetic/inductive buzzer
needs suitable flyback protection. Driver part, resistor values, supply, and pinout
must be selected from the actual buzzer/transistor specifications. A bare piezo
element and a three-pin buzzer module need different considerations. The user's
part identification is pending, so this is a topology, **not a finalized buzzer
wiring instruction**. Keep `BUZZER_ENABLED=false` until its electrical requirements
and wiring are established. LEDs can use `gpio` mode independently of the buzzer.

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
The buzzer column above applies only with `BUZZER_ENABLED=true`. With it false,
accepted images still light green but start no tone and do not claim the buzzer
GPIO, including during startup/shutdown.

## Modes, configuration, and installation

`INDICATOR_MODE` is independent of `MOCK_CAMERA`:

- `disabled` (source default): no GPIO factory is opened; no feedback is driven.
- `mock`: GPIO Zero mock PWM pins simulate LEDs and tones without physical GPIO.
- `gpio`: GPIO Zero's explicit local `LGPIOFactory`; no silent mock fallback.

Source defaults in `edge/.env.example` remain BCM 17, 27, and 18; pins must be
distinct. The current Pi overrides them for the user's wiring. Its private
configuration now includes:

```dotenv
INDICATOR_MODE=gpio
GREEN_LED_PIN=24
RED_LED_PIN=25
BUZZER_PIN=23
BUZZER_ENABLED=false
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

The Pi already runs `INDICATOR_MODE=gpio` with `MOCK_CAMERA=true` and the buzzer
disabled. To demonstrate real LED feedback using demo sheets:

```bash
sudo systemctl restart cap-edge.service
curl -sS http://192.168.0.144:8001/health
curl -sS -X POST 'http://192.168.0.144:8001/quality?sample=demo-perfect'
curl -sS -X POST 'http://192.168.0.144:8001/quality?sample=demo-dark'
```

The first full check lights green; the second lights red. Both are silent with
the current disabled buzzer. Once its circuit is established, set
`BUZZER_ENABLED=true` and restart to add the success chirp. Mock camera images can
test real indicators even while the physical camera remains faulty.

## HTTP telemetry and failures

`/health.indicators` reports mode, availability, state, `green_on`, `red_on`,
`tone_playing`, `buzzer_enabled`, `success_tones_started`, associated `capture_id`, BCM pins, and any
driver error. Full-image JSON reports include an indicator snapshot too. Those
snapshots describe the command issued at capture time; poll the root health field
for current tone completion. Counts represent started commands, not measured
audible sounds. Mock mode is always labeled explicitly.

Driver initialization or playback failure releases outputs where possible and
reports `unavailable`; GPIO mode health becomes 503/degraded. Quality inspection
still returns its measured result, even if the feedback peripheral failed.
No unavailable physical output is reported as simulated success. HTTP capture
timing includes feedback scheduling, not waiting for the entire sound to finish.

## Initial simulated verification — 2026-10-29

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

At that initial deployment, physical LED and buzzer acceptance were still pending.
The updated record below completes the LED check. Buzzer testing and broader
Phase 5 recovery/load work remain separate.

### Updated wiring and physical LED verification

The user subsequently confirmed BCM GPIO24/25/23, a shared 220 Ω LED resistor,
and the directly connected, unmarked buzzer. A standalone native GPIO test drove
green for three seconds, then red for three seconds, twice, and released both.
GPIO readback matched each requested state; the user confirmed both LEDs lit in
the correct order. GPIO23 was never requested by that test.

The `BUZZER_ENABLED` option was added so actual LED feedback can operate without
claiming or driving the unidentified buzzer. All **49 tests pass on laptop and Pi**
(Pi: 10.573 seconds), including assertions that a disabled buzzer is never
constructed/claimed and custom pins select the correct LEDs. The deployed source
was verified before activating LED-only GPIO mode.

Seven LAN demo cases passed with native GPIO feedback and zero tones started.
After an accepted image, `pinctrl get 23-25` showed GPIO23 as input/low, GPIO24 as
output/high, and GPIO25 as output/low. The service remained active with zero
restarts. The report is under ignored
`edge/data/indicator-verification/led-only-seven-cases.json`.

Physical LED acceptance is complete; buzzer identification/driver selection and
physical tone testing remain pending. The earlier 47-test record above describes
the original fully simulated indicator deployment.

## Primary references

- [Raspberry Pi GPIO electrical guidance](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#gpio-pins)
- [GPIO Zero LED and TonalBuzzer APIs](https://gpiozero.readthedocs.io/en/stable/api_output.html)
- [GPIO Zero pin factories and mock pins](https://gpiozero.readthedocs.io/en/stable/api_pins.html)
