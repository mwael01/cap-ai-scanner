# Hardware Peripheral Expansion — Milestone 7.8 Specification (`18-hardware-peripherals.md`)

This document defines the circuit schematics, pin mappings, operational sequences,
and integration plans for the **three hardware peripherals** added to the Raspberry Pi
edge node:
1. **Transistor-Driven Audio Feedback (TMB12A05 Active Buzzer on BCM23)**.
2. **Pre-Capture Scan Box Illumination (5V LED Strip Switched via BCM12)**.
3. **On-Device Status & Grading Display (1.54" SPI ST7789 $240 \times 240$ IPS LCD)**.

---

## 1. Complete 40-Pin GPIO Header Mapping

All peripherals operate concurrently without pin collisions on the 40-pin Raspberry Pi
header (Raspberry Pi 3B / 3B+ / Zero 2 W):

| BCM GPIO | Physical Header Pin | Peripheral Function | Hardware Component / Driver | Electrical Characteristics |
| :---: | :---: | :--- | :--- | :--- |
| **—** | **Pin 1** | 3.3V Logic Power | ST7789 VCC & BLK Backlight | 3.3V DC rail ($\le 50\text{ mA}$) |
| **—** | **Pin 2 / 4** | 5.0V Power Rail | Buzzer (+) & LED Strip (+) | 5V DC rail (from Pi power input) |
| **—** | **Pin 6, 9, 14, 20, 25** | System Ground (GND) | Common ground return | Shared direct GND plane |
| **BCM 8** | **Pin 24** | SPI0 Chip Select 0 (`CE0`) | ST7789 Display `CS` | 3.3V active-low SPI select |
| **BCM 10** | **Pin 19** | SPI0 Master-Out-Slave-In (`MOSI`) | ST7789 Display `SDA` / `MOSI` | 3.3V high-speed serial data |
| **BCM 11** | **Pin 23** | SPI0 Serial Clock (`SCLK`) | ST7789 Display `SCL` / `CLK` | 3.3V high-speed clock ($\le 40\text{ MHz}$) |
| **BCM 12** | **Pin 32** | **Scan Box Illumination Switch** | **TIP122 NPN Darlington Base** | 3.3V active-high switch ($\approx 2.6\text{ mA}$) |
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

## 3. Pre-Capture Scan Box Illumination Subsystem (BCM12)

### 3.1 Illumination Design Goals
* **Target Metric:** Radiometric Uniformity $U_{\text{illum}} \ge 90\%$ (Coefficient of Variation $\text{CoV} < 0.10$) across the A4 sheet.
* **Behavior:** Eliminates ambient room shadows and paper grain variation.
* **Thermal & Power Efficiency:** Keeps the high-output LED strip OFF during idle intervals to prevent heat buildup inside the scan box and reduce power consumption, pulsing ON only before image acquisition.

### 3.2 Power Switch Circuit (TIP122 Darlington NPN)
A high-output 5V white LED strip (30–50 cm length) draws between $300\text{ mA}$ and $1.2\text{ A}$. This load is switched using a **TIP122 NPN Darlington Power Transistor** (rated 100V, 5A, TO-220 package):

```text
Raspberry Pi 5V Rail (Physical Pin 2 or 4) ────────────► LED Strip Positive (+)
                                                          │
                                                      [LED STRIP]
                                                          │
                                                   LED Strip Negative (−)
                                                          │
                                                          ▼ Collector (Pin 2 / Center)
                                                      ┌────────┐
Raspberry Pi GPIO 12 ───────[ 1 kΩ Resistor ]───┬─────┤ TIP122 │ (TO-220 NPN)
(Physical Pin 32)                               │     └────────┘
                                             [ 10 kΩ ]    │ Emitter (Pin 3 / Right)
                                                │         │
Raspberry Pi GND (Physical Pin 6) ──────────────┴─────────┴──► Pi GND
```

### 3.3 Pinout & Components
* **Transistor:** TIP122 (Pin 1 = Base, Pin 2 = Collector, Pin 3 = Emitter).
* **Resistors:**
  * $1\text{ k}\Omega$ quarter-watt series resistor on BCM12 limits base drive current to $\approx 2.6\text{ mA}$.
  * $10\text{ k}\Omega$ pull-down from base to GND ensures the lighting remains dark on boot.
* **Alternative (Logic-Level N-MOSFET):** If an **IRLZ44N** or **FQP30N06L** is used instead of a TIP122, connect BCM12 to the Gate through a $220\,\Omega$ inrush resistor with the same $10\text{ k}\Omega$ pull-down to GND.

### 3.4 Operational Capture Sequence
To ensure optical stability, the edge service manages illumination through a non-blocking lifecycle:

```mermaid
sequenceDiagram
    autonumber
    participant Client as Web / API Client
    participant API as Edge API (/capture or /grade)
    participant Light as BCM12 Lighting Controller
    participant Cam as OV5647 Camera (rpicam-still)
    participant Screen as ST7789 Display

    Client->>API: POST /capture (or /grade)
    API->>Screen: Render "CAPTURING..." status screen
    API->>Light: Turn ON (BCM12 = HIGH)
    Note over Light,Cam: Warmup Delay: 80 ms (LED flux stabilization)
    API->>Cam: Trigger still acquisition (2592 x 1944)
    Cam-->>API: JPEG bytes received
    API->>Light: Turn OFF (BCM12 = LOW)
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
   * Configurable settings: `LIGHTING_PIN=12`, `LIGHTING_ENABLED=true`, `LIGHTING_WARMUP_MS=80`.
   * Integrated into `/capture`, `/quality`, and `/grade` pipelines.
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
