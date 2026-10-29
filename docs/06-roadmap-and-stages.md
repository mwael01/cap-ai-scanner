# Implementation Roadmap and Phase Gates

The immediate milestone is a reliable Raspberry Pi capture node. Model inference,
hosting, and the dashboard are deferred. Each phase ends with verification evidence,
updated documentation, and a focused local Git commit. Wait for the user's
confirmation before starting the next phase; do not push commits unless requested.

## Raspberry Pi phases

| Phase | Deliverables | Acceptance gate | Status |
| --- | --- | --- | --- |
| 1. Reproducible environment | Independent `edge/` project, `uv.lock`, example configuration, task commands, setup documentation | Locked installation and environment checks pass on the laptop and Pi; no heavy ML dependencies | Passed; user confirmed |
| 2. Camera capture | `rpicam-still` wrapper, full-resolution JPEG capture, preview, capture timing | Ten consecutive 2592 × 1944 captures succeed; downloaded samples are readable | Software tested; physical acceptance deferred by user while the camera fault remains unresolved |
| 3. Edge HTTP service | `/health`, `/preview`, `/capture`, demo JPEGs, and `MOCK_CAMERA=true` | Laptop accesses all endpoints; mock mode works without hardware; service survives Pi reboot | Passed in mock mode; user authorized Phase 4 |
| 4. Image quality checks | Laplacian sharpness, ArUco IDs 0–3, lighting checks, `/quality`, response telemetry | Blur and missing markers produce corresponding measurable changes | Passed in mock mode; user authorized Phase 5 |
| 4 extension. Acceptance indicators | Brief green/red pulses, synchronized success/failure beep patterns, optional active/passive buzzer | Correct feedback, automatic all-off, cancellation, and physical LED/sound observation | 53 tests pass on laptop/Pi; real LEDs on BCM24/25 confirmed and integrated; TMB12A05 active buzzer on BCM23 disabled pending transistor driver |
| 5. Reliable operation | Recovery/error telemetry, endurance/burst checks, supervised restart and GPIO cleanup | Repeated captures and recovery tests pass | Passed in mock-camera / real-LED mode: 62 tests, 150 captures, burst, crash/stop recovery and reboot; next host integration milestone awaits confirmation |

The user explicitly authorized Phase 3 with demo images after reformatting the Pi.
Restore the edge environment and configure mock mode; do not resume physical camera
troubleshooting during these phases. The user subsequently authorized Phase 4.
See [the quality verification record](11-edge-image-quality.md). Phase 5 was
subsequently authorized and passed; see [the reliability record](13-edge-reliability.md).
Wait for confirmation before starting host integration. Synthetic images establish integration behavior,
not optical calibration or model accuracy.
The user also requested physical acceptance indicators and later identified the
buzzer as TMB12A05 (active). Feedback must be brief, with both LEDs off afterward.
See [the indicator guide](12-capture-indicators.md). This extension does
not complete the deferred physical camera gate; buzzer hardware acceptance also
remains pending independently of Phase 5 software reliability.

## Later integration milestones

1. **Milestone 6: Standardized Template, Edge Homography Warp & Local OMR:** Generate the standardized A4 ArUco template and implement on-device lens undistortion, perspective warping, ROI slicing, and deterministic bubble grading on the Pi in $< 800\text{ ms}$.
2. **Milestone 7: Local SQLite Persistence & Offline Mode:** Implement local `scanner_local.db` storage on the Pi to store scans, scores, and annotated overlays with zero internet dependency.
3. **Milestone 8: Cloud Persistence & Sync Agent (Supabase):** Provision Supabase PostgreSQL schema and public Storage Bucket (`exam-scans`), and implement the Pi's background sync client to push local scans and scores to the cloud when online.
4. **Milestone 9: Heavy AI Microservice (Google Colab Training & Hugging Face Spaces Serving):** Train TrOCR (handwriting OCR) and DeBERTa-v3 (essay grading) on Google Colab (T4 GPU), export ONNX models, and deploy the containerized FastAPI scoring microservice to Hugging Face Spaces.
5. **Milestone 10: Local Edge Dashboard on Raspberry Pi:** Implement lightweight web preview UI on the Pi (`http://<pi-ip>:8001/`) providing low-latency camera alignment stream (`/preview`), real-time optical diagnostics, and immediate locally scored result display.
6. **Milestone 11: Online Teacher Web Dashboard (Vercel):** Build and deploy React + Vite + Tailwind + `shadcn/ui` application on Vercel featuring class performance analytics (distributions, difficulty indices, concept mastery), an exam/answer-key manager, live submission viewer, and sensor calibration hub.
7. **Milestone 12: End-to-End Hybrid System Verification:** Validate complete scan-to-grade workflow ensuring $\le 1.0\text{s}$ for local OMR, $\le 5.0\text{s}$ for cloud essay grading, and $\ge 85\%$ overall grading accuracy across held-out real camera test sheets.

Retain the targets of at least 85% overall grading accuracy and at most five seconds
from scan trigger to rendered result (sub-second $\le 1.0\text{s}$ for local OMR). They remain unverified until integration.
Do not present synthetic samples, confidence values, or illustrative metrics as
measured model accuracy. Final sensor calibration must use the assembled physical rig.

## Per-phase completion record

Record the commands run, observed results, known limitations, and manual reproduction
steps in the relevant setup or feature document. Update this table when a phase
passes. Commit code, lockfiles, and documentation together; exclude passwords,
private environment files, generated captures, and virtual environments.
