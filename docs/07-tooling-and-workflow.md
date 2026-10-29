# Tooling and Workflow

## Implemented now

Python dependencies are managed with `uv`, never raw `pip`, Poetry, or manually
created virtual environments. The edge environment and lockfile live in `edge/`;
cloud AI inference dependencies belong in a separate `backend/` project.

From the repository root:

```bash
make help
make edge-setup
make edge-setup-gpio    # Pi only: include native GPIO driver after build prerequisites
make edge-check
make edge              # Start the HTTP service using edge/.env
make edge-mock         # Start the HTTP service with demo images
make demo-images       # Regenerate synthetic JPEGs on the laptop
make exam-template     # Printable A4 PDF/PNG + projective synthetic captures
make edge-capture       # On the Pi: one full-resolution JPEG
make edge-preview       # On the Pi: one 640x480 preview JPEG
make edge-capture-test  # On the Pi: ten consecutive full-resolution captures
make edge-verify-quality EDGE_URL=http://192.168.0.144:8001
make edge-verify-reliability EDGE_URL=http://192.168.0.144:8001 CAPTURES=150
make edge-verify-grading EDGE_URL=http://192.168.0.144:8001 GRADING_CAPTURES=30
make edge-verify-persistence EDGE_URL=http://192.168.0.144:8001
make check
make test
```

`make edge-setup` uses `uv sync --locked`. `make check` runs Ruff linting, a
non-mutating format check, and the environment smoke check. `make test` runs the
environment check and camera subprocess/filesystem tests using standard-library
`unittest`, plus HTTP/demo integration tests using FastAPI's TestClient. It does
not access camera hardware. Tests also measure blur, lighting, marker identity and
layout, rejection/recovery, and HTTP quality telemetry on synthetic images.
`make edge-verify-quality` requires a running mock HTTP service and verifies all
seven samples, JPEG bytes, quality decisions, previews, and health updates. It
refuses physical mode and writes a report under ignored `edge/data/`. Run it from
the laptop with `EDGE_URL` set to the Pi's address. It assumes default thresholds
and no concurrent captures during verification.
The [reliability guide](13-edge-reliability.md) covers endurance/concurrency checks,
process telemetry, file restoration, supervised recovery, and native GPIO cleanup.
The HTTP checker performs no service control; restart/crash tests are separate.
The test-only HTTP client is `httpx2`, as preferred by
the installed Starlette version; runtime edge dependencies remain unchanged.
Run setup first because verification uses `--no-sync` to avoid hidden installations.
The [local OMR guide](14-local-omr.md) covers printable templates, grading APIs,
answer-key changes, and on-device timing checks. `make exam-template` explicitly
selects the optional `print` group; ReportLab/Pillow are excluded from default
Pi service installs and never imported by the runtime. Generated PDFs and
synthetic 5MP fixtures live in ignored `templates/output/`.
The [persistence guide](15-local-persistence.md) covers saved exams, local history,
database backup, offline tests, and verifying the same records after a restart.
Persistence verification creates labeled synthetic records and retains them for review.
SQLite uses the Python standard library; no dependencies or lockfile changes are needed.

On the Pi, use `make edge-check-pi` to additionally require `rpicam-still` on PATH.
The checker does not open the camera, create captures, or start an HTTP service.
It prints package versions and fails on missing ArUco support or installed heavy
inference packages. It also exercises the compiled OpenCV/NumPy interface. With
`MOCK_CAMERA=true`, it validates the default demo image pair and does not require a
camera utility, even when `--require-camera-tools` is passed.

Python 3.13 is selected by `edge/.python-version`, matching the installed Pi
interpreter. The code targets Python 3.11+; other interpreter versions have not yet
been hardware-tested. The committed lockfile controls dependency versions across
ARM64 and the development laptop.

## Configuration and dependency updates

`edge/.env.example` documents the current defaults. An optional `edge/.env` is read
regardless of the working directory; process environment variables take precedence.
Real camera mode remains the default unless explicitly overridden. `MOCK_CAMERA=true`
selects disk-backed demo JPEGs. The reimaged Pi uses a private `edge/.env` with mock
mode enabled. `HOST` and `PORT` configure `python -m edge_node`. See the
[HTTP/demo guide](10-edge-service-and-demo-mode.md) and the historical
[capture guide](09-pi-camera-capture.md) for interfaces and hardware limitations.
Quality threshold environment variables and their calibration limits are explained
in the [image quality guide](11-edge-image-quality.md).
The [indicator guide](12-capture-indicators.md) covers separate feedback modes,
GPIO wiring, build prerequisites, and `uv`'s optional `gpio` dependency extra.
Use `edge-setup-gpio` for environment syncs when deploying physical indicators.

For an intentional dependency change:

```bash
cd edge
uv add <package-name>
uv sync --locked
uv run --locked --no-sync ruff check .
uv run --locked --no-sync ruff format --check .
uv run --locked --no-sync python -m edge_node.check
```

Keep heavy AI libraries out of the edge environment, including PyTorch,
Transformers, Ultralytics, ONNX Runtime, and Optimum. Heavy NLP/OCR inference
runs in the cloud container on Hugging Face Spaces, and model training takes place in Google Colab.
The Pi handles OpenCV homography warping, local OMR bubble scoring, and local SQLite caching.
Do not install `uvicorn[standard]` or GUI OpenCV extras without a demonstrated need.

## Planned tooling

Local CV/OMR and SQLite persistence are implemented in Milestones 6–7. The
[student foundation](16-students-and-progress.md) is now Milestone 7.5, before
cloud sync, heavy AI, dashboards and training notebooks. This documentation update
adds no migration files, dependencies or runnable student commands.

- **Student Foundation (SQLite v2):** Future backup/transactional migration, roster/CSV import, groups/subjects, assignments, QR/manual identification, review history and progress APIs. Preserve schema-v1 records and test offline/restart behavior before deployment.
- **Cloud Persistence & Sync (Supabase):** Matching roster/assignment/history schema and public `exam-scans` bucket with the agreed no-login/no-RLS application model. Use public `anon` credentials and bidirectional metadata synchronization, idempotent uploads and teacher-resolved conflicts.
- **Heavy AI Scoring Microservice (Hugging Face Spaces):** Containerized FastAPI service in `backend/` running ONNX Runtime / Optimum models (`TrOCR` handwriting OCR, `DeBERTa-v3` essay grading), managed with `uv` and tested with `pytest`.
- **Model Training (Google Colab):** Jupyter notebooks in `notebooks/` leveraging free T4 GPUs for training, evaluation curves, and ONNX export.
- **Online Teacher Dashboard (Vercel):** React + TypeScript + Vite + Tailwind + `shadcn/ui` in `frontend/`, with roster/import/review/progress tools and class analytics.
- **Local Edge Dashboard (Raspberry Pi):** Lightweight embedded UI in `edge/` with preview/diagnostics/results plus the same core student tools, bundled offline assets and local data freshness indicators.

Future acceptance includes CSV update idempotency, QR/manual/unassigned flows,
safe migration, corrected-grade history, deadline-based missing zeros, and matching
local/cloud progress fixtures. Current 93-test evidence and the cold-start timing
gap remain recorded in Milestone 7; planned features are not new passing tests.

Add task commands as their services become runnable. Use Ruff for Python linting
and formatting, and keep camera and API tests independent of physical hardware.
Commit each verified phase with its updated documentation and wait for user
confirmation before proceeding.

## References

- [uv installation](https://docs.astral.sh/uv/getting-started/installation/)
- [uv project environment management](https://docs.astral.sh/uv/concepts/projects/sync/)
- [Pydantic Settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)
- [Pi setup and verification](08-pi-setup.md)
