# Project Scope, Boundaries & Capstone Goal Limits (`01-scope-and-limits.md`)

## 1. Purpose of This Document

This project is a **Grade 12 Semester 1 STEM Capstone Prototype (2026–2027)** under **Pathway B (Educational Environment)**. It is **not** a commercial SaaS product requiring multi-year maintenance, enterprise security compliance, or arbitrary third-party integrations.

To ensure the team delivers a **100% functional, testable, reliable, and high-scoring prototype** by exhibition day, this document defines strict scope boundaries.

---

## 2. In-Scope (Core Capstone Deliverables)

### 2.1 Hardware & Sensing (Raspberry Pi Edge Node)
- **Single-Page Overhead Scanning Rig:** A portable stand (3D-printed, laser-cut wood/acrylic, or rigid foamboard) holding the **Raspberry Pi (3B/3B+/Zero 2 W)** and **5MP OV5647 Camera** at a fixed height (~$28\text{–}32\text{ cm}$) above a flat A4 sheet base with diffused LED strip illumination.
- **Macro Focus Calibration:** Manual adjustment of the 5MP OV5647 lens (~$1/4$ to $1/2$ counter-clockwise turn) to focus sharply at $30\text{ cm}$ instead of infinity.
- **Documented Sensor Calibration Suite:**
  1. **Intrinsic Camera Calibration:** OpenCV checkerboard calibration (`cv2.calibrateCamera`) to remove barrel/pincushion lens distortion and establish the pixel-to-millimeter ratio ($\text{DPI}$).
  2. **Focus/Sharpness vs. Distance Curve:** Quantitative plot of Laplacian variance ($\sigma^2_{\nabla^2 I}$) across stand heights from $15\text{ cm}$ to $45\text{ cm}$, proving optimal placement at $30\text{ cm}$.
  3. **Radiometric / Illumination Calibration:** Gray-card / white-sheet luminance uniformity mapping and CLAHE / white-balance correction under the LED rig.

### 2.2 Exam Sheet Template & Question Types
- **Standardized Single-Page A4 Template:** Custom printable PDF exam template featuring:
  - **4 Corner ArUco Markers** (`DICT_4X4_50`, IDs 0, 1, 2, 3) for deterministic homography alignment regardless of paper rotation or slight skew.
  - **Student ID Block:** 4-digit handwritten or OMR student ID box.
  - **Section A — Multiple Choice (OMR Bubbles):** 5–10 questions with choices A, B, C, D.
  - **Section B — True/False & Matching Grid:** 5 True/False or matching tick/cross boxes.
  - **Section C — Short Handwritten Answers:** 2–3 single-line boxes for English keywords, numbers, or short phrases.
  - **Section D — Multi-Line Essay / Paragraph Answer:** 1 structured multi-line box (3–5 lines) for an English conceptual explanation graded against a rubric.

### 2.3 Custom AI & Computer Vision Pipeline
- **Custom Model #1 (OMR & Grid Detection):** Custom-trained **YOLOv8n** (or lightweight CNN classifier) trained to classify marked, unmarked, and crossed-out bubbles/checkboxes, benchmarked against deterministic OpenCV pixel-density thresholding.
- **Custom Model #2 (English Handwriting Recognition):** Fine-tuned **TrOCR (`microsoft/trocr-base-handwritten` / `trocr-small-handwritten`)** or **CRNN** evaluated on IAM/EMNIST + a custom in-domain handwriting test set captured via the 5MP Pi camera.
- **Custom Model #3 (Automated Short-Answer & Essay Scoring):** Fine-tuned **DeBERTa-v3** or **Sentence-Transformers (SBERT)** regression/classification head trained on the **ASAP-AES / Mohler Short-Answer Dataset** to score student responses against the teacher's reference rubric and generate targeted feedback.
- **Rubric Proof ($\ge 80\%$ Accuracy):** Saved training curves, confusion matrices, F1 scores, and Quadratic Weighted Kappa (QWK) / Pearson correlation charts achieving **$\ge 85\%$ overall accuracy**.

### 2.4 Local Private Cloud & Exhibition Web UI
- **Wireless Edge-to-Cloud Communication:** Wi-Fi REST API between the Pi Edge Node and the Host Laptop ("Local Private Cloud").
- **SQLite Persistence:** Zero-configuration single-file database (`scanner.db`) storing exam keys, rubrics, scanned submissions, per-question breakdowns, and sensor calibration logs.
- **React + Tailwind Exhibition Dashboard:**
  - **Live Scanner & Telemetry Tab:** Triggers Pi capture (or file upload fallback), shows live stage latency (`capture_ms`, `warp_ms`, `ocr_ms`, `grading_ms`), sharpness score, and lighting uniformity.
  - **Annotated Grading Viewer:** Displays the warped exam sheet overlaid with color-coded bounding boxes (green = correct, yellow = partial, red = incorrect), extracted OCR text, rubric score breakdown, and constructive student feedback.
  - **Answer Key & Rubric Editor:** Allows judges to modify the answer key or essay rubric live and immediately observe the change in system output (satisfying the Capstone constraint: *"show the change in system outputs or states as a function of changing inputs"*).
  - **Calibration & Model Accuracy Showcase:** Built-in charts displaying the 4 measurable design requirements and $\ge 80\%$ accuracy proof.

---

## 3. Out-of-Scope (Explicit Non-Goals)

To prevent scope creep and wasted engineering hours, the following are **strictly excluded**:

| Excluded Feature | Why It Is Out of Scope | Capstone Alternative |
| :--- | :--- | :--- |
| **User Login / Auth / RBAC** | Zero value for capstone rubric; adds UI friction during exhibition demos. | Direct boots into the teacher/exhibition dashboard. |
| **Multi-Page Stapled Booklets / Mechanical Feeders** | Mechanical paper feeders jam easily and distract from AI/IT theme. | Single-sheet A4 manual placement under the overhead rig. |
| **Unstructured / Free-Form Blank Paper** | Detecting arbitrary layouts on lined notebook paper drops OCR accuracy below 80%. | Standardized A4 template with 4 corner ArUco markers and predefined ROI boxes. |
| **Arabic or Bilingual Handwriting** | Requires separate right-to-left OCR models and doubles training time. | **English-only** exams, handwriting, and essay rubrics. |
| **Heavy Deep Learning on the Pi** | Pi 3B / Zero 2 W has $\le 1\text{ GB}$ RAM and will crash or take $>60\text{s}$ per scan. | Pi performs capture + fast OpenCV pre-check; Host Laptop runs PyTorch models. |
| **External Paid Cloud Hosting (AWS/GCP)** | Requires internet access (unreliable at exhibition halls) and recurring costs. | **Local Private Cloud** (Host Laptop + SQLite over local Wi-Fi hotspot). |
| **Complex Mathematical Equations / Diagrams** | Multi-line LaTeX/diagram parsing is a PhD-level problem outside standard grading. | Textual English short answers, numbers, and conceptual paragraph essays. |

---

## 4. Definition of "Done" for Exhibition Day

The project is considered **100% complete** when:
1. A judge can place a filled A4 exam sheet under the Raspberry Pi camera rig, click **"Scan & Grade"** on the Web Dashboard, and see the complete graded result with visual bounding boxes and feedback in **$\le 5.0\text{ seconds}$**.
2. A judge can alter an input (e.g., cover a bubble, write a different answer, tilt the paper by $15^\circ$, or change the rubric keywords in the UI) and immediately verify the corresponding change in system state and output score.
3. The team can open the **Calibration & Evaluation Tab** (plus Jupyter Notebooks and printed logbooks) showing documented sensor calibration curves and **$\ge 85\%$ model accuracy** across the evaluation dataset.
