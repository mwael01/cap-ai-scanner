# User Interface & Experience Specification (`05-ui-and-ux-spec.md`)

## 1. UI Design Philosophy & `shadcn/ui` Stack

The Frontend Web Dashboard (`frontend/`, built with **React 18 + TypeScript + Vite + Tailwind CSS + `shadcn/ui` + Recharts + Lucide Icons**) is the primary visual centerpiece that Capstone Judges will interact with.

Using **`shadcn/ui`** gives our capstone prototype a sleek, modern, scientific-instrument aesthetic out of the box without spending weeks writing custom CSS primitives.

### 1.1 Core `shadcn/ui` & Companion Library Mapping
| UI Feature | `shadcn/ui` & Companion Libraries | Purpose in Capstone Exhibition |
| :--- | :--- | :--- |
| **Top Telemetry Header** | `Badge`, `Tooltip`, `HoverCard`, `Separator` + `@tanstack/react-query` | Displays live Raspberry Pi connection indicator, GPU/CPU mode, and hoverable stage-by-stage latency breakdown (`capture_ms`, `warp_ms`, `ocr_ms`, `grading_ms`). |
| **Main Workspace Navigation** | `Tabs`, `TabsList`, `TabsTrigger`, `TabsContent` + `framer-motion` (`motion`) | Instant switching between the 4 core views with smooth animated stage transitions. |
| **Interactive Annotated Sheet Canvas** | `Card`, `ToggleGroup`, `Tooltip` + **`react-zoom-pan-pinch`** + **Interactive SVG Overlay / `react-konva`** | Switches between `Raw 5MP`, `Warped A4`, and `Supervision + Interactive Vector Bounding Boxes` with zoom/pan and click-to-inspect question linking. |
| **Drag & Drop Exam Upload Fallback** | **`react-dropzone`** + `Button` + `Dialog` | Allows dragging and dropping sample or local exam photos directly into the scanner studio when testing offline without the Pi. |
| **Per-Question AI Breakdown** | `Accordion`, `Card`, `Progress`, `Badge`, `ScrollArea` + `framer-motion` | Displays cropped handwriting ROI, TrOCR transcription, semantic similarity progress bar, and `rapidfuzz` matched/missing rubric concept pills. |
| **Live Rubric & Key Editor** | `Form`, `Input`, `Textarea`, `Select`, `Slider`, `Switch` | Lets judges tweak keywords, semantic weights ($w_{\text{sem}}$ vs. $w_{\text{kw}}$), or MCQ answers and trigger instant re-grading. |
| **Calibration & Accuracy Charts** | `ChartContainer`, `ChartTooltip` (`shadcn/ui` + `Recharts`) | Renders interactive Laplacian Focus vs. Distance curves, 16-zone lighting heatmaps, and AI model confusion matrices ($\ge 85\%$ accuracy). |
| **Notifications & Feedback** | `Sonner` (Toast notifications), `Alert`, `Dialog` | Alerts the user immediately if a scan is blurry (`Focus Score < 100`), missing an ArUco corner, or completed under the $5.0\text{s}$ SLA. |

---

### 1.2 Three Capstone Constraints Addressed by the UI
1. **Prove Measurable Design Requirements Live:** Real-time `shadcn/ui` `Badge` and `HoverCard` components on the top bar display **Response Time ($\text{ms}$)**, **Optical Sharpness Score**, **Illumination Uniformity ($\%$)**, and **Model Confidence ($\%$)**.
2. **Demonstrate Input $\rightarrow$ Output State Changes Instantly:** Changing an exam sheet, covering a bubble, tilting the paper, or editing a rubric keyword immediately updates the visual overlays and calculated grade.
3. **Resilient Dual-Trigger Workflow:** Supports both **1-Click Live Raspberry Pi Capture** (`POST /api/scan/trigger`) and **Instant Image Upload / Demo Preset Selection** (`POST /api/scan/upload`) so testing and demos never stall.

---

## 2. Dashboard Navigation & Core Views

The application uses a clean, modern single-page dashboard layout with **4 primary tabs**:

```mermaid
flowchart LR
    Nav["Top Navigation Bar\n(Pi Connection Status | GPU/CPU Badge | Latency SLA <= 5.0s)"]
    Nav --> Tab1["1. Live Scanner & Grading Studio\n(Main Exhibition View)"]
    Nav --> Tab2["2. Answer Key & Rubric Builder\n(Interactive Input-Output Demo)"]
    Nav --> Tab3["3. Student Submissions & Analytics\n(Class Roster & CSV Export)"]
    Nav --> Tab4["4. Calibration & AI Proof (>80%)\n(Judges' Rubric Verification View)"]
```

---

### View 1: Live Scanner & Grading Studio (Default Screen)

Split into a **2-Column Interactive Layout**:

#### Left Column: Scanner Control & Annotated Sheet Canvas
- **Action Bar:**
  - Primary Button: **`[Scan from Raspberry Pi Camera]`** (triggers 5MP capture over Wi-Fi).
  - Secondary Button: **`[Upload Exam Image]`** / **`[Load Sample Test Sheet ▾]`** (fallback & rapid comparison).
  - View Toggle: `[Original Raw 5MP] | [Undistorted & Warped A4] | [AI Bounding Box Overlay]`.
- **Interactive Annotated Sheet Viewer:**
  - Displays the aligned A4 exam sheet with color-coded bounding boxes:
    - **Green Box (`#10B981`):** Full credit (e.g., `Q1: B [Correct - 99.4%]`).
    - **Amber Box (`#F59E0B`):** Partial credit on short answer/essay (e.g., `Q14: 3.0 / 4.0 pts`).
    - **Red Box (`#EF4444`):** Incorrect answer, showing both the student's mark and the correct answer indicator.
  - Clicking any bounding box on the image scrolls the Right Column directly to that question's detailed AI inspection card.

#### Right Column: Telemetry Strip & Per-Question AI Breakdown
- **4-Metric Telemetry Strip (Design Requirements Proof):**
  1. **Response Time:** e.g., `3.42 s / 5.00 s Target (PASS)` with hover breakdown (`Capture: 410ms | Warp: 110ms | OCR: 1620ms | Grading: 480ms`).
  2. **AI Confidence / Accuracy:** e.g., `92.8% Mean Confidence`.
  3. **Optical Sharpness (Laplacian):** e.g., `168.4 (Sharp @ 30cm — 218 DPI)`.
  4. **Lighting Uniformity:** e.g., `94.1% Uniform (Variance 5.9% < 10%)`.
- **Overall Score Summary Card:**
  - Displays Student ID (extracted via OCR), Total Score (e.g., `18.5 / 20.0 — 92.5%`), Grade Badge (`A`), and overall summary feedback.
- **Question-by-Question Inspection Cards:**
  - **OMR / True-False Cards:** Shows the cropped bubble row, detected choice, fill density, and model confidence.
  - **Handwritten Short Answer & Essay Cards:**
    - Displays the **exact cropped handwriting image** next to the **TrOCR extracted text** (with an optional edit/re-grade button).
    - Shows **Semantic Similarity Score** (`88%`), **Matched Rubric Keywords** (green pills), **Missing Rubric Keywords** (red pills), and the generated **Student Feedback** paragraph.

---

### View 2: Answer Key & Rubric Builder (Proving Input $\rightarrow$ Output Reactivity)

Allows the team or a judge to modify the grading criteria in real time:
- **OMR & T/F Quick Toggle Grid:** Click `A / B / C / D` or `T / F` buttons to change the correct answer for any objective question.
- **Short-Answer & Essay Rubric Editor:**
  - Edit the **Model Reference Answer** text.
  - Add or remove **Required Rubric Keywords / Concepts** and adjust their point weights ($w_{\text{sem}}$ vs. $w_{\text{kw}}$).
  - Click **`[Save & Re-Grade Current Sheet]`** $\rightarrow$ Re-runs grading in $< 500\text{ ms}$ so judges immediately see the score and feedback change as a function of the updated rubric.

---

### View 3: Student Submissions & Analytics Log

- **Submissions Table:** Lists all scanned exams stored in SQLite (`Submission ID`, `Student ID`, `Timestamp`, `Score %`, `Latency (s)`, `Focus Score`, `Actions`).
- **Question Difficulty Chart:** Bar chart showing class accuracy per question to help teachers identify which topics students struggled with most.
- **Export Button:** One-click **`[Export Grades & Feedback to CSV / PDF Report]`**.

---

### View 4: Sensor Calibration & AI Evaluation Hub (Judges' Verification Tab)

Dedicated specifically to answering Capstone Exhibition Rubric questions on the spot:
1. **Sensor Calibration Sub-Tab:**
   - **Live Calibration Tester:** Button to capture a live frame from the Pi and plot its real-time 16-zone luminance uniformity heatmap and Laplacian sharpness score on the calibration curve.
   - **Documented Calibration Curves:** Interactive charts of (a) Focus Score vs. Distance ($15\text{–}45\text{ cm}$), (b) Checkerboard Lens Distortion Matrix $K, D$ & Reprojection Error ($0.28\text{ px}$), and (c) Raw vs. CLAHE Normalized Illumination profile.
2. **AI Accuracy & Datasets ($\ge 80\%$) Sub-Tab:**
   - Displays the dataset summary table (OMR Dataset, IAM + Pi Camera Handwriting Dataset, ASAP-SAS STEM Dataset).
   - Renders Confusion Matrices and Accuracy/QWK bar charts proving every model exceeds the mandatory **$80\%$ accuracy threshold** ($\text{OMR} = 98.8\%$, $\text{TrOCR} = 89.2\%$, $\text{DeBERTa Essay Grader} = 86.5\%$).
