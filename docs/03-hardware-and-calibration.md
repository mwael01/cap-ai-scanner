# Hardware Setup & Sensor Calibration Guide (`03-hardware-and-calibration.md`)

For the complete peripheral wiring schematics (acceptance LEDs, TMB12A05 active buzzer driver,
BCM12 scan box lighting switch, and 1.54" SPI ST7789 display), see the
[Hardware Peripherals Guide (18-hardware-peripherals.md)](18-hardware-peripherals.md) and
[indicator wiring guide (12-capture-indicators.md)](12-capture-indicators.md).

## 1. Hardware Bill of Materials (BOM)

| Component | Specification | Role in Prototype |
| :--- | :--- | :--- |
| **Edge Controller** | Raspberry Pi 3 Model B / B+ or Pi Zero 2 W (with 16GB+ MicroSD) | Non-Arduino Linux edge controller for image acquisition, pre-validation, and wireless IoT transfer. |
| **Optical Sensor** | Raspberry Pi 5MP Camera Module v1.3 (**OV5647** sensor, $2592 \times 1944$ native resolution) | Primary optical imaging sensor capturing A4 exam sheets. |
| **Camera Ribbon Cable** | Standard 15-pin CSI cable (or 22-pin adapter for Pi Zero 2 W) | High-bandwidth MIPI CSI-2 interface between camera and Pi. |
| **Overhead Stand / Rig** | Rigid L-frame or 4-pillar gantry ($30\text{ cm}$ height, $32 \times 24\text{ cm}$ A4 baseplate) | Maintains fixed, repeatable optical geometry and eliminates handheld motion blur. |
| **Diffused Illumination** | 5V White LED Strip switched via BCM12 (TIP122 Darlington + 1kΩ/10kΩ resistors) with matte diffuser | Provides uniform surface luminance ($<10\%$ variance) and eliminates pen ink glare; energized pre-capture. |
| **On-Device Display** | 1.54" IPS LCD ($240 \times 240$, Sitronix ST7789, SPI0 interface) | Provides real-time camera alignment, IP address, optical focus score, ArUco count, and instant OMR scores. |
| **Audio Feedback** | TMB12A05 5V active magnetic buzzer + 2N2222 NPN driver + 1N4148 diode on BCM23 | Synchronized 250 ms auditory pulse confirming scan acceptance or rejection. |
| **Visual Indicators** | 5mm Green (BCM24) and Red (BCM25) LEDs + shared 220 Ω resistor | Instant color-coded acceptance/rejection visual signaling. |
| **Power Supply** | 5V 2.5A–3A Micro-USB Power Supply (or high-capacity Power Bank for portability) | Powers the Raspberry Pi, display, and LED lighting strip on exhibition day. |

---

## 2. Mechanical & Optical Rig Geometry

### 2.1 Field of View (FoV) Calculation for OV5647
- **OV5647 Sensor Specs:**
  - Native still resolution: **$2592 \times 1944\text{ pixels}$** (4:3 aspect ratio).
  - Focal length: $f = 3.60\text{ mm}$.
  - Horizontal Field of View ($\text{HFoV}$): $\approx 53.5^\circ$.
  - Vertical Field of View ($\text{VFoV}$): $\approx 41.4^\circ$.
- **A4 Paper Dimensions:** $297\text{ mm} \times 210\text{ mm}$ (aspect ratio $1.414 : 1$).
- **Optimal Mounting Height ($H$):**
  - At **$H = 30.0\text{ cm}$** ($300\text{ mm}$), the camera covers an area of approximately **$302\text{ mm} \times 226\text{ mm}$**, fitting an entire A4 sheet with a comfortable $1\text{–}1.5\text{ cm}$ margin around the 4 corner ArUco markers.
  - **Effective Spatial Resolution:**
    $$\text{Resolution} = \frac{2592\text{ px}}{11.69\text{ inches (297 mm)}} \approx \mathbf{221\text{ DPI raw}} \quad (\ge 180\text{ DPI after homography warp})$$
    This easily exceeds our **Design Requirement #3 ($\ge 150\text{ DPI}$)**.

### 2.2 Critical Step: 5MP Lens Macro Focus Modification
By default, the OV5647 5MP camera lens is glued at factory infinity focus ($\sim 1\text{ m}$ to $\infty$). At $30\text{ cm}$, text and handwriting will look slightly soft unless adjusted:
1. Gently break the tiny drop of factory glue on the plastic lens barrel threads using tweezers or a 3D-printed lens spanner (taking care not to touch the glass element).
2. Place a printed calibration chart at exactly **$30.0\text{ cm}$** below the camera.
3. Unscrew (rotate **counter-clockwise**) the lens by approximately **$90^\circ\text{ to }150^\circ$ ($1/4\text{ to }3/8\text{ turn}$)** while watching the live **Focus Score (Laplacian Variance)** on the web dashboard until the score peaks.

---

## 3. Mandatory Sensor Calibration Procedures (Rubric Requirement)

The Capstone Guide explicitly states:
> *"Students must conduct and document sensor calibration."*

To impress the judges and earn full marks on sensing and measurements, we perform and document **three rigorous optical sensor calibrations** using `notebooks/01_sensor_calibration.ipynb` and expose them live on the UI.

### Calibration 1: Focus / Sharpness vs. Stand Distance Curve (Axial Calibration)
- **Objective:** Mathematically determine the exact stand height $H$ that maximizes optical sharpness after macro lens tuning.
- **Metric:** Variance of the image Laplacian:
  $$\text{Focus Score} = \text{Var}(\nabla^2 I) = \frac{1}{N}\sum_{x,y} \left(\nabla^2 I(x,y) - \mu_{\nabla^2 I}\right)^2$$
- **Procedure:**
  1. Position the camera at heights $H \in \{15, 20, 25, 28, 30, 32, 35, 40, 45\}\text{ cm}$ above a high-contrast resolution test target.
  2. Record 5 frames at each height and compute the mean and standard deviation of $\text{Var}(\nabla^2 I)$ and effective $\text{DPI}$.
  3. Plot the bell-shaped calibration curve showing peak sharpness ($\text{Focus Score} > 150$) at $H = 30.0\text{ cm}$ and lock the physical stand at that height.

### Calibration 2: Intrinsic Camera Matrix & Lens Distortion Calibration (Spatial Calibration)
- **Objective:** Measure and correct radial ($k_1, k_2, k_3$) and tangential ($p_1, p_2$) barrel distortion inherent to the wide $3.6\text{ mm}$ OV5647 lens so that ROI boxes align with sub-millimeter precision.
- **Metric:** Mean Reprojection Error (in pixels, target **$< 0.35\text{ px}$**).
- **Procedure:**
  1. Print a standard **$9 \times 6$ OpenCV Checkerboard** ($25\text{ mm}$ square size) on rigid matte cardstock.
  2. Capture $15\text{–}20$ images at varying angles and positions under the stand.
  3. Run `cv2.findChessboardCorners` and `cv2.calibrateCamera` to compute the intrinsic camera matrix $K$ and distortion vector $D$:
     $$K = \begin{bmatrix} f_x & 0 & c_x \\ 0 & f_y & c_y \\ 0 & 0 & 1 \end{bmatrix}, \quad D = [k_1, k_2, p_1, p_2, k_3]$$
  4. Save `camera_calibration.npz` in `edge/calibration/` (undistortion runs on the Pi) and apply `cv2.undistort()` prior to ArUco detection.

### Calibration 3: Radiometric & Illumination Uniformity Calibration
- **Objective:** Eliminate directional shadows and uneven lighting across the A4 surface so OMR thresholding and handwriting contrast remain invariant to ambient room light.
- **Metric:** Illumination Uniformity Index ($U_{\text{illum}}$):
  $$U_{\text{illum}} = \left(1 - \frac{\sigma_L}{\mu_L}\right) \times 100\% \quad (\text{Target: } \ge 90\%, \text{ i.e., } \text{CoV} < 10\%)$$
  where $\mu_L$ and $\sigma_L$ are the mean and standard deviation of luminance across a $16$-zone grid on a blank white reference sheet.
- **Procedure:**
  1. Capture a reference frame of a clean matte white A4 sheet ($I_{\text{ref}}$) under the LED rig.
  2. Compute the flat-field gain map $G(x,y) = \frac{\max(I_{\text{ref}})}{I_{\text{ref}}(x,y)}$ and apply **CLAHE** (Contrast Limited Adaptive Histogram Equalization, `clipLimit=2.0, tileGridSize=(8,8)`).
  3. Document the before-and-after 3D surface luminance heatmap in the calibration notebook and dashboard.

---

## 4. Raspberry Pi Edge Memory & Performance Tuning

Because the Raspberry Pi 3B / 3B+ / Zero 2 W has only **512 MB to 1 GB of RAM**:
1. **Use Raspberry Pi OS Lite (64-bit or 32-bit Bookworm/Bullseye Headless):** Running without the desktop GUI (`LXDE`/`Wayland`) saves $\sim 300\text{ MB}$ of RAM.
2. **GPU Memory Split:** Set `gpu_mem=128` in `/boot/config.txt` (or `cma-256` on Bookworm `libcamera` overlay) so the 5MP still buffer never runs out of CMA memory.
3. **Zero Heavy Imports on Edge:** Only `picamera2` (or `rpicam-still`), `numpy`, `opencv-python-headless`, and `fastapi` run on the Pi. Total memory footprint of the edge agent stays under **$120\text{ MB}$**.
