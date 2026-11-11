# USB camera and local calibration workspace

The edge service uses an attached USB webcam through OpenCV/V4L2 by default.
It runs on the Pi or a Linux laptop with the same lightweight edge dependencies.
The CSI provider (`CAMERA_BACKEND=rpicam`) and explicit disk demo mode
(`MOCK_CAMERA=true`) remain available. Camera failure never selects demo images.

## Start on the machine with the camera

```bash
make edge-setup
make edge-usb
```

Open `http://<server-ip>:8001/` from any device on the same local network.
`/local-dashboard` and `/calibration` serve the same workspace. The default bind
address is `0.0.0.0`; permit TCP 8001 through the host firewall if needed.
All page scripts, styles, charts, and the printable board are served locally.
The service needs no internet or browser camera permission. The webcam plugs into
the server; a phone opening the page controls that server's camera.

Set overrides in `edge/.env` (see `.env.example`):

```dotenv
CAMERA_BACKEND=usb
USB_CAMERA_DEVICE=/dev/video0
USB_CAPTURE_WIDTH=1920
USB_CAPTURE_HEIGHT=1080
USB_WARMUP_FRAMES=3
CAMERA_TIMEOUT_S=10
CALIBRATION_DIR=data/calibration
```

Use `ls -l /dev/v4l/by-id/ /dev/video*` on the host to find devices. A stable
`/dev/v4l/by-id/usb-...-video-index0` path is preferable when several cameras are
connected. `/camera/info` lists Linux video nodes without opening them; a webcam
may expose more than one node, including a metadata node that cannot capture.
An integer camera index such as `0` also works. The service user must have access
to the device (typically membership in the `video` group); close other programs
using the same camera. The existing Pi systemd service can run this provider after
setting its environment and verifying those device permissions.

The current persistent-stream implementation is described in
[live streaming and automatic capture](20-live-stream-and-auto-capture.md).
The capture-per-request behavior and timing below describe the initial USB
acceptance run; it has since been replaced by the shared camera owner.

The requested resolution is a preference. Actual decoded dimensions are returned
in response headers and test reports; frames are never stretched or upscaled to
pretend a webcam provides 5MP. Captures support 640×480 through 4096×3072. USB preview
uses the same requested capture mode, then scales down to fit 640×480 while
preserving its aspect ratio and field of view. Each capture opens the camera,
discards the configured warmup frames, encodes a JPEG, and releases the handle.
A child process bounds driver open/read stalls with `CAMERA_TIMEOUT_S`. This costs
startup time; preview intentionally polls at a low rate, and physical latency
must be measured before claiming the one-second local grading target.

## Test focus, alignment, and lighting

1. Start preview and place a printed exam with ArUco IDs 0–3 under the camera.
2. Enter the measured camera-to-page distance in cm if collecting a focus curve.
3. Select **Capture & test quality**. Inspect the overlay, sharpness, page brightness,
   lighting variation, detected markers, and capture/test timings.
4. Adjust focus/distance or illumination, and repeat. The history plots measured
   sharpness versus distance for the current source and resolution; it does not
   combine different cameras or resolutions. Demo measurements are labeled.

Each test saves original JPEG bytes, an annotated marker image, and a JSON report
under `CALIBRATION_DIR/<record-id>/`. Rejected quality still retains evidence.
Tests do not create student records or graded submissions. The existing
`POST /grade` pipeline still handles durable grading. No database migration is
required; schema-v2 records and original reports/images remain untouched.

Analysis fits within 1296×972 without upscaling; metrics report the actual analysis
size. Sharpness thresholds depend on resolution, focus, and exposure and remain
provisional until measured on the physical rig. Paper lighting uses the existing
nine background patch estimates. The visible 3×3 heatmap uses whole-frame means,
including ink/background, and is separately labeled; it is not gray-card
normalization or a measure of AI accuracy.

## Calibrate the physical lens

1. Choose the checkerboard's inner-corner counts and square size. Defaults are
   9 columns × 6 rows of inner corners (10×7 squares), with 25 mm squares.
2. Open **Print checkerboard**. Print A4 landscape, actual size/100%, without
   headers/footers. Measure a printed square and mount the board flat.
3. Start a session. Collect 12–20 sharp views at varied tilts and positions, covering
   the image center and edges. At least 8 distinct views are required; the limit is
   24. Nearly repeated poses, missing boards, and resolution changes are rejected.
4. Solve the calibration. Inspect RMS reprojection error, individual view errors,
   and the original/corrected comparison. The exhibition target is <0.35 px;
   solutions above 1 px or with unstable focal lengths are rejected. Passing RMS
   is evidence of fit, not independent proof of optical accuracy.
5. Select **Use this calibration** to activate it for future grades. Intrinsics,
   images, corner measurements, board dimensions, and error results remain saved.
   The session can be resumed after restart by the same browser. Starting a new
   session preserves earlier evidence; intrinsics/evidence can be downloaded.

Changing the camera, resolution, focus, or lens requires recalibration. The active
profile is bound to its configured device path and native resolution. A different
device path or capture resolution causes grading to fail with guidance; swapping
two cameras under the same `/dev/video0` path cannot be detected automatically.
Use stable device paths and recalibrate after hardware changes. Profiles do not
alter preview/test pixels or earlier stored grades. Mock mode ignores dashboard
profiles and cannot create a lens calibration from demo exam pictures.

`LENS_CALIBRATION_PATH`, if set, remains an explicit override. Its JSON must use
the existing version-1 format with dimensions matching actual captures; unset it
and restart to activate a dashboard profile. For manual recovery from an obsolete
dashboard profile, stop the server and move `CALIBRATION_DIR/active.json` aside;
keep the session directories as evidence.

## API and verification

| Route | Purpose |
| --- | --- |
| `GET /camera/info` | Configured source, requested size, video nodes, active profile |
| `POST /camera/test` | Capture, measure, save evidence; optional `distance_cm` JSON |
| `GET /calibration/tests` | Newest 100 saved tests |
| `GET /calibration/board` | Printable checkerboard; columns/rows/square_mm query |
| `POST /calibration/sessions` | Create session using columns/rows/square_mm JSON |
| `GET /calibration/sessions/{id}` | Resume saved session |
| `POST /calibration/sessions/{id}/samples` | Collect physical checkerboard view |
| `POST /calibration/sessions/{id}/solve` | Solve and save intrinsics/comparison |
| `POST /calibration/sessions/{id}/activate` | Use solved profile for future grades |
| `GET /calibration/evidence/{id}/{name}` | Read original/annotated images and JSON |

All camera users share the existing capture lock, including grading, preview,
quality tests, and calibration. Busy requests return 503 with `Retry-After: 1`.
The browser waits for its own pending preview before performing an action. Storage
capacity is checked before evidence writes; nothing deletes earlier evidence.
Read-only camera information, history, and session requests stay available during
capture. A preview receiving the busy response retries on its next poll.

`make test` includes USB driver/worker failure tests, variable-resolution OMR,
real synthetic-checkerboard corner detection, numerical intrinsics recovery,
evidence persistence, busy recovery, activation guards, and existing student and
grading regression tests. These fixtures verify software behavior. Physical
unplug/reconnect behavior, rig calibration error, total memory including the camera
worker, and end-to-end grading latency still require hardware acceptance.

## Raspberry Pi USB acceptance — 2026-11-11

Deployed to `/home/admin/cap-ai-scanner` on the Raspberry Pi 3 Model B Rev 1.2
at `192.168.0.144`. This OS installation had no prior scanner deployment. Installed
user-local uv 0.13.7 and the locked edge dependencies using system Python 3.13.5.
`cap-edge.service` is active and enabled for boot, with the `video` supplementary
group. GPIO indicators and buzzer remain disabled in the deployed configuration.

| Check | Observed result |
| --- | --- |
| Camera | Jieli USB PHY 2.0, UVC/V4L2, MJPEG 1920×1080 at advertised 30 fps |
| Configured device | `/dev/v4l/by-id/usb-Jieli_Technology_USB_PHY_2.0-video-index0` |
| Pi environment, lint, formatting | `make check` passed; no heavy inference dependencies |
| Pi regression suite | All 119 tests passed in 71.664 s |
| Read-during-capture regression | All 7 calibration tests passed after adding nonblocking metadata/history reads |
| LAN dashboard, calibration page, assets, printable board | HTTP 200 from another LAN machine |
| Physical preview | Decoded 640×360 JPEG; measured request 1656.95 ms (first probe 1997.41 ms capture) |
| Physical full capture | Decoded 1920×1080 original and annotated JPEGs |
| Full capture/test timing | Capture 1592.16 ms; test total 1780.42 ms; LAN request 1800.58 ms |
| Busy handling | Simultaneous preview returned 503 and `Retry-After: 1`; active test completed |
| Service restart | Healthy USB mode recovered; saved report and original JPEG bytes unchanged |
| Schema | Version 2; camera tests created no student submissions |
| Service process memory after tests | RSS 89.62 MiB; high-water 101.20 MiB, excluding the camera worker |

The current camera scene was dark and contained no exam markers. Quality correctly
rejected it for missing markers and low sharpness. The operator deferred positioning
the printed sheet/checkerboard; no physical lens profile was fabricated or activated.
These results verify capture and deployment, not grading accuracy or a calibrated
optical rig. The one-second target remains unmet by the measured USB capture path.
Physical exam grading, lens calibration, and sustained timing remain pending.

Raw test evidence is retained in the Pi's `edge/data/calibration/` directory.
Acceptance JSON, environment/lint output, and regression logs are retained in
`edge/data/verification/usb-2026-11-11/`. A service restart was tested; a Pi reboot
was not performed during this acceptance run.
