# Hardware Peripheral Expansion — Milestone 7.8 Specification (`18-hardware-peripherals.md`)

This document defines the circuit schematics, pin mappings, operational sequences,
and integration plans for the **three hardware peripherals** added to the Raspberry Pi
edge node:
1. **Transistor-Driven Audio Feedback (TMB12A05 Active Buzzer on BCM23)**.
2. **Scan Box Illumination (5V 5-LED Parallel Array / LED Strip Switched via BCM12 + TIP122)**.
3. **On-Device Status & Grading Display (1.54" SPI ST7789 $240 \times 240$ IPS LCD)**.

---

## 1. Complete 40-Pin GPIO Header Mapping

All peripherals operate concurrently without pin collisions on the 40-pin Raspberry Pi
header (Raspberry Pi 3B / 3B+ / Zero 2 W):

| BCM GPIO | Physical Header Pin | Peripheral Function | Hardware Component / Driver | Electrical Characteristics |
| :---: | :---: | :--- | :--- | :--- |
| **—** | **Pin 1** | 3.3V Logic Power | ST7789 VCC & BLK Backlight | 3.3V DC rail ($\le 50\text{ mA}$) |
| **—** | **Pin 2 / 4** | 5.0V Power Rail | Buzzer (+) & 5-LED Array / LED Strip (+) | 5V DC rail (from Pi power input) |
| **—** | **Pin 6, 9, 14, 20, 25** | System Ground (GND) | Common ground return | Shared direct GND plane |
| **BCM 8** | **Pin 24** | SPI0 Chip Select 0 (`CE0`) | ST7789 Display `CS` | 3.3V active-low SPI select |
| **BCM 10** | **Pin 19** | SPI0 Master-Out-Slave-In (`MOSI`) | ST7789 Display `SDA` / `MOSI` | 3.3V high-speed serial data |
| **BCM 11** | **Pin 23** | SPI0 Serial Clock (`SCLK`) | ST7789 Display `SCL` / `CLK` | 3.3V high-speed clock ($\le 40\text{ MHz}$) |
| **BCM 12** | **Pin 32** | **Scan Box Illumination Switch** | **TIP122 NPN Darlington Base** | 3.3V active-high switch ($\approx 1.9\text{ mA}$) |
| **BCM 17** | **Pin 11** | Display Hardware Reset (`RST`) | ST7789 Display `RES` / `RST` | 3.3V active-low reset |
| **BCM 23** | **Pin 16** | **Audio Acceptance Buzzer** | **2N2222 NPN Driver Base** | 3.3V active-high pulse ($\approx 2.6\text{ mA}$) |
| **BCM 24** | **Pin 18** | *Unassigned / Free* | *Retired (discrete LEDs replaced by ST7789 display)* | GPIO line unconfigured / pulled down |
| **BCM 25** | **Pin 22** | *Unassigned / Free* | *Retired (discrete LEDs replaced by ST7789 display)* | GPIO line unconfigured / pulled down |
| **BCM 27** | **Pin 13** | Display Data/Command Select (`DC`) | ST7789 Display `DC` | 3.3V logic (Low = Command, High = Data) |

```text
Raspberry Pi 40-Pin Header Layout
========================================================================
             +3.3V Power (Pin 1)  [●] [●]  +5.0V Power (Pin 2) -> Buzzer/Light (+)
         GPIO 2 (I2C1 SDA) (Pin 3)  [ ] [●]  +5.0V Power (Pin 4)
         GPIO 3 (I2C1 SCL) (Pin 5)  [ ] [●]  GND (Pin 6)
            GPIO 4 (GPCLK0) (Pin 7) [ ] [ ]  GPIO 14 (UART TXD) (Pin 8)
                        GND (Pin 9) [●] [ ]  GPIO 15 (UART RXD) (Pin 10)
    ST7789 RES <- GPIO 17 (Pin 11)  [●] [ ]  GPIO 18 (PCM CLK) (Pin 12)
     ST7789 DC <- GPIO 27 (Pin 13)  [●] [●]  GND (Pin 14)
                   GPIO 22 (Pin 15) [ ] [●]  GPIO 23 (Pin 16) -> Buzzer NPN Base
             +3.3V Power (Pin 17)   [ ] [ ]  GPIO 24 (Pin 18) [Free / Retired LED]
   ST7789 MOSI <- GPIO 10 (Pin 19)  [●] [●]  GND (Pin 20)
                   GPIO 9 (Pin 21)  [ ] [ ]  GPIO 25 (Pin 22) [Free / Retired LED]
   ST7789 SCLK <- GPIO 11 (Pin 23)  [●] [●]  GPIO 8 (Pin 24) -> ST7789 CS
                       GND (Pin 25) [●] [ ]  GPIO 7 (Pin 26)
                   GPIO 0 (Pin 27)  [ ] [ ]  GPIO 1 (Pin 28)
                   GPIO 5 (Pin 29)  [ ] [●]  GND (Pin 30)
                   GPIO 6 (Pin 31)  [ ] [●]  GPIO 12 (Pin 32) -> TIP122 Light Base
                   GPIO 13 (Pin 33) [ ] [●]  GND (Pin 34)
                   GPIO 19 (Pin 35) [ ] [ ]  GPIO 16 (Pin 36)
                   GPIO 26 (Pin 37) [ ] [ ]  GPIO 20 (Pin 38)
                       GND (Pin 39) [●] [ ]  GPIO 21 (Pin 40)
========================================================================
```

---

## 2. Transistor-Driven Buzzer Subsystem (BCM23)

### 2.1 Electrical Characteristics & Safety Constraints
* **Buzzer Model:** TMB12A05 active magnetic buzzer (nominal 5V DC, operating current up to $30\text{ mA}$).
* **Pi GPIO Limit:** Maximum safe draw per pin is $16\text{ mA}$; direct drive overcurrent risks damaging the Broadcom SoC GPIO pad.
* **Inductive Back-EMF:** When switched off abruptly, the buzzer's internal electromagnetic coil generates an inductive reverse voltage spike ($> 30\text{V}$), requiring an anti-parallel diode clamp.
* **Driver Circuit:** A low-side NPN transistor switch (2N2222 / P2N2222A) provides galvanic buffer separation between the 3.3V GPIO pin and the 5V power rail.

### 2.2 Circuit Schematic
```text
Raspberry Pi 5V Rail (Physical Pin 2 or 4)
       │
       ├─────────────────────────┐
       │                         │
    ┌──┴──┐                  ┌───┴───┐
    │  +  │                  │Cathode│ (Striped band)
    │     │ TMB12A05         │ 1N4148│
    │  −  │ (Active Buzzer)  │ Anode │
    └──┬──┘                  └───┬───┘
       │                         │
       ├─────────────────────────┘
       │
       ▼ Collector (C)
    ┌─────┐
B ──┤ NPN │ (2N2222 / P2N2222A)
    └─────┘
       │ Emitter (E)
       ▼
Raspberry Pi GND (Physical Pin 6)


GPIO 23 (Physical Pin 16) ───[ 1 kΩ ]───┬───► Transistor Base (B)
                                        │
                                     [ 10 kΩ ]
                                        │
                                       GND (Physical Pin 6)
```

### 2.3 Resistor & Diode Roles
1. **$1\text{ k}\Omega$ Base Resistor:** Limits current flowing from BCM23 into the transistor base to:
   $$I_B = \frac{3.3\text{V} - 0.7\text{V}}{1000\,\Omega} = 2.6\text{ mA}$$
   This drives the 2N2222 into full saturation ($V_{CE(\text{sat})} \approx 0.1\text{–}0.2\text{V}$) while remaining safely below the $16\text{ mA}$ GPIO limit.
2. **$10\text{ k}\Omega$ Base Pull-Down:** Weakly holds the base at 0V during Pi bootup, rebooting, or when GPIO23 is in high-impedance (floating) mode, preventing erratic clicking or hum.
3. **1N4148 Fast Flyback Diode:** Connected across the buzzer terminals in reverse bias. When the transistor switches OFF, collapsing coil flux discharges safely through the forward-biased diode loop, clamping collector voltage to $\approx 5.7\text{V}$.

---

## 3. Scan Box Illumination Subsystem (BCM12)

### 3.1 Illumination Design Goals
* **Target Metric:** Radiometric Uniformity $U_{\text{illum}} \ge 90\%$ (Coefficient of Variation $\text{CoV} < 0.10$) across the A4 sheet.
* **Behavior:** Eliminates ambient room shadows and paper grain variation, and provides steady light during live preview, auto-capture, calibration, and on-demand scans.
* **Thermal & Power Efficiency:** Keeps illumination OFF when idle, energizing automatically only while a capture, calibration test, auto-capture session, live preview viewer, or manual override holds a lighting lease.

### 3.2 Power Switch Circuit (TIP122 Darlington NPN + 5 Parallel White LEDs)
The scan box illumination load is switched on the low side using a **TIP122 NPN Darlington Power Transistor** (rated 100V, 5A, TO-220 package; **TIP132** 100V/8A is an identical `B-C-E` drop-in alternative).

**TO-220 Pinout (facing printed text, metal tab in back, legs down):** `Pin 1 (Left) = Base`, `Pin 2 (Center, connected to metal tab) = Collector`, `Pin 3 (Right) = Emitter`. Keep the live Collector metal tab insulated from GND, +5V, and Pi metal shields.

```text
Raspberry Pi +5V Rail (Physical Pin 2 or Pin 4)
  │
  ├─────────────┬─────────────┬─────────────┬─────────────┐
  │             │             │             │             │
[68 Ω]        [68 Ω]        [68 Ω]        [68 Ω]        [68 Ω]   (Production: 5× 68 Ω or 100 Ω 1/4W,
  │             │             │             │             │       one resistor per LED branch;
  ▼ (+) Anode   ▼ (+)         ▼ (+)         ▼ (+)         ▼ (+)   or bench-test 220 Ω || 1 kΩ || 1 kΩ)
 LED 1         LED 2         LED 3         LED 4         LED 5   (5mm White LEDs, Vf ≈ 3.0–3.2V)
  │ (−) Cath.   │ (−)         │ (−)         │ (−)         │ (−)
  │             │             │             │             │
  └─────────────┴─────────────┴──────┬──────┴─────────────┘
                                     │
                                     ▼ Collector (Pin 2 / Center)
                                 ┌────────┐
Raspberry Pi GPIO 12 ───[ 1 kΩ ]─┬─►(1)   │  TIP122 (TO-220 NPN Darlington)
(Physical Pin 32)                │  Base  │  (TIP132 drop-in compatible)
                                 │ └──────┘
                             [ 10 kΩ ] │ Emitter (Pin 3 / Right)
                                 │     │
Raspberry Pi GND ────────────────┴─────┴──► Pi GND (Physical Pin 6, 30, or 34)
```

*Drop-In 5V LED Strip Option:* A 5V white LED strip (with built-in SMD current-limiting resistors) connects directly between `+5V` and **TIP122 Collector (Pin 2)** using the exact same `1 kΩ` / `10 kΩ` base driver stage.

### 3.3 Electrical Calculations & Component Notes
* **Transistor:** TIP122 (Pin 1 = Base, Pin 2 = Collector + tab, Pin 3 = Emitter); TIP132 is a direct drop-in.
* **Base Drive Resistors (Permanent):**
  * **$1\text{ k}\Omega$ (1/4 W) series resistor on BCM12:** Because TIP122 is a Darlington pair ($V_{BE(\text{on})} \approx 1.4\text{ V}$), GPIO current is:
    $$I_{\text{GPIO}} = \frac{3.3\text{ V} - 1.4\text{ V}}{1000\,\Omega} \approx 1.9\text{ mA}$$
    Subtracting $\approx 0.14\text{ mA}$ through the $10\text{ k}\Omega$ pull-down leaves $I_B \approx 1.76\text{ mA}$, saturating TIP122 cleanly well past $400\text{ mA}$ while staying safely below the $16\text{ mA}$ Pi GPIO limit.
  * **$10\text{ k}\Omega$ (1/4 W) pull-down from Base to GND:** Reinforces TIP122's internal bleed resistor to guarantee the LEDs stay dark on boot, reboot, and shutdown.
* **LED Branch Sizing (5V Rail, $V_{CE(\text{sat})} \approx 0.8\text{ V}$, White LED $V_f \approx 3.1\text{ V}$):**
  * Voltage across each branch resistor: $V_R = 5.0 - 3.1 - 0.8 = 1.1\text{ V}$.
  * **Recommended Production (`5× 68 Ω` 1/4 W):** $\approx 16\text{ mA}$ per LED ($\approx 80\text{ mA}$ total on Pi 5V rail, $\approx 64\text{ mW}$ on TIP122 — no heatsink needed). `5× 100 Ω` gives $\approx 11\text{ mA}$ per LED.
  * **Low-Current Bench Test (`220 Ω || 1 kΩ || 1 kΩ ≈ 153 Ω` shared):** Caps total load at $\approx 8.5\text{ mA}$ ($\approx 1.7\text{ mA}$/LED, safe for initial hardware bring-up before installing individual `68 Ω` resistors).
  * **Optical Diffusion:** Space the 5 LEDs evenly around the scan-box perimeter behind a matte diffuser (tracing paper or frosted acrylic 2–3 cm below the domes) to eliminate narrow-beam hotspots and pass `QUALITY_MAX_ILLUMINATION_CV=0.10`.
* **Alternative (Logic-Level N-MOSFET):** If an **IRLZ44N** or **FQP30N06L** is used instead of a TIP122, connect BCM12 to the Gate through a $220\,\Omega$ inrush resistor with the same $10\text{ k}\Omega$ pull-down to GND.

### 3.4 Operational Lifecycle (Lease-Based Smart Lighting)
`LightingController` tracks concurrent named holders (`manual`, `auto_capture`, `preview:<id>`, `capture:<id>`, `pulse`) so BCM12 stays HIGH whenever any active workflow needs illumination and turns LOW automatically when the last holder releases:

* **Live Preview (`/preview/stream`, physical `/preview`):** Holds `preview:<id>` while viewers are connected when `LIGHTING_ON_PREVIEW=true` (default), releasing immediately on HTTP disconnect.
* **Auto-Capture (`Scanner`):** Holds `auto_capture` while automatic paper detection is enabled when `LIGHTING_ON_AUTO_CAPTURE=true` (default), releasing on pause or shutdown.
* **Captures, Camera Test & Calibration (`/capture`, `/quality`, `/grade`, `/camera/test`, `/calibration/.../samples`):** Uses `illuminate()` (`capture:<id>` with `LIGHTING_WARMUP_MS=80` when transitioning from OFF; skips warmup sleep and preserves steady holds when already ON).
* **Manual Dashboard Override (`POST /peripherals/test`):** `on` holds `manual`, `pulse` fires a timed 0.5s pulse, and `off` clears all active holds (`force=True`) so the operator can always switch the light off immediately.

```mermaid
sequenceDiagram
    autonumber
    participant Client as Web / API Client
    participant API as Edge API (/capture, /grade, /camera/test)
    participant Light as BCM12 LightingController (Holders)
    participant Cam as Camera (USB / rpicam)
    participant Screen as ST7789 Display

    Client->>API: POST /capture (or /grade)
    API->>Screen: Render "CAPTURING..." status screen
    API->>Light: illuminate() -> hold("capture:<id>")
    Note over Light,Cam: Waits LIGHTING_WARMUP_MS (80 ms) only if transitioning OFF -> ON
    API->>Cam: Trigger still acquisition
    Cam-->>API: JPEG bytes received
    API->>Light: release("capture:<id>") -> OFF if no steady holders remain
    API->>Screen: Render "ANALYZING..." quality status
```

---

## 4. On-Device Status & Grading Display Subsystem (1.54" SPI ST7789)

### 4.1 Display Specifications
* **Display Technology:** 1.54-inch IPS LCD, Wide Viewing Angle ($178^\circ$).
* **Resolution:** $240 \times 240\text{ pixels}$, 65K Full RGB Colors.
* **Driver IC:** Sitronix ST7789V.
* **Bus Interface:** 4-Wire Serial Peripheral Interface (SPI0). Diagnose at 1 MHz;
  the conservative software default is 8 MHz. A physical speed pass is required.
* **Power Supply:** 3.3V DC via Pin 1 ($\le 40\text{ mA}$ with backlight active).

### 4.2 Software Rendering Pipeline
The edge display pipeline renders state transitions directly using Python Pillow (PIL)
and writes raw framebuffers over `/dev/spidev0.0`:

```text
[Edge Event / Telemetry]
        │
        ▼
[Pillow RGB Canvas (240x240)] ──► [RGB565 Byte Conversion] ──► [Linux SPI0] ──► [ST7789 LCD]
```

### 4.3 On-Screen Display State Machine

```mermaid
stateDiagram-v2
    [*] --> Standby: Boot & Service Online
    Standby --> Capturing: POST /capture or /grade
    Capturing --> QualityCheck: Frame Received
    QualityCheck --> ScanAccepted: Quality Passed (Sharpness >= 120, ArUco 4/4)
    QualityCheck --> ScanRejected: Quality Failed (Blur / Dark / Marker Missing)
    ScanAccepted --> GradingComplete: Local OMR Scored
    GradingComplete --> Standby: Timeout (5.0s) or New Scan
    ScanRejected --> Standby: Timeout (5.0s) or New Scan
```

1. **Screen 1 — Standby / Alignment Mode:**
   * Header: System title (`CAP-AI SCANNER`).
   * Network Pill: Current LAN IP address (e.g., `192.168.0.144:8001`) and host status.
   * Visual Alignment Guide: Bounding box showing placement target.
   * Footer: Ready prompt (`PLACE EXAM SHEET`).
2. **Screen 2 — Capturing & Lighting Mode:**
   * Lighting indicator icon showing LED strip energized.
   * Exposure countdown badge.
3. **Screen 3 — Quality Telemetry Mode:**
   * Real-time focus score (`Focus: 148.2 Var` vs `Threshold: 120.0`).
   * Marker detection count (`ArUco: 4/4 IDs [0, 1, 2, 3]`).
   * Illumination CoV pill (`CoV: 0.06`).
4. **Screen 4 — Result & Grading Screen:**
   * **If Accepted:** Solid green header banner (`SCAN ACCEPTED`), student ID/name badge, and instant local score readout (e.g., `Score: 9/10 (90%) | MCQ: 5/5 | T/F: 4/5`).
   * **If Rejected:** High-contrast red alert banner (`SCAN REJECTED`), specific cause pill (`BLURRY` or `MARKER 2 MISSING`), and clear actionable student guidance (`HOLD PAGE STILL`).

---

## 5. Milestone 7.8 Implementation & Acceptance Gate Plan

### 5.1 Deliverables
1. **Retire Discrete LED Feedback (BCM24 & BCM25 Removal):**
   * Deprecate discrete green/red LED hardware indicators and remove associated breadboard components (LEDs and shared 220 Ω resistor).
   * Refactor edge indicator service (`indicators.py` / `config.py`): remove discrete LED pin drive logic and migrate all visual signaling exclusively to the 1.54" ST7789 display.
   * Free up BCM24 (Pin 18) and BCM25 (Pin 22) for future expansion.
2. **Buzzer Activation (Audio Feedback):**
   * Enable `BUZZER_ENABLED=true` in `edge/.env`.
   * Verify synchronized single-pulse audible feedback ($250\text{ ms}$) on accepted scans and error patterns via the 2N2222 transistor driver on BCM23.
3. **Scan Box Lighting Module (`edge/edge_node/lighting.py`):**
   * Configurable settings: `LIGHTING_PIN=12`, `LIGHTING_WARMUP_MS=80`, `LIGHTING_ON_PREVIEW=true`, `LIGHTING_ON_AUTO_CAPTURE=true`.
   * Integrated across `/capture`, `/quality`, `/grade`, `/camera/test`, `/calibration/.../samples`, `/preview/stream`, and `Scanner` auto-capture using named lighting holds.
   * Added to `reset_outputs.py` for guaranteed low-state cleanup on system stop or crash.
4. **Display Driver & UI Engine (`edge/edge_node/display.py`):**
   * Background display task decoupled from capture timing (prevents SPI drawing from blocking $< 1.0\text{s}$ grading).
   * Standby, capture, quality, and score screens rendered with Pillow.
   * Serves as the primary high-visibility visual feedback mechanism, replacing simple blink patterns with rich full-screen color-coded states and metrics.
   * Graceful fallback when SPI is disabled or display is disconnected.
5. **Diagnostic & Self-Test Suite:**
   * `make edge-peripherals-test`: CLI command to test buzzer beep, LED strip pulse, and display test pattern on physical hardware.
   * Unit tests exercising mock modes for display, lighting, and buzzer without requiring physical SPI or GPIO.

### 5.2 Acceptance Criteria
* **Feedback Architecture:** Visual feedback is rendered entirely on the ST7789 display ($240 \times 240$ IPS LCD), paired with synchronized acoustic beeps from the BCM23 buzzer; discrete LEDs on BCM24/BCM25 are fully disconnected and unasserted.
* **Audio:** Buzzer emits a clean, audible $250\text{ ms}$ tone without loading the Pi GPIO pad or inducing voltage drops on the 3.3V rail.
* **Lighting:** BCM12 energizes the LED strip immediately before exposure, stabilizes illumination across the sheet, and switches off immediately after capture.
* **Display:** Render state changes on a background worker. Record actual latency
  and memory during physical acceptance; 60 FPS is not established. See
  [display wiring and initialization diagnostics](22-display-diagnostics.md).
* **Reliability:** All existing 108 tests pass on both laptop and Raspberry Pi. Unsupervised service stop or reboot leaves BCM12 and BCM23 low with pull-down bias.
