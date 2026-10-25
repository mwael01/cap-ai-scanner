# Implementation Roadmap & Staged Execution Plan (`06-roadmap-and-stages.md`)

## 1. Execution Strategy

To build `cap-ai-scanner` systematically without getting blocked by hardware assembly or long training runs, development is organized into **6 sequential stages**. Every stage produces a testable artifact that can be demonstrated independently.

```mermaid
flowchart LR
    S1["Stage 1\nDocs & Architecture\n(Completed)"] --> S2["Stage 2\nExam Template &\nOpenCV Pipeline"]
    S2 --> S3["Stage 3\nCustom AI Models &\n>=80% Rubric Proof"]
    S3 --> S4["Stage 4\nFastAPI Backend &\nSQLite Integration"]
    S4 --> S5["Stage 5\nReact Exhibition UI &\nCalibration Hub"]
    S5 --> S6["Stage 6\nRaspberry Pi Edge Agent\n& Rig Calibration"]
```

---

## 2. Detailed Stage Breakdown

### Stage 1: Project Initialization & Capstone Documentation (COMPLETED)
- [x] Align project design with Grade 12 Semester 1 Capstone Challenge (2026–2027) Pathway B.
- [x] Define the 4 Measurable Design Requirements (Accuracy $\ge 85\%$, Response Time $\le 5.0\text{s}$, Resolution $\ge 150\text{ DPI}$, Illumination Uniformity $< 10\%$ CoV).
- [x] Create [`README.md`](file:///home/mwael/work/cap-ai-scanner/README.md), [`AGENTS.md`](file:///home/mwael/work/cap-ai-scanner/AGENTS.md), and `docs/01` through `docs/06`.

---

### Stage 2: Printable ArUco Exam Template & Deterministic OpenCV Engine
**Goal:** Generate the printable A4 exam sheet and write the deterministic OpenCV homography + ROI slicing module with synthetic/sample test images.
- **Deliverables:**
  1. `templates/generate_template.py` — Script that generates:
     - `templates/exam_sheet_v1.pdf` & `exam_sheet_v1.png` (A4 @ 200 DPI with 4 corner ArUco markers, Student ID block, 5 MCQ bubbles, 5 T/F boxes, 3 short-answer boxes, 1 multi-line essay box).
     - `templates/template_v1.json` — Exact pixel bounding boxes `[x, y, w, h]` for every question and option bubble.
     - `templates/sample_filled/` — 5 synthetic/hand-filled test exam images (perfect score, partial score, skewed/rotated $15^\circ$, shadowed lighting, crossed-out bubble correction) for automated testing.
  2. `backend/app/cv/` — OpenCV preprocessing package:
     - `calibration.py` — Checkerboard undistortion (`cv2.undistort`), Laplacian focus score calculator, and 16-zone illumination uniformity analyzer.
     - `warp.py` — ArUco marker detector (`DICT_4X4_50`), 4-point perspective homography warp, and CLAHE illumination normalization.
     - `slicer.py` — Slices the warped $1654 \times 2339$ sheet into cropped question images using `template_v1.json`.

---

### Stage 3: Custom AI Grading Pipeline & Colab Training Notebooks
**Goal:** Implement the 3 AI inference wrappers (with fast CPU/GPU execution) and the Jupyter Notebooks that train/fine-tune the custom weights and generate the $\ge 80\%$ accuracy proof charts for the exhibition.
- **Deliverables:**
  1. `backend/app/ml/omr_classifier.py` — Custom YOLOv8n-cls / CNN + OpenCV adaptive pixel-density hybrid classifier for MCQ bubbles and T/F grids (handles crossed-out corrections).
  2. `backend/app/ml/handwriting_ocr.py` — Fine-tuned `TrOCR` wrapper + horizontal projection line segmenter + domain vocabulary spell-normalizer for English short answers and essays.
  3. `backend/app/ml/essay_grader.py` — Fine-tuned `DeBERTa-v3` / `SBERT` semantic scorer + rubric keyword/concept matcher + constructive student feedback generator.
  4. `notebooks/` — Three self-contained Google Colab / Kaggle notebooks:
     - `01_sensor_calibration_and_optics.ipynb`
     - `02_omr_and_handwriting_ocr_training.ipynb`
     - `03_essay_grading_rubric_evaluation.ipynb`
  5. Pre-computed evaluation metrics JSON (`backend/app/ml/assets/evaluation_metrics.json`) containing confusion matrices, CER/WER, QWK, and accuracy scores ($\ge 85\%$).

---

### Stage 4: Local Private Cloud Backend (FastAPI + SQLite)
**Goal:** Connect the OpenCV pipeline, AI models, and SQLite database behind clean, fast REST endpoints.
- **Deliverables:**
  1. `backend/app/db/` — SQLAlchemy models & seed script that pre-populates a complete Grade 12 STEM Exam Key & Rubric plus 3 sample graded submissions.
  2. `backend/app/api/` — Endpoints for `/api/scan/trigger`, `/api/scan/upload`, `/api/exams` (rubric editor), `/api/submissions`, and `/api/calibration/metrics`.
  3. Annotated image renderer (`backend/app/cv/annotator.py`) that draws crisp green/amber/red bounding boxes, point badges, and OCR labels onto the warped exam sheet.
  4. End-to-end pipeline benchmark script verifying total processing time is **$\le 5.0\text{ seconds}$**.

---

### Stage 5: React + Tailwind CSS + `shadcn/ui` Exhibition Web Dashboard
**Goal:** Build the polished, responsive visual dashboard for teachers and capstone judges using `shadcn/ui`, `Recharts`, `TanStack Query`, and `react-zoom-pan-pinch`.
- **Deliverables:**
  1. `frontend/` — Vite + React + TypeScript + Tailwind CSS + `shadcn/ui` application.
  2. **View 1 (Live Scanner & Grading Studio):** 1-click Pi Scan / Upload, zoomable/pannable annotated exam viewer, 4-metric `shadcn/ui` telemetry banner, and per-question OCR & feedback `Accordion`/`Card` components.
  3. **View 2 (Answer Key & Rubric Editor):** Live rubric editing (`Slider`, `Switch`, `Form`) with instant `< 500ms` re-grading to demonstrate input-to-output state changes.
  4. **View 3 (Submissions & Class Analytics):** Graded roster `Table`, question accuracy chart (`Recharts`), and CSV export.
  5. **View 4 (Sensor Calibration & $\ge 80\%$ AI Proof Hub):** Interactive `shadcn/ui` calibration curves and model confusion matrices for judges.

---

### Stage 6: Raspberry Pi Edge Service & Physical Rig Calibration
**Goal:** Deploy the lightweight capture service to the Raspberry Pi (3B/3B+/Zero 2 W), calibrate the 5MP OV5647 camera lens at $30\text{ cm}$, and run full end-to-end wireless tests.
- **Deliverables:**
  1. `edge/app.py` — Lightweight FastAPI edge service (`GET /health`, `GET /preview`, `POST /capture`) using `Picamera2` / `rpicam-still` in $2592 \times 1944$ 5MP still mode + `MOCK_CAMERA=true` fallback for laptop development.
  2. `edge/calibrate_camera.py` — CLI utility to stream real-time Laplacian focus scores while tuning the 5MP camera lens and capturing checkerboard calibration frames.
  3. `edge/systemd/cap-edge.service` — Auto-start script so the Pi starts the camera server automatically on power-up at the exhibition table.

---

## 3. Exhibition Day Checklist (Quick Reference)

- [ ] **Hardware:** Raspberry Pi + 5MP Camera mounted at $30.0\text{ cm}$ height, lens macro-focused, LED strip turned on.
- [ ] **Wireless Link:** Laptop Local Hotspot active (`CapAIScanner`), Pi connected and responding at `GET /health`.
- [ ] **Printed Materials:**
  - 10 printed `exam_sheet_v1.pdf` copies (5 pre-filled with varying scores/handwriting + 5 blank sheets for judges to fill out live!).
  - 1 printed $9 \times 6$ OpenCV Checkerboard target for live sensor calibration demonstration.
  - Hard copy of each team member's Capstone Logbook, datasets summary, and grading rubric table.
