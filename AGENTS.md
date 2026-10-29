# AI Coding Agent Guidelines (`AGENTS.md`)

This file provides essential architectural context, constraints, and coding conventions for AI coding agents (Antigravity, Cursor, Copilot, etc.) working in the `cap-ai-scanner` repository.

---

## 1. Project Context & Core Philosophy

- **Nature of Project:** Grade 12 STEM Capstone Prototype (2026–2027), Pathway B (Educational Environment).
- **Primary Goal:** Deliver a rock-solid, testable, portable, and visually impressive **Capstone Exhibition Prototype** that achieves **$\ge 85\%$ AI grading accuracy** (rubric minimum is $80\%$) and **$\le 5.0\text{s}$ response time** (sub-second $\le 1.0\text{s}$ for local MCQ grading).
- **Capstone Pragmatism Over Enterprise Over-Engineering:**
  - **DO NOT** build complex user authentication (OAuth/JWT), multi-tenant SaaS billing, Docker/Kubernetes swarms, or paid cloud migrations.
  - **Zero-Friction Access:** Use **Supabase without login or Row-Level Security (RLS)** so judges, teachers, and developers can access data, upload exams, and grade without auth barriers.
  - **DO** prioritize deterministic demo reliability, clean modular code, clear visual overlays (bounding boxes, confidence scores, calibration charts), and an **Edge-First Hybrid Architecture**:
    - **Edge-First Local Processing on Raspberry Pi:** Captures 5MP frames, validates sharpness & ArUco markers, runs **local homography warping, ROI slicing, visual annotation, and local OMR bubble grading** directly on-device using OpenCV in $< 800\text{ ms}$.
    - **Offline-Only Mode & Local Persistence:** Operates 100% offline using a **local SQLite database (`scanner_local.db`) or structured JSON files** on the Pi to store scans, scores, and annotated overlays.
    - **Supabase Cloud Sync (When Online):** Synchronizes submissions, scores and images to **Supabase**, plus bidirectional student rosters, groups, assignments and grading revisions. Concurrent edits require teacher resolution.
    - **Hugging Face Spaces (Heavy AI Microservice):** Offloads heavy deep-learning workloads (fine-tuned **`TrOCR`** for handwriting OCR and **`DeBERTa-v3`** for semantic essay grading) only when exams contain handwritten or essay sections.
    - **Google Colab (T4 GPU):** Dedicated environment for model training, dataset curation, fine-tuning, and ONNX export.
    - **Vercel Web Dashboard:** Public online dashboard for teachers featuring deep student performance analytics and exam/answer-key management.

---

## 2. Hardware & Resource Constraints (CRITICAL)

### 2.1 Edge Node: Raspberry Pi 3B / 3B+ / Zero 2 W ($\le 1\text{ GB}$ RAM)
- **Memory Limit:** The Raspberry Pi has **1 GB RAM or less**.
- **Strict Rule:** **NEVER** import or run PyTorch, Transformers, Ultralytics YOLO, or heavy deep learning frameworks in the `edge/` directory.
- **Allowed & Expected on Edge:**
  - Python standard library (including `sqlite3` and `json`), `picamera2` (or `rpicam-still` subprocess wrapper), `opencv-python-headless`, `numpy`, `fastapi`/`uvicorn`, and lightweight HTTP sync clients (`requests` / `urllib3`).
  - **Local Computer Vision:** Lens undistortion, 4-corner ArUco homography warp (`cv2.warpPerspective`) to normalized A4 ($1654 \times 2339$), ROI slicing, and drawing color-coded annotation bounding boxes on the sheet using OpenCV.
  - **Local AI / Edge OMR Scoring:** Deterministic bubble and checkbox classification (adaptive thresholding, contour extraction, pixel fill ratio) executing in $< 300\text{ ms}$.
  - **Offline Mode:** Seamless operation when offline; saves submissions and overlays to local SQLite or JSON.
  - **Cloud Sync:** Background dispatcher syncing local records to Supabase when online.
  - **Mock Edge Mode** (`MOCK_CAMERA=true`): Serves sample exam photos from disk so development and testing can run without the physical Raspberry Pi camera attached.
  - **Local Edge Dashboard:** Served directly on `http://<pi-ip>:8001/` for fast real-time camera alignment preview (`/preview`), instant sensor diagnostics, and immediate locally scored results.

### 2.2 Cloud Services & Heavy AI Inference Tier
- **Supabase Cloud (PostgreSQL + Storage Bucket):**
  - Project configured with **RLS disabled / public access** with the standard `anon` key.
  - Local student tables (planned Supabase counterparts) include students, classes, subjects, enrollments, logical assessments, assignments and grading/link history. See [the agreed student specification](docs/16-students-and-progress.md) for the SQLite/Supabase mapping; the deployed SQLite schema is version 2 after Milestone 7.5.
  - Public Storage Bucket (`exam-scans`) holding `/raw/`, `/warped/`, `/crops/`, and `/annotated/` images synced from the edge.
- **Hugging Face Spaces (Heavy AI Scoring Microservice):**
  - Runs inside `backend/` packaged as a containerized FastAPI application on Hugging Face Spaces.
  - Dedicated to **heavy neural inference** that exceeds the Pi's 1 GB RAM:
    - **TrOCR-small** (`onnxruntime` / `optimum`) for English handwriting OCR on short-answer and essay line crops.
    - **DeBERTa-v3 / SBERT** + **`rapidfuzz`** for semantic rubric essay scoring and student feedback generation.
- **Google Colab (Training & Evaluation Engine):**
  - Houses Jupyter notebooks in `notebooks/` running on free Google T4 GPUs.
  - Handles dataset preparation, model training, fine-tuning on EMNIST/IAM/ASAP-SAS datasets, sensor calibration data plotting, and exporting trained weights to optimized ONNX formats (`ORTModelForVision2Seq`, etc.) for Hugging Face deployment.
- **Vercel (Online Teacher Dashboard):**
  - Runs inside `frontend/` deployed on Vercel.
  - Connects directly to Supabase via `@supabase/supabase-js` to render classroom analytics, question difficulty indices, and student scorecards.

---

## 3. Repository Structure & Module Boundaries

Keep all code strictly organized inside these top-level directories:

1. `edge/` — Lightweight Raspberry Pi service:
   - Camera interface (`Picamera2` / `rpicam-still` + fallback sample loader).
   - Quick edge pre-check (Laplacian sharpness score + 4-ArUco marker visibility check + 3x3 illumination balance).
   - Local CV engine (lens undistortion, ArUco homography warp, ROI slicer, visual overlay annotator).
   - Local AI OMR engine (pixel-density bubble and checkbox classification).
   - Local persistence layer (SQLite `scanner_local.db` or JSON store).
   - Implemented student roster/CSV import, assignments, student QR identification with manual fallback, unassigned review, grading revisions, and individual progress APIs (Milestone 7.5).
   - Supabase sync client (uploads local records and images when online).
   - Physical hardware indicators & peripherals (BCM24 green LED, BCM25 red LED, BCM23 buzzer driver, BCM12 scan box lighting switch, and 1.54" SPI ST7789 display; see `docs/18-hardware-peripherals.md`).
   - HTTP endpoints (`GET /health`, `GET /preview`, `POST /capture`, `POST /quality`, `GET /local-dashboard`) + Local Edge Preview Dashboard.
2. `backend/` — Cloud Heavy AI Scoring Microservice (Hugging Face Spaces):
   - `app/api/` — REST endpoints for heavy scoring jobs (`POST /score-heavy`), re-grading, and calibration verification.
   - `app/ml/` — Model wrappers for Handwriting OCR (`TrOCR`) and Semantic Essay Grading (`DeBERTa`/`SBERT`) + constructive feedback generator.
   - `app/db/` — Supabase client configuration and schema definitions (SQLModel / Pydantic models).
3. `frontend/` — Online Teacher Web Dashboard (Vercel):
   - **Student Management & Performance:** Roster CRUD/archive, CSV preview/import, multiple class memberships, individual exam history, subject trends, class comparisons and reports. The local dashboard must offer the same core tools using locally available data.
   - **Class Analytics:** Retain score distributions, question difficulty/discrimination indices and rubric concept mastery charts alongside the student tools.
   - **Exam & Rubric Management:** Create exams, define MCQ/TF answer keys, configure short-answer & essay rubrics (model answers, keyword weights), and trigger dynamic live re-grading.
   - **Live Scanner & Telemetry View:** Incoming submission stream, response times, sharpness scores, and illumination uniformity.
   - **Annotated Exam Viewer:** Warped sheet with interactive vector bounding boxes, OCR transcriptions, rubric breakdowns, and student feedback.
   - **Sensor Calibration & Accuracy Hub:** Displays interactive calibration curves and AI confusion matrices ($\ge 85\%$ accuracy proof).
4. `notebooks/` — Jupyter notebooks for Google Colab (T4 GPU):
   - Sensor calibration data generation & plotting (Laplacian curves, lens distortion matrices).
   - Custom model training, fine-tuning, evaluation, and ONNX export for OMR, TrOCR, and DeBERTa.
5. `templates/` — Printable A4 exam sheet generator & JSON layout definitions (ArUco IDs + ROI bounding boxes).
6. `docs/` — Stage-by-stage engineering and capstone documentation.

---

## 4. Coding Standards, Package Management & Tooling

- **Python Package & Environment Management (`uv` ONLY):**
  - **ALWAYS use [`uv`](https://docs.astral.sh/uv/)** (`uv init`, `uv add`, `uv run`, `uv sync`) instead of raw `pip`, `poetry`, or `venv` for both `backend/` and `edge/`.
  - Keep `edge/pyproject.toml` and `backend/pyproject.toml` **separate** so `uv sync` on the Raspberry Pi only installs lightweight edge packages (`fastapi`, `uvicorn`, `opencv-python-headless`, `numpy`, `requests`) and never pulls PyTorch or Transformers.
  - Use **`ruff`** (`uvx ruff check --fix` and `uvx ruff format`) for fast Python linting and formatting.
- **Task Automation (`Justfile` / `Makefile`):**
  - Expose common commands in a root `Makefile` (e.g., `make edge`, `make edge-mock`, `make test`, `make backend`, `make deploy`) so testing and running components is streamlined.
- **Python (`edge/` & `backend/`):**
  - Use Python 3.11+ type hints everywhere (`def warp_sheet(image: np.ndarray) -> np.ndarray:`).
  - Use **`pydantic`** / **`sqlmodel`** for request/response schemas and Supabase database models.
  - Use standard library **`sqlite3`** on the Pi for local offline caching without external database weight.
  - Use **`pydantic-settings`** for `.env` configuration and **`loguru`** for structured telemetry and error logging.
  - Use OpenCV directly on the edge for drawing bounding boxes and confidence badges on exam sheets.
  - Use **`rapidfuzz`** (`fuzz.partial_ratio` / `fuzz.token_set_ratio` $\ge 85$) in the cloud microservice when matching OCR transcriptions against teacher rubric keywords so 1-letter OCR slips do not unfairly penalize students.
  - Use **`onnxruntime` / HuggingFace `optimum`** in the cloud for accelerated `TrOCR` and `DeBERTa-v3` inference, and **`albumentations` + `jiwer` + `scikit-learn`** in `notebooks/` for training augmentations and $\ge 80\%$ accuracy proof metrics.
  - Log timing metrics (`capture_ms`, `warp_ms`, `ocr_ms`, `grading_ms`, `total_ms`) on every scan response so the UI can directly prove the **Response Time** design requirement ($\le 5.0\text{s}$ total, $\le 1.0\text{s}$ for local OMR) to capstone judges.
- **Frontend (`frontend/` — React + Tailwind CSS + `shadcn/ui` on Vercel):**
  - Use **React + TypeScript + Vite + Tailwind CSS + `shadcn/ui`** (Radix UI primitives) for a polished, accessible, studio-grade interface.
  - Use **`shadcn/ui` components** (`Card`, `Tabs`, `Badge`, `Dialog`, `Sheet`, `Table`, `Slider`, `Switch`, `Tooltip`, `Progress`, `Sonner` toasts) paired with **Recharts** (`shadcn/ui` Charts) for student analytics, sensor calibration curves, and AI accuracy matrices.
  - Use **Interactive SVG Overlays + `react-zoom-pan-pinch`** for zoomable, clickable bounding boxes on the exam sheet, **`framer-motion` (`motion`)** for smooth stage transitions, and **`react-dropzone`** for drag-and-drop exam image uploads.
  - Use **`@supabase/supabase-js`** with public `anon` credentials for real-time submission subscriptions and analytics queries.
- **Graceful Degradation & Offline-First Operation:**
  - If the Raspberry Pi has no internet access, it scores MCQ exams completely locally, saves to local SQLite/JSON, and alerts the user that records are queued for sync.
  - If the Raspberry Pi is offline during local testing or exhibition presentations, the web UI must allow **uploading an exam image directly** from disk (`POST /api/scan/upload` or direct upload to Supabase) using the exact same CV + AI grading pipeline.

---

## 5. Capstone Rubric Non-Negotiables

Whenever implementing or modifying features, ensure these exhibition requirements remain intact:
1. **Sensor Calibration Evidence:** Keep calibration scripts and endpoints accessible so the team can demonstrate raw vs. calibrated camera distortion, sharpness vs. distance (Laplacian variance), and gray-card lighting normalization.
2. **Input-to-Output State Visibility:** Every change in input (blurry image, skewed paper, different handwritten answers, changed answer key, modified essay rubric) must produce an immediately visible change in system state on the UI.
3. **Rubric & Dataset Traceability:** Model inference outputs must map clearly to the teacher's rubric criteria and produce constructive textual feedback for the student.
4. **Teacher Usability & Analytics:** The dashboard must empower teachers with actionable classroom performance metrics (difficulty indices, error misconceptions) and frictionless exam creation.

## 6. Agreed Student and Progress Requirements

The source of truth is [Students and Progress](docs/16-students-and-progress.md).
The local roster foundation is implemented in Milestone 7.5; expand cloud sync next.
Keep stable internal student UUIDs separate from required school/teacher ID text
and name; email is optional. Support CSV previewed updates, multiple groups and
subjects, student QR sheets with manual fallback, and retained unassigned scans.
Do not infer identity from name/email or invent profiles from legacy IDs.

Progress uses the latest final attempt per logical exam and its approved grading
revision. Use points-weighted totals; missing assignments count as zero only after
their deadline or teacher closure. Pending submitted work is not missing. Keep
teacher corrections with a reason and original grading history. Local and online
interfaces must agree on these calculations. Preserve schema-v2 records and the
original report/image bytes, migration backups, and existing verification evidence.
