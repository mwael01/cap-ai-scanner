# Milestone 6: Printable Template and Local CV/OMR

> This is the Milestone 6 behavior and verification record. [Milestone 7](15-local-persistence.md)
> now persists all successful grades and images in SQLite. Historical image URLs
> survive later scans and restarts; `/grade/latest` returns the durable archive.
> Live commit timing/indicator fields are returned by `POST /grade` only.

Milestone 6 adds a standalone, lightweight grading path on the Raspberry Pi.
It needs no runtime laptop, internet, Supabase, or cloud model. The earlier
`/capture`, `/quality`, and `/preview` contracts remain compatible.

## Implemented behavior

- Versioned A4 layout (`templates/layouts/a4-v1.json`) and printable PDF/PNG.
  The normalized page is **1654 × 2339** pixels. Four 120-pixel ArUco markers
  (`DICT_4X4_50`, IDs 0–3 clockwise from upper left) have an 80-pixel page inset.
- Five four-choice MCQs, five true/false questions, a student-ID crop, two
  short-answer crops, and a four-line essay crop. Only the **10 objective points**
  are scored locally. The printed example has a bundled science answer key.
- A separate `demo-v1` layout describes the older seven synthetic camera fixtures.
  It contains two short-answer crops and no essay crop. It is not the new printable
  sheet. Both layouts use the same example objective answer key.
- Quality checks run before grading. The previously detected full-frame marker
  corners are reused; there is no second marker detection when undistortion is off.
- Optional measured lens undistortion, followed by homography using all **16 marker
  corners**, mapped to the exact coordinates in the selected layout. Maximum
  corner reprojection error over 6 normalized pixels rejects the alignment.
- Full-frame grayscale decode and warp, per-option adaptive thresholding, and fill-density
  classification using **interior** ROIs so printed rings and boxes do not count
  as answers. Color annotation is allocated after scoring.
  Each sample uses a 25-pixel halo for a 51-pixel Gaussian threshold window
  (offset 15), preserving its local neighborhood without thresholding unused
  page pixels.
- Green correct, red incorrect/blank, amber multiple/uncertain question overlays;
  per-choice fill ratios, bounding boxes, selected/expected answers and feedback.
- One bounded in-memory result and its raw/warped/annotated/cropped JPEGs. A newer
  successful grade replaces it. There is no accumulating scan directory or history.
  Durable local SQLite storage is **Milestone 7**.

Mark ratios at or below **0.08** are unmarked; ratios at or above **0.30** are
marked. Values between these thresholds require teacher review. Multiple marked
choices also require review. Blank/wrong/multiple/uncertain answers receive zero
objective points; the latter two are explicitly flagged. These are provisional
synthetic-fixture thresholds, not trained confidence probabilities. Erasures and
crossed-out answers are not reliably interpreted; ambiguous cases require review.

Student IDs are not read yet. Handwritten crops report `pending_heavy_ai`; there
is no fabricated OCR, essay score, or complete-exam percentage. The reported
`objective_percentage` applies only to the ten objective questions.

## Run and inspect

```bash
make edge-setup
make exam-template
make edge-mock
```

The generator writes `templates/output/a4-v1.pdf`, `a4-v1.png`, and synthetic
`a4-perfect.jpg`, `a4-skewed.jpg`, and `a4-blank.jpg` 5MP test captures. These are
ignored generated artifacts; reproduce them with the committed layout/generator.
PDF generation uses the optional `print` dependency group (ReportLab/Pillow),
which is **not imported by the service or required in the Pi runtime environment**.
The generated PDF was rendered with Poppler and visually checked as a single A4
page. Print at **100% / actual size**; do not crop the markers.

On the currently deployed Pi, use `demo-v1` with the existing demo camera catalog:

```bash
curl -s http://192.168.0.144:8001/templates
curl -s -H 'Content-Type: application/json' \
  --data '{"template_id":"demo-v1"}' \
  'http://192.168.0.144:8001/grade?sample=demo-perfect'
curl -s -H 'Content-Type: application/json' \
  --data '{"template_id":"demo-v1"}' \
  'http://192.168.0.144:8001/grade?sample=demo-partial'
curl -s http://192.168.0.144:8001/grade/latest
```

Open an `images.annotated` URL from the response on the same host to inspect the
color overlay. `images.raw` preserves the original JPEG bytes. Crop names are
`student_id`, `q11`, `q12`, and (on `a4-v1`) `q13`. Images use `Cache-Control:
no-store`. Old capture IDs return 404 after the next successful grade or restart;
a rejected/failed request does not replace the previous successful grade.

For a physical scan of the new printed sheet, select `a4-v1`. Layout selection is
explicit: marker IDs locate the page, but cannot identify its exam or answer key.
Different layouts with identical fiducials are not automatically distinguishable.
The marker fit catches incompatible marker geometry; it cannot validate the text
or answer layout of an arbitrary sheet with matching markers.

A teacher-supplied key must contain exactly `q1`–`q10` and valid labels (A–D or T/F):

```json
{
  "template_id": "demo-v1",
  "answer_key": {
    "q1": "A", "q2": "C", "q3": "A", "q4": "D", "q5": "B",
    "q6": "T", "q7": "F", "q8": "T", "q9": "T", "q10": "F"
  }
}
```

This changes the perfect sample from **10/10 to 9/10** without changing pixels.
Omitting `answer_key` deliberately selects the bundled science example, not a
learned or inferred key. Questions and keys will be managed as saved exams in the
later persistence and teacher-dashboard milestones.

## HTTP contract

| Method | Path | Behavior |
| --- | --- | --- |
| GET | `/templates` | Supported layouts and versioned marker/question/crop geometry |
| POST | `/grade?sample=<id>` | Fresh capture, quality gate, local objective scoring; JSON body above |
| GET | `/grade/latest` | Last successful report, or 404 |
| GET | `/grade/{capture_id}/images/{name}` | JPEG from the current successful result, or 404 |

Successful `/grade` returns JSON containing existing capture metadata, quality
metrics, indicator state, `grading`, and image URLs. `grading` contains objective
scores, answers, crop statuses, normalized dimensions, undistortion flag,
reprojection error, thresholds, and `warp_ms`, `grading_ms`, `annotation_ms`, and
`ocr_ms` (zero: no OCR ran). Top-level `capture_ms`, `quality_ms`, and `total_ms`
are measured independently. Total includes request processing through final
indicator feedback, but excludes client transfer/rendering. Mock capture timing
measures disk loading, not sensor acquisition.

Quality or alignment rejection returns 422. Invalid keys return 422 before camera
access; configuration/camera failures return 503; unexpected processing failures
return a logged generic 500. Invalid template names/JSON use FastAPI validation.
The same nonblocking camera lock covers the whole grading operation. Concurrent
image operations receive retryable 503, while `/health` stays responsive. Its
runtime `operation` is `grade` during processing.

For `/grade`, success feedback starts only after scoring finishes; this means
**scan processed**, not **student answered correctly**. An accepted 4/10 scan
still gets the success pulse. Alignment/quality/processing failures use the failure
pattern. Both LEDs turn off automatically. The actual TMB12A05 buzzer remains
**disabled** until its transistor driver is wired; GPIO23 is not driven.

## Optional measured lens calibration

Leave `LENS_CALIBRATION_PATH` unset until the physical camera works and intrinsic
calibration has been measured. A configured file must contain:

```text
version: 1
image_width: 2592
image_height: 1944
camera_matrix: measured finite 3 × 3 OpenCV K (positive fx/fy, last row 0/0/1)
distortion_coefficients: measured finite OpenCV coefficients (4, 5, or 8 values)
```

Use real JSON with these fields. Relative paths resolve from `edge/`. Calibration
is loaded for each grading request so a repaired file can recover without restart.
Invalid/missing configured calibration fails visibly instead of silently skipping
correction. With a lens profile, grading undistorts the full-resolution image
and maps detected marker coordinates using the same profile.

For personalized papers without a lens profile, grading can estimate a bounded
radial correction from the four printed markers. It applies the estimate only
when it substantially improves the fit and meets a stricter alignment
tolerance. The report includes `undistortion_applied` and the
`estimated_radial_coefficient` when an estimate was used. This per-page estimate
is separate from the camera profile saved in Diagnostics.

## Verification record

Run:

```bash
make check
make test
make edge-verify-grading EDGE_URL=http://192.168.0.144:8001 GRADING_CAPTURES=30
make edge-verify-quality EDGE_URL=http://192.168.0.144:8001
```

The grading checker refuses physical mode, checks known synthetic scores, downloads
and checks image dimensions, verifies negative quality cases, invalid-key handling,
last-result retention and LEDs switching off, and records timings/process memory
under ignored `edge/data/phase6-verification/`. It performs no service control.
Use a quiet service for timing checks; do not run the unit suite concurrently.
The configured gates are p95 total <1000 ms, p95 quality/CV/OMR/annotation <800 ms,
p95 OMR <300 ms, process high-water RSS <256 MiB, and RSS growth <=32 MiB.

On **2026-10-29**, the final implementation passed:

| Check | Observed result |
| --- | --- |
| Unit/integration suite | **76 tests** on development machine and Raspberry Pi; Ruff lint/format and lightweight environment checks pass on both |
| Repeated Pi grading | **30/30** successful scans; perfect and rotated samples **10/10**, partial sample **4/10** |
| Total processing | Mean **484.80 ms**, p95 **486.44 ms**, maximum **487.50 ms** |
| HTTP round trip | p95 **507.18 ms** from the development machine to the Pi |
| Quality + warp + OMR + annotation | p95 **479.30 ms** |
| OMR classification | p95 **31.89 ms** |
| Service process memory | Kernel peak RSS **119.13 MiB**; median first/last-five RSS change **+0.15 MiB** |
| First scan after service restart | **599.19 ms** processing, **622.13 ms** HTTP round trip |
| Eight simultaneous grading requests | **One 200**, **seven retryable 503** responses; health remained responsive during `grade`, maximum **85.03 ms** |
| Negative cases | Blurry/missing-marker/dark/uneven-light scans rejected; invalid key rejected; previous successful artifacts retained |
| Existing quality API regression | All seven reports, original captures, previews, and health/indicator updates pass |
| Indicators | Real BCM24/25 feedback enabled; both LEDs off after pulses; buzzer remains disabled |
| Print/geometry | Single A4 PDF rendered and visually inspected; new A4 blank/marked/projective fixtures and 90°/180° demo orientations pass on both machines |

Tests also cover a revised key changing the score, multiple/uncertain marks,
wrong-template alignment, raw-byte preservation, exact crop/image dimensions,
old-artifact eviction, processing-error recovery, explicit calibration validation,
and template/key repair without restarting the app. Unit tests use mock GPIO;
deployed HTTP checks exercise the actual LED configuration.

An initial Pi regression run found `demo-blurry.jpg` had the perfect sample's
bytes. Its prior contents were preserved in `/tmp/cap-phase6-demo-blurry-before.jpg`
and the committed blurry fixture restored. All demo assets now match the repository.
An initial full-page-threshold implementation exceeded the strict OMR/CV timing
gates on a later fresh-process run. Moving thresholding to the small ROI contexts
preserved the tested decisions and produced the final measurements above.

Ignored evidence includes `phase6-verification/report.json`, downloaded grading
JPEGs, `service-check.json` (first-scan/burst/health observations), and
`report-before-roi-optimization.json`. The service was restarted onto the final
code and remained active with automatic boot startup enabled. No new service
unit or private Pi configuration changes were required.

Synthetic tests establish deterministic integration behavior. They do **not**
prove real-paper OMR accuracy, sensor focus, actual exposure/capture latency, or
heavy-AI grading quality. The >=85% overall accuracy and <=5 s complete hybrid
workflow remain final integration targets. Camera hardware and buzzer acceptance
remain deferred. No cloud accounts, login/RLS configuration, or hosted models
are needed or changed in this milestone.

References: [OpenCV ArUco detection](https://docs.opencv.org/4.x/d5/dae/tutorial_aruco_detection.html),
[OpenCV camera calibration](https://docs.opencv.org/4.x/dc/dbb/tutorial_py_calibration.html).
