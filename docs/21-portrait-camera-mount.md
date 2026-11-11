# Portrait camera mounting

Physically turn the USB camera a quarter turn so the sensor's long edge follows
the A4 sheet's long edge. This lets the paper occupy more of the native frame.
The local camera workspace provides a saved **Preview orientation** selector;
the browser rotates the view while capture and calibration keep native sensor
coordinates.

## Set up the rig

1. Mount the camera parallel to the paper and turn the camera body 90°.
2. Open the Pi dashboard at `http://<pi-ip>:8001/` and start the preview.
3. Choose **Portrait · 90° clockwise** or **Portrait · 90° counterclockwise**
   to make the text upright. The viewer changes shape without restarting the
   camera or reconnecting the preview stream.
4. Adjust stand height and page position so the entire sheet and all four printed
   ArUco markers fit, leaving a small safety border. The dashed A4 guide is an
   alignment aid, not a crop boundary or proof that markers were detected.
5. Run **Capture & test quality** to check sharpness, lighting and marker IDs 0–3.
   Use the existing checkerboard page for lens calibration when needed.
6. Choose a saved exam and start automatic capture. A stationary paper still
   requires all four markers before its native JPEG enters the background queue.

A4 and a 16:9 sensor have different proportions, so fitting the complete paper
leaves some margin. Filling both sensor dimensions would cut off part of the
sheet. With ideal framing on a 1920×1080 sensor, an upright page in a landscape
view occupies about 764×1080 pixels; turning the camera allows about 1080×1527
pixels on the paper. That is approximately twice the pixel area, or 41% more
pixels along each page dimension. Actual gains depend on stand distance, lens,
focus and the safety border. The sensor remains 1920×1080; rotating only the
browser view does not add captured detail.

## Native frames and calibration

Display rotation runs in browser CSS. It adds no Pi image rotation or JPEG
encoding step, and does not change the shared stream, motion detector, quality
checks, original JPEG bytes or native image dimensions. Marker IDs already
define the page's orientation for homography; grading produces the same upright
1654×2339 A4 output from either quarter-turn mounting direction.

Lens intrinsics remain in native sensor coordinates. Rolling the whole camera
around its optical axis does not by itself require changing them. Recheck focus
and illumination after moving the rig, and recalibrate when changing the lens,
focus or capture mode. Do not rotate the calibration matrix to match the browser.

New camera-test reports, calibration views and queued captures retain their capture-time viewing
rotation. Opening those saved raw images in the workspace uses that rotation,
even after the live setting changes. Rectified grading overlays stay upright.
Downloaded original JPEGs remain in native orientation; older reports without
orientation metadata use 0°.

## Settings and API

`USB_PREVIEW_ROTATION=90` sets the portrait default (allowed values: 0, 90, 180,
270). The dashboard saves the selected angle atomically in `camera_preview.json`
beside `LOCAL_DB_PATH`, keyed to `USB_CAMERA_DEVICE`, and restores it on restart.
The saved selection takes precedence over the environment default for that
device. An unreadable saved record is retained and reported while the configured
default is used. The control is available only for a physical USB camera.

`POST /camera/orientation` accepts `{"rotation":90}` and returns the saved
`preview_rotation` and `rotation_scope: "display_only"`. `GET /camera/info` and
`GET /scanner/status` expose the current angle. Other open viewers receive it
through the existing scanner status events. No student database migration or
rewriting of historical images is required.

## Verification and deployment status

All 139 local Python regression tests and two browser-geometry tests pass. Coverage includes per-device persistence,
invalid inputs, preserved corrupt records, API restart behavior without opening
the camera, unchanged raw JPEG bytes and native dimensions, and successful
synthetic 10/10 grading in both quarter-turn directions using the same native
lens intrinsics. Synthetic sheets do not establish physical grading accuracy.

The shared browser geometry fits the complete rotated frame and computes a
centered A4 guide within it, with a 6% safety margin on the limiting dimension.
The guide is kept at the real A4 aspect ratio at every rotation and viewport
size. Calibration thumbnails and original/corrected comparisons use each saved
view's angle. The 3×3 lighting grid is reordered to match the saved frame's
viewing direction; stored sensor values remain unchanged.

New `/capture`, `/quality` and `/grade` reports include `preview_rotation`.
Grading reports additionally include `image_rotations`: native `raw` uses its
capture-time angle, while rectified page images and crops use 0°. Queued analysis
uses the angle saved with the capture, even if the live setting changes before
processing. JPEG capture and grading-image responses expose the correction in
`X-Preview-Rotation`. Mock and CSI modes retain 0° by default. Run
`make test-camera-ui` on the development machine to check guide geometry and
lighting-cell rotation without adding Node.js to the Pi's runtime dependencies.

Real-browser checks with a simulated 1920×1080 USB source verified all four
display angles using one camera worker and the same MJPEG connection. Desktop
and 390 px mobile layouts fit without cropping or horizontal overflow. Reload
restored the saved selection; a retained test kept its original viewing angle
after changing the live setting. The captured original matched the source JPEG
byte for byte. Screenshots are retained locally under `edge/data/playwright/`.

### Pi deployment — 2026-11-11

Deployed to the reconnected Pi at `192.168.0.144` after all 138 staged regression
tests passed on the Pi in 87.150 s. The systemd service is active and enabled at
boot. Source and SQLite backups are retained on the Pi under
`edge/data/deployment/portrait-backup-20261111T180611Z/`.

The real USB preview delivered 51 complete JPEGs in a short 5.041 s sample,
approximately 10 FPS, with a median frame gap of 103.22 ms and a maximum observed
gap of 110.55 ms. This is a short LAN measurement, not a sustained-load guarantee.
Browser tests on the deployed dashboard verified all four display angles with
the same camera worker and MJPEG connection, and checked desktop and 390 px mobile
layouts without cropping or horizontal overflow. The prior 0° selection was
restored after testing; choose the matching portrait angle after mounting.

All 16 retained image/calibration evidence files matched their pre-deployment
checksums, and the student database's logical contents matched its backup.
Automatic capture remains enabled and waits for paper; the empty scene triggers
no marker checks. No printed exam was visible during verification. Physical
acceptance with the rotated camera, printed exam and checkerboard remains pending.
Local records are under `edge/data/verification/portrait-mount-2026-11-11/`;
earlier streaming measurements remain in
[the streaming report](20-live-stream-and-auto-capture.md).
