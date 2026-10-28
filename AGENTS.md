# AI Coding Agent Guidelines (`AGENTS.md`)

This file provides essential architectural context, constraints, and coding conventions for AI coding agents (Antigravity, Cursor, Copilot, etc.) working in the `cap-ai-scanner` repository.

---

## 1. Project Context & Core Philosophy

- **Nature of Project:** Grade 12 STEM Capstone Prototype (2026–2027), Pathway B (Educational Environment).
- **Primary Goal:** Deliver a rock-solid, testable, portable, and visually impressive **Capstone Exhibition Prototype** that achieves **$\ge 85\%$ AI grading accuracy** (rubric minimum is $80\%$) and **$\le 5.0\text{s}$ response time**.
- **Capstone Pragmatism Over Enterprise Over-Engineering:**
  - **DO NOT** build complex user authentication (OAuth/JWT), multi-tenant SaaS billing, Docker/Kubernetes swarms, or complex cloud migrations.
  - **DO** prioritize deterministic demo reliability, clean modular code, clear visual overlays (bounding boxes, confidence scores, calibration charts), and offline-first execution on the **Local Private Cloud** (laptop + SQLite) communicating over Wi-Fi with the **Raspberry Pi Edge Node**.
  - **For objective, non-essay exam workflows, prefer lightweight local AI and deterministic local scoring** over cloud-dependent or heavyweight models. If an exam has no essay questions and no cloud requirement, the system should run fast answer recognition and scoring locally on the host laptop using compact CPU-friendly models, rules, and OCR/classification pipelines.

---

## 2. Hardware & Resource Constraints (CRITICAL)

### 2.1 Edge Node: Raspberry Pi 3B / 3B+ / Zero 2 W ($\le 1\text{ GB}$ RAM)
- **Memory Limit:** The Raspberry Pi has **1 GB RAM or less**.
- **Strict Rule:** **NEVER** import or run PyTorch, Transformers, Ultralytics YOLO, or heavy deep learning frameworks in the `edge/` directory.
- **Allowed on Edge:**
  - Python standard library, `picamera2` (or `rpicam-still` subprocess wrapper), `opencv-python-headless` (solely for ArUco corner check, Laplacian blur check, and JPEG encoding), and `fastapi`/`uvicorn` or `requests`.
  - Always capture still images at full sensor resolution (**$2592 \times 1944$**, 5MP 4:3 mode) for exam scans rather than 1080p video crops.
  - Provide a **Mock Edge Mode** (`MOCK_CAMERA=true`) that serves sample exam photos from disk so development and testing can run on a laptop without the physical Raspberry Pi attached.

### 2.2 Local Private Cloud Server: Host Laptop
- Runs inside `backend/` and `frontend/`.
- Houses the **FastAPI** server, **SQLite** database (via **`SQLModel`**), full **OpenCV + `supervision`** preprocessing/calibration/annotation pipeline, and **PyTorch + `onnxruntime` / `optimum`** model inference (`YOLOv8`, `TrOCR`, `DeBERTa-v3` / `SBERT` + **`rapidfuzz`**).
- All AI inference modules must support **CPU fallback** (`device = "cuda" if torch.cuda.is_available() else "cpu"`), **ONNX Runtime / HuggingFace `optimum`** acceleration, and batch/fp16 optimizations where supported so the system stays well under the $\le 5.0\text{s}$ response time requirement.

---

## 3. Repository Structure & Module Boundaries

Keep all code strictly organized inside these top-level directories:

1. `edge/` — Lightweight Raspberry Pi service:
   - Camera interface (`Picamera2` / `rpicam-still` + fallback sample loader).
   - Quick edge pre-check (Laplacian sharpness score + 4-ArUco marker visibility check).
   - HTTP endpoints (`GET /health`, `GET /preview`, `POST /capture`).
2. `backend/` — Local Private Cloud FastAPI application:
   - `app/api/` — REST endpoints for exam templates, scanning, grading, sensor calibration, and analytics.
   - `app/cv/` — Camera calibration loader, ArUco homography warp, ROI slicing, illumination normalization.
   - `app/ml/` — Model wrappers for OMR/Grid detection (`YOLOv8`), Handwriting OCR (`TrOCR`/`CRNN`), and Semantic Essay Grading (`DeBERTa`/`SBERT`) + feedback generator.
   - `app/db/` — SQLite models and CRUD operations (Exams, Questions, Submissions, CalibrationLogs).
3. `frontend/` — React + Vite + Tailwind CSS web dashboard:
   - Live scanner control & edge telemetry view (FPS, response time, sharpness score, illumination uniformity).
   - Annotated exam result viewer (shows green/red bounding boxes, OCR transcriptions, rubric breakdown, and student feedback).
   - Exhibition metrics & sensor calibration dashboard (displays accuracy matrices and calibration curves for judges).
4. `notebooks/` — Jupyter notebooks for Google Colab / Kaggle:
   - Sensor calibration data generation & plotting.
   - Custom model training, fine-tuning, and evaluation ($\ge 80\%$ accuracy verification charts).
5. `templates/` — Printable A4 exam sheet generator & JSON layout definitions (ArUco IDs + ROI bounding boxes).
6. `docs/` — Stage-by-stage engineering and capstone documentation.

---

## 4. Coding Standards, Package Management & Tooling

- **Python Package & Environment Management (`uv` ONLY):**
  - **ALWAYS use [`uv`](https://docs.astral.sh/uv/)** (`uv init`, `uv add`, `uv run`, `uv sync`) instead of raw `pip`, `poetry`, or `venv` for both `backend/` and `edge/`.
  - Keep `edge/pyproject.toml` and `backend/pyproject.toml` **separate** so `uv sync` on the Raspberry Pi only installs lightweight edge packages (`fastapi`, `uvicorn`, `opencv-python-headless`, `numpy`) and never pulls PyTorch or Transformers.
  - Use **`ruff`** (`uvx ruff check --fix` and `uvx ruff format`) for fast Python linting and formatting.
  - **Objective/exam-scoring preference:** for MCQ, OMR, checkbox, and other non-essay answer extraction workflows, prefer compact local inference and fast local scoring rather than cloud APIs or large essay-grade models. Keep the local pipeline CPU-friendly and under the response-time goal when no essay or remote service is required.
- **Task Automation (`Justfile` / `Makefile`):**
  - Expose common multi-service commands in a root `Justfile` / `Makefile` (e.g., `just dev`, `just backend`, `just frontend`, `just edge-mock`, `just template`, `just test`) so starting the entire exhibition stack takes a single command.
- **Python (`edge/` & `backend/`):**
  - Use Python 3.11+ type hints everywhere (`def warp_sheet(image: np.ndarray) -> np.ndarray:`).
  - Use **`SQLModel`** (`sqlmodel`) in `backend/app/db/` to unify SQLAlchemy ORM tables and Pydantic v2 request/response schemas in a single class definition.
  - Use **`pydantic-settings`** for `.env` configuration and **`loguru`** for structured telemetry and error logging.
  - Use **`supervision`** (`sv.Detections`, `sv.BoxAnnotator`, `sv.LabelAnnotator`) in `backend/app/cv/annotator.py` to draw clean, color-coded bounding boxes and confidence badges on exam sheets.
  - Use **`rapidfuzz`** (`fuzz.partial_ratio` / `fuzz.token_set_ratio` $\ge 85$) when matching OCR transcriptions against teacher rubric keywords so 1-letter OCR slips do not unfairly penalize students.
  - Use **`onnxruntime` / HuggingFace `optimum`** for accelerated `TrOCR` and `DeBERTa-v3` inference, and **`albumentations` + `jiwer` + `scikit-learn`** in `notebooks/` for training augmentations and $\ge 80\%$ accuracy proof metrics (CER, WER, QWK, Confusion Matrix).
  - Log timing metrics (`capture_ms`, `warp_ms`, `ocr_ms`, `grading_ms`, `total_ms`) on every scan response so the UI can directly prove the **Response Time** design requirement to capstone judges.
- **Frontend (`frontend/` — React + Tailwind CSS + `shadcn/ui`):**
  - Use **React + TypeScript + Vite + Tailwind CSS + `shadcn/ui`** (Radix UI primitives) for a polished, accessible, studio-grade interface.
  - Use **`shadcn/ui` components** (`Card`, `Tabs`, `Badge`, `Dialog`, `Sheet`, `Table`, `Slider`, `Switch`, `Tooltip`, `Progress`, `Sonner` toasts) paired with **Recharts** (`shadcn/ui` Charts) for sensor calibration curves and AI accuracy matrices.
  - Use **Interactive SVG Overlays + `react-zoom-pan-pinch` + `react-konva`** for zoomable, clickable bounding boxes on the exam sheet, **`framer-motion` (`motion`)** for smooth stage transitions, and **`react-dropzone`** for drag-and-drop exam image uploads.
  - Use **TanStack Query (`@tanstack/react-query`)** for clean API polling (e.g., Raspberry Pi `/health` status badge) and scan mutation state management.
  - Emphasize visual clarity for exhibition judges: display real-time latency badges, confidence percentages, and side-by-side comparisons of raw scan vs. warped ROI vs. AI prediction.
- **Graceful Degradation:**
  - If the Raspberry Pi is offline during local development or a quick test, the web UI must allow **uploading an exam image directly** from disk (`POST /api/scan/upload`) using the exact same CV + AI grading pipeline as a live Pi capture (`POST /api/scan/trigger`).

---

## 5. Capstone Rubric Non-Negotiables

Whenever implementing or modifying features, ensure these exhibition requirements remain intact:
1. **Sensor Calibration Evidence:** Keep calibration scripts and endpoints accessible so the team can demonstrate raw vs. calibrated camera distortion, sharpness vs. distance (Laplacian variance), and gray-card lighting normalization.
2. **Input-to-Output State Visibility:** Every change in input (blurry image, skewed paper, different handwritten answers, changed answer key) must produce an immediately visible change in system state on the UI.
3. **Rubric & Dataset Traceability:** Model inference outputs must map clearly to the teacher's rubric criteria and produce constructive textual feedback for the student.
