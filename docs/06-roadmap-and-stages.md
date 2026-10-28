# Implementation Roadmap and Phase Gates

The immediate milestone is a reliable Raspberry Pi capture node. Model inference,
hosting, and the dashboard are deferred. Each phase ends with verification evidence,
updated documentation, and a focused local Git commit. Wait for the user's
confirmation before starting the next phase; do not push commits unless requested.

## Raspberry Pi phases

| Phase | Deliverables | Acceptance gate | Status |
| --- | --- | --- | --- |
| 1. Reproducible environment | Independent `edge/` project, `uv.lock`, example configuration, task commands, setup documentation | Locked installation and environment checks pass on the laptop and Pi; no heavy ML dependencies | Passed; user confirmed |
| 2. Camera capture | `rpicam-still` wrapper, full-resolution JPEG capture, preview, capture timing | Ten consecutive 2592 × 1944 captures succeed; downloaded samples are readable | Software implemented; hardware acceptance pending camera frame timeout and stand positioning |
| 3. Edge HTTP service | `/health`, `/preview`, `/capture`, and `MOCK_CAMERA=true` | Laptop accesses all endpoints; mock mode works without hardware | Planned |
| 4. Image quality checks | Laplacian sharpness, ArUco IDs 0–3, response telemetry | Blur and missing markers produce corresponding measurable changes | Planned |
| 5. Reliable operation | systemd startup, timeouts, camera-busy handling, logs, recovery instructions | Reboot startup, repeated captures, and recovery tests pass | Planned |

Phase 2 is currently authorized. Wait for confirmation before Phase 3. The camera
and stand are not positioned yet, so printed-page readability and document focus
cannot be accepted from the current capture tests.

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
