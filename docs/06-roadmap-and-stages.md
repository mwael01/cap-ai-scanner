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

1. Generate the standardized A4 template and verify alignment and ROI slicing.
2. Build objective grading first, with a CPU-friendly local OpenCV baseline and
   compact model evaluation; no cloud inference is required for objective exams.
3. Add handwriting recognition and teacher-rubric scoring using prepared models.
4. Integrate the laptop FastAPI backend and SQLite, sharing the pipeline between Pi
   capture and direct image upload.
5. Build the exhibition dashboard, calibration evidence, and grading analytics.
6. Measure full end-to-end performance and accuracy on held-out, real camera samples.

Retain the targets of at least 85% overall grading accuracy and at most five seconds
from scan trigger to rendered result. They remain unverified until integration.
Do not present synthetic samples, confidence values, or illustrative metrics as
measured model accuracy. Final sensor calibration must use the assembled physical rig.

## Per-phase completion record

Record the commands run, observed results, known limitations, and manual reproduction
steps in the relevant setup or feature document. Update this table when a phase
passes. Commit code, lockfiles, and documentation together; exclude passwords,
private environment files, generated captures, and virtual environments.
