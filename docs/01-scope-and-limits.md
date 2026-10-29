# Project Scope, Boundaries & Capstone Goal Limits (`01-scope-and-limits.md`)

## 1. Purpose of This Document

This project is a **Grade 12 Semester 1 STEM Capstone Prototype (2026–2027)** under **Pathway B (Educational Environment)**. It is **not** a commercial enterprise SaaS product requiring multi-year maintenance, billing, or complex role-based access control.

To ensure the team delivers a **100% functional, testable, reliable, and high-scoring prototype** by exhibition day, this document defines strict scope boundaries.

---

## 2. In-Scope (Core Capstone Deliverables)

### 2.1 Hardware & Sensing (Raspberry Pi Edge Node)
- **Single-Page Overhead Scanning Rig:** A portable stand (3D-printed, laser-cut wood/acrylic, or rigid foamboard) holding the **Raspberry Pi (3B/3B+/Zero 2 W)** and **5MP OV5647 Camera** at a fixed height (~$28\text{–}32\text{ cm}$) above a flat A4 sheet base with diffused LED strip illumination.
- **Automated Scan Box Illumination:** 5V white LED strip controlled via BCM12 using a power switch (TIP122 Darlington or N-MOSFET) to provide uniform pre-capture illumination.
- **Macro Focus Calibration:** Manual adjustment of the 5MP OV5647 lens (~$1/4$ to $1/2$ counter-clockwise turn) to focus sharply at $30\text{ cm}$ instead of infinity.
- **Physical Feedback & On-Device Display:** Full visual feedback provided via a 1.54" SPI ST7789 ($240 \times 240$) LCD screen rendering live IP, alignment, focus/ArUco metrics, and instant OMR scores (replacing legacy discrete LEDs), accompanied by an active buzzer on BCM23 driven via an NPN transistor circuit for synchronized audio beeps. See [18-hardware-peripherals.md](18-hardware-peripherals.md).
- **Edge-First Computer Vision & OMR Engine:** Direct on-device execution of lens undistortion, ArUco 4-corner homography warp to normalized A4 ($1654 \times 2339$), ROI slicing, and **local deterministic OMR bubble grading** in $< 800\text{ ms}$.
- **Offline-Only Mode & Local Storage:** Standalone local scoring of objective exams with persistence in a **local SQLite database (`scanner_local.db`) or structured JSON store**, accompanied by an automatic cloud sync agent when online.
- **Documented Sensor Calibration Suite:**
  1. **Intrinsic Camera Calibration:** OpenCV checkerboard calibration (`cv2.calibrateCamera`) to remove barrel/pincushion lens distortion and establish the pixel-to-millimeter ratio ($\text{DPI}$).
  2. **Focus/Sharpness vs. Distance Curve:** Quantitative plot of Laplacian variance ($\sigma^2_{\nabla^2 I}$) across stand heights from $15\text{ cm}$ to $45\text{ cm}$, proving optimal placement at $30\text{ cm}$.
  3. **Radiometric / Illumination Calibration:** Gray-card / white-sheet luminance uniformity mapping and CLAHE / white-balance correction under the LED rig.

### 2.2 Exam Sheet Template & Question Types

- **Standardized Single-Page A4 Template:** Custom printable PDF exam template featuring:
  - **4 Corner ArUco Markers** (`DICT_4X4_50`, IDs 0, 1, 2, 3) for deterministic homography alignment regardless of paper rotation or slight skew.
  - **Student Identity Block:** Planned student QR plus human-readable school/teacher ID and name. Legacy handwritten ID sheets use manual roster selection; QR does not require handwriting OCR. See [student identification](16-students-and-progress.md#4-assignment-qr-identification-and-review).
  - **Section A — Multiple Choice (OMR Bubbles):** 5–10 questions with choices A, B, C, D.
  - **Section B — True/False & Matching Grid:** 5 True/False or matching tick/cross boxes.
  - **Section C — Short Handwritten Answers:** 2–3 single-line boxes for English keywords, numbers, or short phrases.
  - **Section D — Multi-Line Essay / Paragraph Answer:** 1 structured multi-line box (3–5 lines) for an English conceptual explanation graded against a rubric.

### 2.3 Custom AI & Computer Vision Pipeline
- **Edge Model #1 (OMR & Grid Detection — Runs on Pi):** Deterministic adaptive-thresholding and contour pixel-density classifier (and/or lightweight numpy model) executing on the Pi to classify marked, unmarked, and crossed-out bubbles in $< 300\text{ ms}$.
- **Cloud Model #2 (English Handwriting Recognition — Hugging Face Spaces):** Fine-tuned **TrOCR (`microsoft/trocr-small-handwritten`)** evaluated on IAM/EMNIST + a custom in-domain handwriting test set captured via the 5MP Pi camera, accelerated via **ONNX Runtime / HuggingFace `optimum`**.
- **Cloud Model #3 (Automated Short-Answer & Essay Scoring — Hugging Face Spaces):** Fine-tuned **DeBERTa-v3** or **Sentence-Transformers (SBERT)** regression/classification head trained on the **ASAP-SAS / Mohler Short-Answer Dataset** combined with **RapidFuzz** fuzzy keyword matching to score student responses against the teacher's reference rubric and generate targeted feedback.
- **Model Training on Google Colab:** Datasets, training logs, loss curves, and evaluation plots trained on Google Colab T4 GPUs and stored in `notebooks/`.
- **Model Serving on Hugging Face Spaces:** Containerized FastAPI AI service deployed on Hugging Face Spaces to run 24/7 inference for heavy handwriting and essay grading without requiring local server setup.
- **Rubric Proof ($\ge 80\%$ Accuracy):** Saved training curves, confusion matrices, F1 scores, and Quadratic Weighted Kappa (QWK) / Pearson correlation charts achieving **$\ge 85\%$ overall accuracy**.

### 2.4 Cloud Infrastructure & Dual Web Dashboards

The [student specification](16-students-and-progress.md) extends both dashboards
and databases. [Milestone 7.5](17-student-foundation.md) implements the local
student foundation, QR template, and schema v2. Supabase synchronization and full
dashboard tools remain planned.

- **Zero-Friction Cloud Persistence & Sync (Supabase):**
  - **PostgreSQL Database:** Stores students, groups/subjects, memberships, logical exams and immutable key versions, assignments, submissions, grading/link history, rubrics and calibration metrics. SQLite mirrors the student relationships for offline work.
  - **Public Storage Bucket (`exam-scans`):** Stores high-resolution raw 5MP captures, warped A4 sheets, cropped handwriting ROIs, and annotated visual overlays synced from the Pi.
  - **Zero Auth / Open RLS:** Configured strictly without login or Row-Level Security barriers so teachers, students, and judges can use the system immediately without authentication friction.
- **Online Teacher Dashboard (Hosted on Vercel):**
  - **Teacher Usability & Exam Manager:** Upload new exam templates, configure MCQ/TF answer keys, define short-answer/essay rubrics (model answers, keyword weights), and trigger dynamic live re-grading.
  - **Student Performance Analytics:** Class score distribution histograms, question difficulty indices (% correct), misconception & rubric concept mastery radar charts, and downloadable CSV/PDF grade reports.
  - **Detailed Submission Viewer:** Interactive vector bounding boxes, handwriting crops, TrOCR transcriptions, and constructive feedback.
  - **Exhibition Verification Hub:** Interactive sensor calibration curves and AI model accuracy evidence.
- **Local Edge Dashboard (Served by Raspberry Pi):**
  - Served directly from the Pi (`http://<pi-ip>:8001/`) on the local Wi-Fi network.
  - Provides a high-speed live camera alignment stream (`/preview`) at 640x480.
  - Shows real-time edge quality pre-check diagnostics (Laplacian focus score, ArUco corner indicators 0–3, and 3x3 lighting uniformity).
  - Renders immediate locally scored results from the local SQLite/JSON database with overlay bounding boxes.
  - Displays cloud synchronization status and an **Offline Mode toggle**.

### 2.5 Student Management and Longitudinal Progress

- Both dashboards support required school/teacher ID and name, optional email,
  profile edits/archive, multiple class/group memberships, subjects and CSV
  import with previewed updates. Stable internal UUIDs keep grades linked when
  profile fields change. Email delivery and student accounts are not included.
- Teachers assign exams to an explicit student/cohort snapshot. Student QR
  identification has manual fallback; unresolved scans are retained for review.
- Individual profiles show all attempts, subject trends, class comparisons,
  question/topic breakdowns, feedback and CSV/PDF reports. Teacher corrections
  require a reason and retain the original automated grading history.
- Use latest final attempts, weighted by possible points. A missing assigned exam
  counts as zero after its deadline/closure; pending submitted work is separate.
  Data not downloaded to the Pi must not be treated as a missing submission.
- Roster synchronization is bidirectional, with teacher-resolved edit conflicts.
  Historical records survive student archive, class transfers and sync retries.

---

## 3. Out-of-Scope (Explicit Non-Goals)

To prevent scope creep and wasted engineering hours, the following are **strictly excluded**:

| Excluded Feature | Why It Is Out of Scope | Capstone Alternative |
| :--- | :--- | :--- |
| **User Login / Auth / RBAC** | Zero value for capstone rubric; creates auth errors and friction during live exhibition demos. | **Open Supabase Access (No Auth / No RLS):** Direct boots into the teacher dashboard and public REST access. |
| **Runtime Host Laptop Dependency** | Requiring a dedicated laptop tethered beside the Pi adds operational risk, bulk, and complexity. | **Cloud-Hosted Ecosystem:** Pi uploads directly to Supabase; Hugging Face Spaces runs AI; Vercel hosts UI. |
| **Multi-Page Booklets / Paper Feeders** | Mechanical paper feeders jam easily and distract from AI/IT theme. | Single-sheet A4 manual placement under the overhead rig. |
| **Unstructured / Free-Form Paper** | Detecting arbitrary layouts on lined notebook paper drops OCR accuracy below 80%. | Standardized A4 template with 4 corner ArUco markers and predefined ROI boxes. |
| **Arabic or Bilingual Handwriting** | Requires separate right-to-left OCR models and doubles training time. | **English-only** exams, handwriting, and essay rubrics. |
| **Heavy Deep Learning on the Pi** | Pi 3B / Zero 2 W has $\le 1\text{ GB}$ RAM and will crash or take $>60\text{s}$ on large Transformers. | Pi runs local CV warp, ROI slicing, and fast OMR bubble scoring; heavy Transformers (TrOCR, DeBERTa) run on Hugging Face Spaces. |
| **Paid Enterprise Cloud Swarms (AWS/GCP)** | Adds unnecessary cost, complex IAM policies, and cloud infrastructure overhead. | Free-tier platforms (**Vercel, Supabase, Hugging Face Spaces, Google Colab**). |
| **Complex Math Equations / Diagrams** | Multi-line LaTeX/diagram parsing is a PhD-level problem outside standard grading. | Textual English short answers, numbers, and conceptual paragraph essays. |

---

## 4. Definition of "Done" for Exhibition Day

The project is considered **100% complete** when:
1. An operator can align an A4 exam sheet using the **Local Edge Dashboard** preview, trigger capture, see the physical LED pulse acceptance, and view immediate local OMR scoring results with bounding box overlays in **$< 1.0\text{ second}$**.
2. In **Offline Mode**, the Pi autonomously scores objective exams and stores all submissions and images in a **local SQLite database (`scanner_local.db`) or JSON files** with zero internet connection.
3. When internet is active, the Pi automatically synchronizes local submissions and images to **Supabase**, and offloads any essay/handwriting questions to the **Hugging Face Spaces AI engine**, rendering the complete scored exam on the **Online Vercel Dashboard** in **$\le 5.0\text{ seconds}$**.
4. A teacher or judge can modify the answer key or rubric in the Online Dashboard and immediately observe the dynamic update in student scores and feedback.
5. The teacher can explore the **Class Analytics** view to inspect question difficulty, concept mastery, and export class reports.
6. The team can open the **Calibration & Evaluation Hub** showing documented sensor calibration curves and **$\ge 85\%$ model accuracy** across the evaluation dataset.
7. A teacher can import/edit a roster in either dashboard, identify a student by
   QR or manual fallback, review unassigned work, and inspect that student's
   progress across exams with identical calculation rules locally and online.
