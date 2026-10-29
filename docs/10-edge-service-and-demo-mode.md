# Edge HTTP Service and Demo Mode — Phase 3

## Current scope

The user authorized continuing with demo images after the physical OV5647 camera
could not deliver frames and the Pi was reformatted. The fresh Pi has SSH key
access, Raspberry Pi OS Lite (Debian 13 / aarch64), system Python 3.13.5, and the
OS-managed camera utility. The project and user-local `uv` are restored separately.
Earlier camera firmware/configuration trials are historical; their changes are
not reapplied to the fresh image.

The edge HTTP service can use either the physical `rpicam-still` provider or an
explicit disk-backed mock provider. The Pi is configured with `MOCK_CAMERA=true`.
Seven synthetic sheets are now bundled (three base sheets plus four Phase 4 quality
cases); each has a 2592 × 1944 capture and a precomputed 640 × 480 preview. Real mode
never silently falls back to demo images. Phase 4's checks, provisional thresholds,
and measurements are documented in the [quality guide](11-edge-image-quality.md).

## Run locally

```bash
make edge-setup
make edge-mock
```

The default address is `http://localhost:8001`. Run `make edge` to respect the
private `edge/.env` instead. CLI capture also uses the configured provider:

```bash
MOCK_CAMERA=true make edge-capture
cd edge
MOCK_CAMERA=true uv run --locked --no-sync python -m edge_node.camera --sample demo-partial
```

`MOCK_IMAGE_DIR` defaults to `edge/demo_images`; relative paths resolve from `edge/`.
`MOCK_SAMPLE` defaults to `demo-perfect`. `HOST` and `PORT` default to `0.0.0.0` and
`8001`. Catalog and fixture-generation details are in `edge/demo_images/README.md`.
Generate assets on the laptop with `make demo-images`; no image generation or
resizing is needed on the Pi.

## HTTP contract

| Method | Endpoint | Response |
| --- | --- | --- |
| GET | `/health` | JSON with service status, camera mode/availability, samples, device telemetry, and latest completed quality report |
| GET | `/preview?sample=demo-perfect` | 640 × 480 JPEG |
| POST | `/capture?sample=demo-perfect` | Original 2592 × 1944 JPEG when quality passes; 422 JSON with report and guidance when rejected |
| POST | `/quality?sample=demo-perfect` | Fresh full capture and measured quality report as JSON; 200 even for rejected image quality |

Health and full-image reports also expose acceptance-indicator state. LED and
buzzer feedback has its own `INDICATOR_MODE`, independent of camera mode;
the Pi currently drives real LEDs with the buzzer explicitly disabled. See the
[wiring and feedback guide](12-capture-indicators.md). GPIO driver failure degrades
health separately from camera availability.
Feedback is brief and returns to all-off. The latest result `state` remains in
telemetry; use `feedback_active` and output flags to read the current physical commands.
Phase 5 adds `runtime` health telemetry (instance/PID, uptime, in-flight operation,
counters, historical last error, process RSS) and recovery after restoring missing
startup catalog/files. See [the reliability contract and results](13-edge-reliability.md).

The `sample` query is optional; omitted values use `MOCK_SAMPLE`. Available IDs are
listed in `/health` (including `demo-blurry`, `demo-missing-marker`, `demo-dark`,
and `demo-uneven-light`). It selects only catalog entries,
not arbitrary file paths. Selecting a sample does not change the global default.
Use the same ID for preview and capture when comparing a sheet.

Successful image responses include:

- `X-Camera-Mode: mock` or `rpicam`
- `X-Demo-Sample` in mock mode
- `X-Edge-Capture-Ms`, `X-Image-Width`, and `X-Image-Height`
- `Content-Type: image/jpeg` and `Cache-Control: no-store`
- `X-Capture-Id` for correlating measurements

Full captures also include `X-Edge-Quality-Ms`, `X-Edge-Total-Ms`,
`X-Quality-Accepted`, `X-Sharpness`, and `X-Marker-Ids`; lighting headers are present
when a valid page is found. Preview is an unchecked JPEG and leaves the latest
quality report unchanged. The CLI remains a raw acquisition tool without gating.

Unknown samples return 404. Demo selection in physical mode returns 400. Missing
or corrupt assets, camera failures, or a busy camera return 503; busy responses
include `Retry-After: 1`. One image/quality request runs at a time per service process,
including quality processing. Quality rejection does not degrade service health.
The service returns JPEGs without accumulating scan files on the Pi; the CLI saves
files only when invoked separately.

`/health` returns 503 when the selected provider is unavailable. In physical mode,
health checks only command availability and reports `camera_status: not_probed`
with `camera_available: null`; hardware capture is not claimed to work. Mock mode
validates the default capture/preview pair and reports its availability.
`ram_used_mb` measures total host memory in use, not the edge process alone.

Mock timing measures file reading and JPEG header validation. It is not physical
capture latency, scan-to-grade latency, or evidence for model accuracy. There is
no grading or inference in this phase. Runtime endpoints need no internet after
installation. FastAPI's optional `/docs` UI may request browser assets from a CDN.

## Fresh Pi configuration and boot startup

Deploy the edge source, lockfile, demo images, root Makefile, and template generator
under `/home/admin/cap-ai-scanner`. Install `uv` using the setup guide and run
`make edge-setup`. The private `edge/.env` used for this deployment contains:

```dotenv
MOCK_CAMERA=true
HOST=0.0.0.0
PORT=8001
MOCK_SAMPLE=demo-perfect
```

The unit in `edge/systemd/cap-edge.service` runs as `admin`, reads that required
environment file, and starts one Uvicorn process after network startup. Its `uv`
invocation is offline with Python downloads disabled. It restarts on failure.
The supplied paths are for this Pi user; adjust them if deploying elsewhere.

```bash
cd ~/cap-ai-scanner
sudo install -m 644 edge/systemd/cap-edge.service /etc/systemd/system/cap-edge.service
sudo systemctl daemon-reload
sudo systemctl enable --now cap-edge.service
systemctl status cap-edge.service --no-pager
journalctl -u cap-edge.service -n 30 --no-pager
```

The Pi's current LAN address is `http://192.168.0.144:8001`. Inspect `/health` and
open `/preview` in a browser. From a laptop terminal:

```bash
curl -fsS http://192.168.0.144:8001/health
curl -fsS -X POST 'http://192.168.0.144:8001/capture?sample=demo-partial' -o /tmp/demo-partial.jpg
```

After the camera is repaired, set `MOCK_CAMERA=false` and restart the service.
Verify physical capture separately before claiming camera availability or accepting
the postponed hardware/calibration requirements. To remove boot startup, run
`sudo systemctl disable --now cap-edge.service`.

## Phase 3 verification record (historical)

The following records the original three-sample deployment. Current Phase 4
verification is recorded in [the image quality guide](11-edge-image-quality.md).

Local and Pi lint/format checks and all 20 camera-boundary/HTTP integration tests
pass. The fresh Pi installed the locked environment with no heavy inference packages.
Tests cover JPEG decoding/dimensions, changing sample bytes, explicit mock headers,
hardware isolation, degraded health, corrupt/missing files, path-like selection,
busy-camera responses, and preserving physical-camera failures without fallback.

Measured on 2026-10-29 over the local Wi-Fi connection:

| Check | Result |
| --- | --- |
| Pi CLI capture and preview in mock mode | Pass; outputs explicitly report `camera_mode: mock` |
| `/health` reached from laptop | Pass; online, mock, camera available, three samples listed |
| Ten consecutive HTTP captures cycling through all three samples | 10/10 pass, each 2592 × 1944 |
| All three HTTP previews | 3/3 pass, each 640 × 480 |
| Laptop JPEG decoding and comparison with bundled samples | All image checksums match |
| Full-image request round-trip time, including transfer | Mean 98.36 ms; maximum 107.04 ms across ten requests |
| Mock file-load time reported by Pi | Mean 0.92 ms; not physical capture time |
| Deployed API, lockfile, and six image checksums | Match the laptop source |
| systemd unit verification and initial startup | Pass; enabled and active as user `admin` |
| Reboot and automatic startup | Pass; changed boot ID, SSH key access restored, unit enabled/active, zero restarts |
| LAN access after reboot | `/health` online in mock mode; capture and preview still return the selected JPEGs |

The detailed transfer report and downloaded samples are in the ignored local
`edge/data/phase3-verification/` directory. The generated source assets are
intentionally versioned in `edge/demo_images/`. The service started after reboot
without a manual SSH launch.
No physical camera accuracy, calibration, or end-to-end grading result is claimed.

## References

- [FastAPI custom responses](https://fastapi.tiangolo.com/advanced/custom-response/)
- [Pydantic Settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)
