# Edge Image Quality — Phase 4

Phase 4 is implemented and verified in explicit mock mode on the laptop and
Raspberry Pi 3B. Quality checks use the same path for both camera providers; the
physical OV5647 still needs repair and separate acceptance. No AI scoring or
physical calibration is claimed.

## Measurements and provisional acceptance

The source capture remains 2592 × 1944. OpenCV decodes only a half-size grayscale
image (1296 × 972, about 1.2 MiB for the pixel array). No full-color frame, page
warp, or inference framework is needed by the runtime checks. No new dependencies
were added.

| Check | Method | Provisional acceptance |
| --- | --- | --- |
| Corner markers | `DICT_4X4_50`, IDs 0–3 clockwise from template upper left | One of each ID, convex ordered quadrilateral covering at least 10% of the frame; duplicate detected IDs reject |
| Sharpness | Variance of `cv2.Laplacian(gray, CV_32F)` with default aperture (`ksize=1`) | At least 120 |
| Brightness | Mean of nine patch brightness estimates, each the 90th percentile of grayscale values | At least 100 on the 0–255 scale |
| Illumination variation | Standard deviation / mean of the nine brightness estimates | Below 0.10 (10%) |

Sharpness is measured within the marker-center polygon inset by 10% to avoid the
tabletop, page boundary, and marker borders. Lighting patches form a 3 × 3 grid
inside that polygon; their upper-percentile estimates reduce sensitivity to ink.
This is a paper-background lighting proxy. It does not measure lux, camera exposure
accuracy, clipped highlights, or calibrated gray-card reflectance.

If the page cannot be located, sharpness uses the central 80% of the frame and
`metric_region` is `frame_fallback`. Brightness and illumination variation are
null rather than misleading measurements of the tabletop. Missing, duplicate, or
invalid-layout markers still prevent acceptance.

Set these in private `edge/.env` and restart the service to change thresholds:

```dotenv
QUALITY_MIN_SHARPNESS=120
QUALITY_MIN_BRIGHTNESS=100
QUALITY_MAX_ILLUMINATION_CV=0.10
```

Thresholds apply to unrounded measurements and are included in each report. They
are provisional software defaults, not the calibrated focus score in the physical
design requirement. Laplacian values depend on image scale, text, lighting, and
JPEG encoding; do not compare page and fallback regions as equivalent. After the
camera works, collect sharpness versus distance/focus and gray-card data on the
assembled rig before setting final thresholds. Synthetic acceptance does not
establish effective DPI, optical accuracy, or the five-second scan-to-grade target.

## HTTP behavior and telemetry

- `POST /capture`: capture, inspect, and return the original JPEG if accepted.
  Rejection returns **422 JSON**, with `detail`, `quality.reasons`, measurements,
  and corresponding `quality.guidance`; no rejected JPEG is sent as a valid scan.
- `POST /quality`: acquire a fresh full capture through the same path and return
  the JSON report without the JPEG. **200 means inspection succeeded**, even when
  `quality.accepted` is false. Camera/decode failures and busy status return 503.
- `GET /preview`: always serves the selected 640 × 480 JPEG if available, including
  poor-quality samples. It performs no quality check.
- `GET /health`: includes `last_capture`, the latest completed full-image report,
  initially null. A poor page does not make an available service unhealthy.

Reports include `capture_id`, UTC `captured_at`, `camera_mode`, `demo_sample`,
source dimensions, `capture_ms`, `quality_ms`, `total_ms`, and the quality object.
The quality object includes acceptance, machine-readable reasons, guidance,
marker IDs/missing/duplicates/geometry, metric region, analysis dimensions,
sharpness, brightness, illumination CV, and thresholds.
Full-image reports now also include an `indicators` snapshot; the root
`/health.indicators` gives current LED/buzzer state. See the
[acceptance feedback guide](12-capture-indicators.md) for wiring, modes, and tests.

Full-image responses and `/quality` include `X-Capture-Id`, `X-Camera-Mode`,
`X-Demo-Sample` (mock only), `X-Image-Width`, `X-Image-Height`, `X-Edge-Capture-Ms`,
`X-Edge-Quality-Ms`, `X-Edge-Total-Ms`, `X-Quality-Accepted`, `X-Sharpness`, and
`X-Marker-Ids`. `X-Brightness` and `X-Illumination-Cv` are present when lighting is
available. Image/report responses disable caching. Headers accompany the same
capture as the image; do not assume a later health poll still describes it.

The lock covers acquisition and inspection to bound concurrent memory use.
Concurrent image/quality requests receive 503 with `Retry-After: 1`; health remains
available. A capture/decode error leaves the previous completed report intact;
use its ID and timestamp to recognize it. Previews do not replace that report.
It is held only in memory and clears on restart.

`capture_ms` measures provider acquisition (disk loading in mock mode).
`quality_ms` includes decode and checks. `total_ms` measures acquisition and
inspection through report creation, excluding later logging, serialization,
network transfer, and any future host grading. Structured logs contain the report.
The camera CLI intentionally saves raw captures without quality gating, so it can
still collect rejected images for calibration and troubleshooting.

## Reproduce the demo checks

The Pi runs the boot service on `http://192.168.0.144:8001` in mock mode. To run
locally instead, start `make edge-mock` in another terminal and use localhost.

```bash
curl -sS -X POST 'http://192.168.0.144:8001/quality?sample=demo-blurry'
curl -sS -X POST 'http://192.168.0.144:8001/capture?sample=demo-missing-marker'
curl -fsS 'http://192.168.0.144:8001/preview?sample=demo-dark' -o /tmp/demo-dark.jpg
make check
make test
make edge-verify-quality EDGE_URL=http://192.168.0.144:8001
```

The last command refuses physical mode, checks all seven samples against default
thresholds, verifies accepted JPEG and preview bytes/dimensions, and confirms the
health report changes with the selected input. Run with no other capture client
active because it checks the latest capture ID. It saves a detailed report under
ignored `edge/data/phase4-verification/report.json`. Regenerate synthetic fixtures
only on the laptop with `make demo-images`.

### Select the input sample and keep downloads outside the fixture directory

`sample=demo-perfect` selects the perfect image. Curl's `-o` only chooses where
the response is saved on the client; it does not change the image being checked.
Saving that response as `edge/demo_images/demo-blurry.jpg` overwrites the blurry
fixture with sharp pixels. A subsequent check of that file should then pass:
quality decisions are measured from pixels, not inferred from the sample name.

Use these commands on the Pi to test both decisions without modifying fixtures:

```bash
# Accepted JPEG: HTTP 200, green LED for 250 ms.
curl -fsS -X POST 'http://localhost:8001/capture?sample=demo-perfect' \
  -o /tmp/scanner-perfect.jpg
# Rejection JSON: HTTP 422, red LED for the same 250 ms.
# Omit -f here so curl prints the expected rejection body.
curl -sS -w '\nHTTP %{http_code}\n' -X POST \
  'http://localhost:8001/capture?sample=demo-blurry'
```

`POST /quality?sample=demo-blurry` is another way to inspect measurements without
downloading a JPEG; its HTTP status is 200 with `quality.accepted=false`.
Both red and green now use a single **250 ms** pulse, then switch off. A regression
test overwrites and restores a fixture in a temporary directory to confirm that
sharp/blurry decisions follow its actual pixels even when its filename is misleading.

## Verification record — 2026-10-29

Ruff lint/format and all **35 tests passed on both laptop and Pi**, including real
JPEG analysis, marker identity/order/duplication, threshold configuration, invalid
pixel data, unchanged source bytes, rejection/recovery, and lock coverage during
processing. Tests never access camera hardware. Final Pi test runtime was 8.555 seconds.

All seven deployed quality reports, seven captures, and seven previews passed the
LAN verifier. The three clear sheets returned JPEGs; all four poor-quality sheets
returned the expected 422 JSON. Health reports followed each capture and remained
online. All 38 deployed source, asset, documentation, and lockfile checksums matched.
The enabled systemd service was active with zero restarts after deployment.

| Synthetic sample | Sharpness | Brightness | Illumination CV | Result |
| --- | ---: | ---: | ---: | --- |
| `demo-perfect` | 3719.24 | 255 | 0 | Accept |
| `demo-partial` | 3628.12 | 255 | 0 | Accept; quality does not assess answer correctness |
| `demo-skewed` | 2596.03 | 209 | 0 | Accept; rotation with visible markers is allowed |
| `demo-blurry` | 0.93* | — | — | Reject: `missing_markers`, `blurry` |
| `demo-missing-marker` | 2114.70* | — | — | Reject: `missing_markers` (ID 1) |
| `demo-dark` | 229.42 | 64 | 0 | Reject: `too_dark` |
| `demo-uneven-light` | 1163.50 | 155.56 | 0.1549 | Reject: `uneven_lighting` |

\* Central-frame fallback region; not directly comparable to the page scores.

In the final LAN run, Pi inspection time across seven `/quality` requests averaged
**176.77 ms**, with a **283.21 ms** maximum. These are demo decode/check timings,
not sensor latency or end-to-end grading. Detailed IDs, timings, and measurements
are in the ignored report. Phase 5 recovery/load hardening remains pending.

## Primary references

- [OpenCV ArUco detection](https://docs.opencv.org/4.x/d5/dae/tutorial_aruco_detection.html)
- [OpenCV Laplacian operator](https://docs.opencv.org/4.x/d5/db5/tutorial_laplace_operator.html)
