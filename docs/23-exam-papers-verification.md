# Personalized exam papers and virtual scan verification

Verified on 2026-11-16 using generated papers, without physical exam sheets.
This extends the [student foundation](17-student-foundation.md). It is functional
integration evidence, not a physical OMR accuracy claim.

## Workflow

Open `/exam-papers` on the scanner. Load or edit a JSON exam definition, save an
immutable exam, select roster students, and download their A4 PDF. The included
definition is [virtual-science.json](../templates/exams/virtual-science.json).
The first editor is a structured JSON editor; arbitrary existing PDFs are not
automatically converted into detectable exam layouts.
Each save creates a separate logical assessment; grading corrections to an
existing attempt use the retained teacher-review workflow.

Each page contains the student's printed name and school ID, exam title, subject,
class, date, instructions, four ArUco corner markers, and a page identity QR.
English and Arabic text use the bundled Cairo font and redistribution license;
Arabic requires Pillow's RAQM support, available on the Pi. Text that cannot fit
is rejected rather than silently clipped.

The QR carries canonical student, saved exam and random printed-attempt UUIDs,
page number, and total pages. Names are for people; identity does not depend on
OCR or a name/email match. Each PDF download creates a fresh attempt per student.
Keep pages from the same printed copy together. Answer keys stay in the saved
exam and are excluded from the student PDF.

The generated layout supports MCQ with four choices and true/false with two choices,
custom question/option text, and positive question points. Up to four questions fit
per page, with at most 100 questions/25 pages per exam and 50 pages per download.
A lossless grayscale PDF writer preserves the exact A4 geometry used by grading.
Generation uses existing NumPy, OpenCV and Pillow packages; ReportLab and heavy ML
frameworks are not runtime requirements.

Select that saved exam for camera capture or automatic background analysis. The
paper QR must match the selected exam/version. Alternatively upload JPEGs through
this workspace; they use the same quality, calibrated warp, QR, OMR, annotation and
persistence path. The upload route accepts a raw JPEG body up to 10 MiB/12 megapixels.

## Collection and scoring

- Pages may arrive out of order, interleaved between students, and across restarts.
  Printed-attempt UUIDs prevent combining different copies.
- Each page's first accepted report and image bytes are durable. A repeat returns
  its existing result and cannot add points or overwrite evidence. Download a new
  printed attempt to perform a fresh scan attempt.
- The full grade becomes one normal submission only after every page is present.
  All objective question IDs must be covered exactly. Each page's raw, warped and
  annotated images remain inspectable.
- A partial attempt is pending locally, even after assignment closure; it is not a
  missing zero. Final grades use existing points-weighted progress and correction
  history. Multiple/uncertain marks require teacher review.
- Unreadable/wrong-exam QR, unknown/archived roster identity, manual mismatch, and
  cross-student attempt reuse are rejected. Manual selection cannot bypass packet
  metadata. Fix the selection/roster or rescan. Legacy templates retain their
  existing manual/unassigned scan behavior.
- Page collection and final submission commit together. An injected final-write
  failure rolls back that page; retry completes the same attempt once.

Three additive tables hold paper attempts, pages and images:
`local_paper_attempts`, `local_paper_pages`, `local_paper_images`. Schema-v2 records,
original reports, grading history and original image bytes are retained. Partial
page collections are local bookkeeping and are not currently synchronized. Cloud
analytics cannot yet represent an unfinished collection; use the scanner workspace
for pending status. Completed attempts use normal submission sync when configured.

## Dashboard access and API

The local dashboard links to `/exam-papers`. The React remote dashboard's Exams
page opens this same workspace using the configured Edge URL. The browser must be
able to reach the scanner. This is not an independent cloud PDF generator; the
React changes still need the usual frontend deployment.

| Operation | Endpoint |
| --- | --- |
| Preparation/download/upload workspace | `GET /exam-papers` |
| List prepared papers | `GET /papers/local` |
| Save content and answer key | `POST /papers/local` |
| Download batch | `POST /papers/local/{exam_id}/pdf`, `{"student_refs":["<uuid>"]}` |
| Upload one JPEG through normal grading | `POST /api/scan/upload?exam_id=<uuid>` |
| Capture one camera page | Existing `POST /grade`, `{"exam_id":"<uuid>"}` |
| List page collections | `GET /papers/local/attempts?exam_id=<uuid>` |
| Inspect a page | `GET /papers/local/attempts/{attempt_id}/pages/{page}/images/{raw|warped|annotated}` |
| Final grade, revisions and progress | Existing submission/student APIs |

## Evidence and limits

- Host full regression suite: **181 tests pass**. The paper suite also passes on
  the Pi. Frontend production build, three frontend progress tests, camera-view
  JavaScript tests and Ruff checks pass.
  One host run during a concurrent build hit existing camera-stub deadline and
  display-timer assertions; the final full run passed without that concurrent
  load. Those checks remain sensitive to host scheduling.
- Acceptance covers PDF sizing, weighted/blank scores, reversed/interleaved pages,
  pending after closure, duplicate retention, separate attempts, identity errors,
  restart persistence, and final-write failure/rollback.
- The deterministic QR sweep covers 32 UUID combinations plus the exact valid QR
  pattern observed to fail on the Pi. Both flat printed identity and perspective,
  rotated 1920x1080 USB fixtures must decode correctly. OpenCV's alternative
  `QRCodeDetectorAruco` finder handles the observed standard-finder failure using
  the existing installation.
- A real HTTP download produces **four A4 PDF pages for two students**. The host
  renders them with Poppler. The Pi extracts the lossless page image streams because
  Poppler is absent; that fallback does not verify an independent PDF renderer.
- Known answers drawn on downloaded pages are transformed to virtual USB camera
  frames, JPEG encoded and uploaded. Reversed pages, interleaved students and a
  duplicate still yield **5/8 (62.5%)** and **8/8 (100%)**, one final grade per student.
- An unloaded Pi run of five virtual scans measured **915.61 ms p95**. A run
  overlapping regression tests measured **1150.87 ms p95**. These small functional
  samples exclude camera capture, upload/network transfer and PDF preparation;
  they are not a sustained latency benchmark. The earlier cold-capture gap and
  physical end-to-end target remain open. Loaded-run bubble scoring was about
  5–21 ms per page.
- Sampled Pi service RSS was **129636 KiB (126.6 MiB)**, not a measured peak. The
  physical scanner remained active alongside the hardware-disabled test service.
- Progress and image hashes passed a recheck after isolated Pi service restart.
  Existing physical calibration settings were not changed.
- Playwright verified saving an exam, selecting students, an actual PDF download,
  JPEG uploads, duplicate feedback and annotated image display. Rendered PDF pages
  were visually inspected for text, metadata, markers, layout and page labels.

Printed-paper accuracy, pen/pencil/eraser variation, actual camera capture,
lighting/focus calibration and cloud/dashboard parity remain unverified. Real
exams were unavailable; created verification records are clearly labeled `VIRTUAL`.

## Reproduce and artifacts

Start an isolated service with all camera/GPIO/SPI outputs disabled:

```bash
cd edge
LOCAL_DB_PATH=/tmp/cap-paper-test/scanner_local.db \
CAPTURE_DIR=/tmp/cap-paper-test/captures \
CALIBRATION_DIR=/tmp/cap-paper-test/calibration \
uv run --locked --no-sync uvicorn edge_node.verify_papers:verification_app \
  --factory --host 0.0.0.0 --port 8002
```

Then, in a second terminal:

```bash
make edge-verify-papers EDGE_URL=http://127.0.0.1:8002
# After restarting the service, recheck without creating another dataset:
cd edge
uv run --locked --no-sync python -m edge_node.verify_papers \
  --url http://127.0.0.1:8002 --verify-only
```

The verifier deliberately retains its synthetic records. Downloaded PDF, filled
JPEG fixtures, annotations and `verification.json` go to
`output/pdf/paper-verification/` by default. Use `--output` for separate runs.

Pi source, isolated database, logs and fixtures remain under
`/home/admin/cap-paper-verification-20261116/`; the unloaded run is in
`output/pdf-unloaded/`. The temporary workspace listens on
`http://192.168.0.144:8002/exam-papers` and is not a new boot service.

## Main-service deployment

The user ran the prepared installer on 2026-11-16. The feature is now available at
`http://192.168.0.144:8001/exam-papers` through the normal `cap-edge` system service.
Its paper-only overlay preserves the Pi release's existing sync behavior and
dashboard while adding the paper workspace link. All **19 installed source/asset
hashes** match the deployment manifest.

Source and a verified SQLite-consistent backup are retained at
`/home/admin/cap-ai-scanner/edge/data/paper-release-backup-20261116-173313/`.
The main database was **empty before installation**: zero students, exams,
submissions or image records. Thus the installer's original-row preservation count
is zero, not evidence that historical records were compared. The backup and active
database pass SQLite integrity checks and retain schema version 2.

The full PDF/download/upload/grade workflow also passed against port 8001. It adds
two clearly labeled virtual students, one exam, two final submissions, 12 question
results, 18 submission images, four paper pages and 12 retained page images. Grades
are **5/8 (62.5%)** and **8/8 (100%)**, and a separate progress/image-hash recheck
passes. This five-scan main-service run measured **958.47 ms processing p95**, with
the same small-sample and camera/network exclusions described above.

Main-service fixtures and `verification.json` are retained under
`/home/admin/cap-paper-verification-20261116/output/pdf-main/`; source/database audit
results are in `main-install-audit.json` beside the installation manifest.
Local copies of the main-service PDF and result are in
`output/pdf/paper-verification-main/`.

The main service's health response is currently **degraded because the configured
USB camera is unavailable**. The configured Jieli `/dev/v4l/by-id/...` device is
absent from the current camera list. Storage is available, and preparation and
uploaded-image grading work despite camera unavailability. No camera settings were
changed to conceal this hardware condition. Physical capture acceptance remains
open. The remote React dashboard changes have not been published to Vercel.
