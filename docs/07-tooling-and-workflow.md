# Developer Tooling, `uv` Workflow & Productivity Stack (`07-tooling-and-workflow.md`)

## 1. Why Modern Tooling Matters for a Capstone Project

When building a multi-tier hardware + AI + full-stack project (`edge/` on Raspberry Pi + `backend/` on Laptop + `frontend/` in React + `notebooks/`), teams often lose hours debugging broken `pip` virtual environments, mismatched package versions between the Pi and the laptop, or running 4 separate terminal commands to start the app.

Below is the standardized tool stack for `cap-ai-scanner` that keeps development fast, clean, and reproducible.

---

## 2. Python Environment & Dependency Management: `uv`

We use **[`uv`](https://docs.astral.sh/uv/)** (by Astral) across the entire project instead of `pip`, `venv`, `conda`, or `poetry`.

### Why `uv`?
- **10–100x Faster Installs:** Resolves and installs PyTorch, OpenCV, and FastAPI in seconds using a global wheel cache.
- **Strict Separation Between Edge (Pi) and Cloud (Laptop):**
  - `edge/pyproject.toml` contains **only** lightweight packages for the Raspberry Pi ($\le 1\text{ GB}$ RAM): `fastapi`, `uvicorn`, `opencv-python-headless`, `numpy`, `requests`.
  - `backend/pyproject.toml` contains the full AI/CV stack for the laptop: `fastapi`, `uvicorn`, `sqlalchemy`, `opencv-python-headless`, `torch`, `torchvision`, `ultralytics`, `transformers`, `sentence-transformers`, `reportlab`, `pydantic`.
- **Deterministic Lockfiles (`uv.lock`):** Guarantees the exact same package versions work on every teammate's laptop and on exhibition day.
- **Zero Manual `source .venv/bin/activate` Needed:** Running `uv run ...` automatically uses the correct isolated environment.

### Core `uv` Commands for the Team
```bash
# 1. Initialize & sync the Backend environment (Host Laptop)
cd backend
uv sync
uv run uvicorn app.main:app --reload --port 8000

# 2. Initialize & sync the Edge environment (Raspberry Pi or Local Mock)
cd edge
uv sync
MOCK_CAMERA=true uv run uvicorn app:app --reload --port 8001

# 3. Add a new package cleanly
uv add <package-name>

# 4. Run one-off tools without installing them globally (via uvx)
uvx ruff check --fix .
uvx ruff format .
```

---

## 3. Frontend UI Stack: React + Vite + Tailwind CSS + `shadcn/ui`

For the web dashboard (`frontend/`), we pair **React + TypeScript + Vite + Tailwind CSS** with **[`shadcn/ui`](https://ui.shadcn.com/)**.

### Why `shadcn/ui` + Companion Libraries?
1. **`shadcn/ui` (Radix UI + Tailwind):**
   - Gives us full source ownership of accessible, high-contrast UI components (`Card`, `Tabs`, `Badge`, `Accordion`, `Dialog`, `Select`, `Slider`, `Sonner`, `Table`, `HoverCard`).
   - Built-in **Dark / Light Mode** support (dark mode looks especially sharp on an exhibition monitor next to glowing green/amber/red bounding boxes on the exam sheet).
2. **`shadcn/ui` Charts (`Recharts`):**
   - Renders publication-quality interactive charts for our **Sensor Calibration Curve** (Laplacian sharpness vs. stand height) and **AI Accuracy Proof ($\ge 85\%$)** right inside the browser.
3. **`@tanstack/react-query` (TanStack Query):**
   - Automatically polls `GET /api/system/status` every 3 seconds to show a live green **"Raspberry Pi Connected (48°C | 210MB RAM)"** badge in the header, and manages loading spinners during the $\le 5.0\text{s}$ scan-and-grade request.
4. **`react-zoom-pan-pinch`:**
   - Lets judges smoothly zoom and pan around the high-resolution $1654 \times 2339$ annotated exam sheet to inspect individual ArUco markers, OMR bubbles, and handwritten strokes.

---

## 4. Recommended Project Organization & Productivity Tools

To make developing, testing, and demonstrating the project effortless, we recommend and integrate the following lightweight tools:

### 4.1 Task Runner: `Justfile` (or `Makefile`)
Instead of remembering long `uv` and `npm` commands across multiple folders, a root `Justfile` (powered by [`just`](https://github.com/casey/just) or standard `make`) provides one-word shortcuts:
- `just setup` — Installs both `uv` environments (`backend/` & `edge/`) and frontend dependencies (`frontend/`).
- `just template` — Generates the printable A4 ArUco exam PDF (`templates/exam_sheet_v1.pdf`) and synthetic filled test sheets.
- `just seed` — Seeds the SQLite database with the default Grade 12 STEM exam key, rubric, calibration curves, and sample graded submissions.
- `just dev` — Starts the Mock Edge Server (`:8001`), FastAPI Backend (`:8000`), and React + `shadcn/ui` Frontend (`:5173`) in parallel.
- `just check` — Runs `uvx ruff check`, `uvx pytest`, and TypeScript typechecking.

### 4.2 Code Quality & Formatting: `Ruff` + `Pytest`
- **`Ruff` (`uvx ruff`):** Replaces `flake8`, `black`, and `isort` in a single Rust binary that runs in `<50ms`.
- **`Pytest` (`uv run pytest`):** Automated test suite that verifies:
  1. All 4 ArUco markers are detected and warped within $<150\text{ ms}$.
  2. Total scan-to-grade response time stays $\le 5.0\text{ seconds}$.
  3. AI model evaluation accuracy on the validation split stays $\ge 85\%$.

### 4.3 Printable Template Generation: `ReportLab` + `OpenCV`
- Rather than designing the exam sheet manually in Word or Canva (where pixel coordinates shift unpredictably when exported to PDF), a Python script using **`reportlab`** and **`opencv-python-headless`** programmatically draws the exact ArUco markers, bubble circles, and handwriting boxes at exact millimeter/pixel coordinates and simultaneously exports `template_v1.json`.
- This guarantees **100% zero-drift alignment** between the printed PDF paper and the OpenCV ROI slicer!

### 4.4 Dataset & Model Artifact Management: HuggingFace Hub / Local `assets/` Cache
- Fine-tuned model weights (`TrOCR` LoRA/checkpoint, `YOLOv8n-cls` `.pt`/`.onnx`, and `DeBERTa-v3`/`SBERT` weights) trained on Google Colab can be pushed to a free HuggingFace Hub repo (or downloaded once into `backend/app/ml/weights/` via a `just download-models` script) so git history stays fast and lightweight.

### 4.5 API Inspection & Hardware Debugging: FastAPI `/docs` (Swagger UI) + `httpie`
- FastAPI automatically serves an interactive OpenAPI dashboard at `http://localhost:8000/docs` and on the Pi at `http://<pi-ip>:8001/docs`, allowing you to test the Raspberry Pi camera and AI endpoints from any browser even before the React UI is open.
