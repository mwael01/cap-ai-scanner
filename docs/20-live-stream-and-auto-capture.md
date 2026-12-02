# Persistent preview and automatic paper capture

The USB camera now has one persistent owner shared by preview, manual snapshots,
calibration, and automatic capture. Open `http://192.168.0.144:8001/` on the LAN.
The older capture-per-request timing record is preserved in
[the USB acceptance guide](19-usb-camera-and-calibration.md).

[Portrait camera mounting](21-portrait-camera-mount.md) adds saved browser preview
rotation for a physically quarter-turned camera while retaining native captures.

## Operator workflow

1. Open **Scan exams** on the Pi and choose the target exam. Use **Exam papers &
   PDFs** to prepare the exam and download personalized copies for the roster.
2. Select **Start scanning**. The Pi keeps the selected exam and scan state
   across browser sessions. Open **Show live preview** to align the page if needed.
3. Insert a well-lit exam with all four printed ArUco IDs **0–3** visible. Hold it
   still for approximately 0.8 seconds. The live preview draws boxes around
   recognized markers. A steady page can be captured when its outer edge blends
   into the background. Tilted sheets can be straightened if all four markers
   are readable and fit the printed layout.
4. The Pi saves the original full-resolution JPEG and publishes a pending queue
   record. Replace it with the next sheet. A different, stable QR for the target
   exam can trigger capture without a one-second empty gap between pages. Holding
   the same sheet still does not queue it again.
5. **Recent page scans** shows processing state and links to the original and
   annotated evidence. The Pi checks the QR against the target exam version,
   links the student, and scores multiple-choice and true/false questions locally.
   The selected exam is recorded with each queued frame.
6. **Saved student scores** shows completed sets of pages. Written responses are
   saved as question crops and remain pending for AI grading. SQLite retains
   the results offline. A configured and enabled Supabase worker wakes after each
   save and retries queued scores and images after connectivity returns.

Open **Diagnostics** for camera tests, calibration, test history, and peripherals.
Pause scanning while positioning a checkerboard. Manual testing and calibration
use the shared camera stream. Existing APIs are available through `/docs`.

## Performance and resource choices

- The worker requests native 1920×1080 MJPEG, drains the camera continuously, and
  sends a limited number of compressed frames to the main process. It avoids
  full-resolution BGR conversion when native MJPEG is available. UVC padding after
  the JPEG end marker is removed without recompressing the image.
- Preview defaults to 10 FPS, fits within 640×480, and uses JPEG quality 75. Preview
  is encoded once and shared by up to four viewers. Each consumer takes the latest
  frame; a slow connection does not build a frame backlog.
- Motion checks use JPEG grayscale thumbnails reduced by eight. Stable scenes
  receive a bounded ArUco check every two seconds, even without a visible paper
  outline. Scene changes can trigger an earlier retry. After capture, brief
  outages of individual markers keep the current page latched. The scanner
  re-arms after the expected markers have been absent for at least one second.
- Full quality checks and OMR run only after a confirmed frame is queued or an
  operator explicitly requests a manual test/grade. Scanner events push cached
  state and periodic telemetry; these updates do not trigger camera checks.
- When a strongly tilted page loses far-corner markers at reduced resolution,
  the scanner retries at native resolution. Grading also retries alignment with
  native marker coordinates when the first fit exceeds the template tolerance.
  If alignment still fails, flatten the page and check that the printed exam
  matches the selected version.
- A stalled/disconnected camera worker is killed and restarted. Old frames cannot
  satisfy a new snapshot request. There is no automatic fallback to demo images.
- With automatic capture paused and no preview viewers or snapshot requests, the
  camera session idles out after about 15 seconds. Automatic capture keeps the
  camera session warm so motion detection can continue when the browser is closed.

## Exposure behavior

Reopening the camera for every preview used to restart exposure settling on every
request. The persistent session removes that repeated reset. The software also
attempts a manual-exposure control once when opening the camera and reports whether
the driver accepts it.

The attached **Jieli USB PHY 2.0** exposes no standard exposure control through
V4L2; its exposure-lock attempt returns false. The dashboard explicitly reports
that firmware auto exposure remains active. This software cannot promise fixed
brightness on that device. Use steady scan-box lighting and avoid large changes in
the background. A different webcam with supported manual exposure is required for
a reliable exposure lock through this API. No undocumented vendor controls or
per-frame brightness normalization are applied to grading evidence.

## Durable queue and recovery

Queue storage is under `edge/data/capture_queue/`, alongside the configured student
database. It uses its own `capture_queue.db`; the schema-v2 student DB and prior
calibration evidence are preserved. Original JPEGs are flushed and atomically
renamed before publishing jobs. Checksums are verified before analysis and when
serving a queued original. Completed frames and reports are retained.

The pending/running queue limit defaults to 10. A full queue or low disk reserve
stops additional saves with visible guidance; existing evidence is not deleted.
Interrupted running jobs resume on startup. The capture latch survives restart,
requiring sheet removal before another capture. Queued grading uses the job ID as
the submission ID: recovery after a database commit does not create a duplicate
submission. Camera/processing-busy errors remain retryable; other failures retain
the raw frame and their error detail for review.

Background reports mark `timing_scope: background_processing`. Their processing
time does not include time waiting in the queue. A selected stream frame's
`capture_ms: 0` means selection of an already acquired camera frame, not zero
sensor exposure time. Queue creation/start/finish timestamps retain the wait and
analysis boundaries separately.

## Configuration

```dotenv
USB_STREAM_FPS=10
USB_PREVIEW_QUALITY=75
USB_LOCK_EXPOSURE=true
# Only for cameras with a supported manual exposure control:
# USB_EXPOSURE_VALUE=100
AUTO_CAPTURE_ENABLED=true
PAPER_STABLE_S=0.8
PAPER_DETECTION_HZ=4
CAPTURE_QUEUE_LIMIT=10
```

Saved automatic-capture options take precedence over the initial enabled default
after the first dashboard change. Preview never depends on the enabled toggle.
The USB native resolution/device settings from the earlier guide still apply.
Changing camera optics or resolution still requires a matching lens calibration.

| Route | Purpose |
| --- | --- |
| `GET /preview/stream` | Shared multipart MJPEG preview |
| `GET /preview` | Fresh single JPEG for existing clients |
| `GET /scanner/status` | Cached detector, camera, and queue status |
| `GET /scanner/events` | Server-sent status/queue events |
| `POST /scanner/config` | Persist enabled state and optional saved `exam_id` |
| `GET /scanner/jobs/{id}` | Retained job metadata and analysis/grade report |
| `GET /scanner/jobs/{id}/raw.jpg` | Checksum-verified original queued JPEG |

## Verification scope

Tests cover stream framing, UVC padding, shared viewers, dropping slow-client
backlogs, actual HTTP disconnect cleanup, stalled worker recovery, idle gating,
stable corners, marker requirements, duplicate suppression/removal, durable queue
limits/recovery, checksum failures, and idempotent handoff into existing OMR and
student persistence. The optical fixtures are synthetic and do not establish
physical grading accuracy. A real printed sheet and checkerboard still need to be
positioned for final rig calibration and optical grading acceptance.

### Pi verification — 2026-11-11

Verified on the deployed Pi 3B at `192.168.0.144`, using the attached Jieli camera:

| Measurement/check | Observed result |
| --- | --- |
| Regression suite | 132 tests passed on Pi in 85.145 s; 132 passed locally |
| Steady LAN preview | 121 complete JPEGs over a 12 s sample; 9.90 FPS |
| Frame spacing | Median 103.32 ms; maximum observed gap 351.30 ms |
| First preview frame, camera already warm | 126.10 ms |
| Warm 1920×1080 snapshot and explicit quality test | Frame wait 79.45 ms; test total 324.67 ms |
| Camera sharing | One worker throughout steady tests; multiple consumers shared it |
| Disconnect cleanup | Viewer count returned to zero after real browser pause/close and an HTTP client disconnect regression |
| Preview CPU, 10 s sample | Main process 62.6% plus worker 2.7% of one core, about 16.3% of the four-core capacity |
| Waiting without preview, 10 s sample | Main process 11.4% plus worker 3.3% of one core, about 3.7% of four-core capacity |
| Python process RSS during preview | Main 91.76 MiB; camera worker 47.99 MiB |
| Automatic capture idle | Enabled, waiting for paper, zero marker checks without a suitable paper candidate |
| Dashboard | Single stream request, mobile layout, pause/resume, detector toggle, and queued-report inspection verified |

These are short measurements on the current scene, not sustained-load guarantees.
The memory figures exclude the uv launcher, kernel USB buffers, and the OS.
The explicit snapshot was correctly rejected for missing markers, so this does
not measure physical OMR accuracy or end-to-end grading latency. Real optical
grading and calibration still require the printed sheet and checkerboard.

Verification logs, stream/CPU measurements, and a source backup are retained under
`edge/data/verification/live-preview-2026-11-11/` on the Pi. Existing schema-v2
records and earlier capture/calibration evidence were preserved. The systemd
service remains running and enabled at boot.
