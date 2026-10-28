# Raspberry Pi Camera Capture — Phase 2

## Behavior

The edge node now wraps the OS-managed `rpicam-still` command. Each call opens the
camera, waits for automatic exposure/white-balance settling, and returns a JPEG.
No display, backend, model, or internet connection is needed.

| Operation | JPEG dimensions | OV5647 sensor mode |
| --- | --- | --- |
| Exam capture | 2592 × 1944 | Full-resolution 2592 × 1944, 10-bit packed |
| Preview image | 640 × 480 | Full-field binned 1296 × 972, 10-bit packed |

Preview is a single JPEG, not a continuous stream. Full scans never use a 1080p
video crop. Sensor-mode selection is explicit; output dimensions are checked.

`RpicamCamera.capture(preview=False)` returns an immutable `CapturedImage` with
JPEG bytes, width, height, `capture_ms`, and the preview flag. It does not save
files. The command-line entry point saves images and prints one JSON record per
successful capture. Logs go to stderr. Filenames are unique, and existing files
are never overwritten. A batch stops with a nonzero exit status on its first error;
earlier successful captures remain available.

`capture_ms` measures the camera subprocess and JPEG header validation, including
startup, settling, and encoding. It excludes Python startup, disk saving, SSH,
network transfer, UI rendering, and grading. It is not end-to-end scan latency.

## Commands

On the Pi, from `~/cap-ai-scanner`:

```bash
make UV="$HOME/.local/bin/uv" edge-capture
make UV="$HOME/.local/bin/uv" edge-preview
make UV="$HOME/.local/bin/uv" edge-capture-test
```

Captures default to `edge/data/captures/`, which is ignored by Git. For a specific
new output path or a separate capture batch:

```bash
cd edge
~/.local/bin/uv run --locked --no-sync python -m edge_node.camera --output /tmp/new-exam.jpg
CAPTURE_DIR=data/phase2 ~/.local/bin/uv run --locked --no-sync python -m edge_node.camera --count 10
```

`--count` accepts 1–100 images. `--output` accepts one image only; use `CAPTURE_DIR`
for a batch. Relative `CAPTURE_DIR` values resolve from `edge/`, while a relative
`--output` path resolves from the caller's working directory.

## Settings and failure handling

| Environment variable | Default | Meaning |
| --- | --- | --- |
| `CAMERA_COMMAND` | `rpicam-still` | Executable name or path; no shell expansion |
| `CAMERA_WARMUP_MS` | `500` | Settling period, configurable from 100–5000 ms |
| `CAMERA_TIMEOUT_S` | `10` | Whole subprocess deadline, greater than zero and at most 60 seconds |
| `JPEG_QUALITY` | `95` | JPEG encoder quality, 1–100 |
| `CAPTURE_DIR` | `edge/data/captures/` | Default output directory |

Set the subprocess deadline long enough to include settling, startup, and encoding.
Missing camera tools, camera process errors, timeouts, malformed JPEG envelopes,
and wrong dimensions produce clear failures. The edge checks JPEG headers without
allocating a full decoded 5MP frame; it does not validate every compressed pixel.
Hardware acceptance therefore also decodes downloaded samples on the laptop.

`MOCK_CAMERA=true` refuses physical capture. Disk sample loading arrives in Phase 3;
the flag never silently falls back to a real camera.

## Verification record — 2026-10-29

Lint/format checks and all ten subprocess/filesystem tests passed on both the
laptop and Pi. Deployed source checksums match the laptop copy. Tests cover full
sensor mode, preview mode, timing output,
wrong dimensions, corrupt/truncated JPEGs, missing executables, timeouts, camera
errors, mock-mode isolation, unique batch files, and refusal to overwrite files.
Synthetic test JPEGs are generated in memory and do not establish hardware accuracy.

The first real preview attempt hit the ten-second subprocess deadline. A direct
`rpicam-still` capture outside the wrapper also failed to receive frames and was
stopped after twenty seconds (exit 124). Libcamera repeatedly reported:

```text
Camera frontend has timed out!
Please check that your camera sensor connector is attached securely.
Alternatively, try another cable and/or sensor.
```

The sensor is detected, but detection does not establish that image frames can be
received. At diagnosis the Pi reported `throttled=0x0`, about 743 MiB available
memory, and no swap use. No JPEG was produced. Timeout errors now preserve the
camera diagnostic text so this failure is visible to callers.

**Phase 2 hardware acceptance has not passed.** The ten consecutive full-resolution
captures, successful real preview, downloaded-image decoding, and latency statistics
remain pending. Do not use mocked test timings as real capture benchmarks.

Before retesting, shut down the Pi and disconnect power, then reseat the ribbon
cable straight and fully in the CSI connector and at the camera end, with both
latches secured. Reconnect power and rerun `make edge-preview`; if frames still do
not arrive, check with a known-good cable/camera before changing system software.
This follows the [official camera connection instructions](https://www.raspberrypi.com/documentation/accessories/camera-software.html#install-a-raspberry-pi-camera).

The user reports that the camera/stand is not positioned yet. A4 framing, printed
text readability, focus at working distance, illumination, and ArUco visibility
remain pending physical setup. HTTP endpoints and systemd startup are later phases.

## Reference

[Raspberry Pi camera software documentation](https://www.raspberrypi.com/documentation/accessories/camera-software.html)
describes the `rpicam-still` output, dimensions, mode, timeout, and quality options.
The implementation also checks options against the installed Pi command's help.
