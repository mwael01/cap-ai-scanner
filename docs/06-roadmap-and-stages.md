# Implementation Roadmap and Phase Gates

The capture-node phases, local CV/OMR, and SQLite persistence are implemented in
mock mode. Milestone 7.5 adds the implemented student foundation before cloud
synchronization, heavy AI, hosting, and full dashboards.
Each phase ends with verification evidence,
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
| 5. Reliable operation | Recovery/error telemetry, endurance/burst checks, supervised restart and GPIO cleanup | Repeated captures and recovery tests pass | Passed in mock-camera / real-LED mode: 62 tests, 150 captures, burst, crash/stop recovery and reboot |
| 6. Template and local CV/OMR | Printable A4 PDF, versioned ROIs, optional measured undistortion, local homography, objective scoring, crops and annotations | Synthetic scores and changed keys verified; Pi latency and memory measured | Passed in mock-camera / real-LED mode: 76 tests, 30 scans, p95 486.44 ms, peak 119.13 MiB, fresh-start and concurrent grading checks; [verification](14-local-omr.md) |
| 7. Local persistence and offline mode | Atomic SQLite records/JPEGs, saved exam/key snapshots, manual student IDs, paginated history, disk-pressure handling | Offline grading, interrupted-write recovery, and data/image retention across restart/reboot | Passed in mock mode: 93 tests; restart/reboot persistence; 34 scans/204 verified images; repeated-run p95 750.65 ms. Cold first scan 1.21 s remains above target; [verification](15-local-persistence.md) |
| 7.5. Student foundation | SQLite-v2 roster, classes/subjects, CSV preview/import, assignments, student QR/manual fallback, unassigned review, grading revisions and progress APIs | Migration preserves records/JPEGs; roster/import/QR/review/average scenarios and offline restart tests pass | Implemented and verified on host/Pi: schema-v2 migration, API/QR/progress tests and restart persistence; [evidence](17-student-foundation.md) |
| 7.8. Hardware peripherals | Retire discrete LEDs (BCM24/25); transistor buzzer driver (BCM23), scan box LED strip power switch (BCM12), and 1.54" SPI ST7789 display integration | Buzzer audibly beeps on accept/reject; BCM12 powers light before capture and turns off; ST7789 displays live IP, status, focus/ArUco metrics, and instant scores; discrete LEDs retired | Planned; circuits, pinout, and implementation plan documented in [18-hardware-peripherals.md](18-hardware-peripherals.md); awaits user authorization |

The user explicitly authorized Phase 3 with demo images after reformatting the Pi.
Restore the edge environment and configure mock mode; do not resume physical camera
troubleshooting during these phases. The user subsequently authorized Phase 4.
See [the quality verification record](11-edge-image-quality.md). Phase 5 was
subsequently authorized and passed; see [the reliability record](13-edge-reliability.md).
The user authorized Milestone 6 after reviewing the updated edge/cloud targets.
The user subsequently authorized Milestone 7 and approved documentation of the
student extension, then authorized implementation of Milestone 7.5. The local
student foundation is deployed with a verified schema-v2 migration. Cloud sync
follows in Milestone 8. Synthetic images establish integration behavior,
not optical calibration or model accuracy.
The user also requested physical acceptance indicators and later identified the
buzzer as TMB12A05 (active). Feedback must be brief, with both LEDs off afterward.
See [the indicator guide](12-capture-indicators.md). This extension does
not complete the deferred physical camera gate; buzzer hardware acceptance also
remains pending independently of Phase 5 software reliability.

## Later integration milestones

1. **Milestone 6: Standardized Template, Edge Homography Warp & Local OMR:** Implemented; see [the local OMR guide](14-local-omr.md). Optional measured lens correction is supported; physical calibration remains deferred.
2. **Milestone 7: Local SQLite Persistence & Offline Mode:** Implemented; see [the persistence guide](15-local-persistence.md). Successful scans, scores, images, and exam snapshots persist locally without internet or a runtime laptop.
3. **Milestone 7.5: Students, Rosters & Progress Foundation:** Implement the [agreed student specification](16-students-and-progress.md): safe schema-v2 migration, canonical identities, multiple teaching groups/subjects, CSV previewed updates, assignments, QR sheets/manual fallback, retained unassigned work, correction history and progress calculations. Verify API/print workflows before building cloud sync or dashboards.
4. **Milestone 7.8: Hardware Peripherals Integration (Display & Buzzer Feedback, BCM12 Illumination):** Implement the [hardware peripheral specification](18-hardware-peripherals.md): retire discrete BCM24/BCM25 LEDs and consolidate feedback entirely into the 1.54" SPI ST7789 full-color display ($240 \times 240$, rendering real-time IP, readiness, optical focus/ArUco metrics, and instant OMR scores) and the TMB12A05 active buzzer on BCM23 (via NPN transistor driver 2N2222 + 1N4148 diode + 1kΩ/10kΩ resistors); add automated pre-capture scan box illumination on BCM12 (via TIP122 Darlington or N-MOSFET switch) with warm-up stabilization and post-capture turn-off.
5. **Milestone 8: Cloud Persistence & Bidirectional Sync (Supabase):** Provision matching student/assignment/grading-history tables and public `exam-scans` bucket; synchronize roster metadata in both directions and upload submissions/images. Preserve stable IDs, handle retries idempotently, pull progress metadata, and require teacher resolution for edit conflicts. No login/RLS barriers.
6. **Milestone 9: Heavy AI Microservice (Google Colab Training & Hugging Face Spaces Serving):** Train TrOCR and DeBERTa-v3 on Colab, export ONNX models and deploy the FastAPI service. Respect active question scopes, final/pending states, logical exam versions and correction history when scoring or regrading.
7. **Milestone 10: Local Edge Dashboard on Raspberry Pi:** Deliver camera alignment, diagnostics and local results plus full core roster/CSV import, group/assignment management, student QR printing/manual selection, unassigned review, teacher corrections, individual progress and CSV/PDF reports. Bundle assets for offline use; show metadata freshness, missing/pending states and sync conflicts.
8. **Milestone 11: Online Teacher Web Dashboard (Vercel):** Deliver matching roster/import/assignment/review/progress tools using React + Vite + Tailwind + `shadcn/ui`, alongside classroom analytics, exam/rubric management and the calibration hub. Verify parity with local points-weighted/latest-final/missing-zero calculations and grading history.
9. **Milestone 12: End-to-End Hybrid System Verification:** Validate complete scan-to-grade workflow ensuring $\le 1.0\text{s}$ for local OMR, $\le 5.0\text{s}$ for cloud essay grading, and $\ge 85\%$ overall grading accuracy across held-out real camera test sheets. Verify roster migration, identity/review, offline/cloud progress parity and teacher corrections. Measure cold/warm scans separately and resolve the current 1.21 s cold-start local timing miss.

Retain the targets of at least 85% overall grading accuracy and at most five seconds
from scan trigger to rendered result (sub-second $\le 1.0\text{s}$ for local OMR). They remain unverified until integration.
Do not present synthetic samples, confidence values, or illustrative metrics as
measured model accuracy. Final sensor calibration must use the assembled physical rig.

## Per-phase completion record

Record the commands run, observed results, known limitations, and manual reproduction
steps in the relevant setup or feature document. Update this table when a phase
passes. Commit code, lockfiles, and documentation together; exclude passwords,
private environment files, generated captures, and virtual environments.
