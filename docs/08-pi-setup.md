# Raspberry Pi Setup and Verification

## Verified hardware baseline

Read-only checks on 2026-10-28 identified:

| Item | Observed value |
| --- | --- |
| Board | Raspberry Pi 3 Model B Rev 1.2 |
| OS | Raspberry Pi OS Lite, Debian 13 (trixie), 64-bit (`aarch64`) |
| Image reference | Raspberry Pi reference 2026-10-06, pi-gen stage2 |
| Python | System Python 3.13.5 |
| Memory | 905 MiB total; approximately 717 MiB available at initial inspection |
| Root storage | 29 GiB filesystem; approximately 25 GiB free |
| Camera | OV5647; full 2592 × 1944 sensor mode detected |
| Camera command | `/usr/bin/rpicam-still` |
| Existing utilities | SSH service, Git, curl, and Make available |

The camera was enumerated with `rpicam-still --list-cameras`. No image has been
captured or inspected as part of Phase 1. No model inference, network service,
systemd unit, or full OS upgrade is part of this phase.

## Install the Phase 1 environment

Connect using your existing SSH credentials; do not store passwords in commands,
Git, or `.env` files. On the Pi, install `uv` for the current user:

```bash
curl --proto '=https' --tlsv1.2 -LsSf https://astral.sh/uv/install.sh -o /tmp/cap-uv-install.sh
env UV_NO_MODIFY_PATH=1 sh /tmp/cap-uv-install.sh
export PATH="$HOME/.local/bin:$PATH"
uv --version
```

The installer does not change shell profiles. Add `~/.local/bin` to your PATH in
future sessions or run commands with `make UV="$HOME/.local/bin/uv" ...`.

Place the project in `~/cap-ai-scanner`, then:

```bash
cd ~/cap-ai-scanner
make edge-setup
make edge-check-pi
make check
```

For a runtime-only installation without Ruff, use
`cd edge && uv sync --locked --no-dev`; environment checks remain available, but
`make check` requires the development dependencies.

The camera utility remains OS-managed; it is not installed through `uv`.
The Python environment is isolated from system Python packages. No `sudo`,
reflash, OS upgrade, camera reconfiguration, or reboot is required for Phase 1.

## Configuration checks

Without a private `.env`, the checker reports real-camera mode, host `0.0.0.0`,
and port `8001`. Check the future mock-mode switch without accessing hardware:

```bash
MOCK_CAMERA=true make edge-check
```

The JSON output should report `mock_camera: true`. This verifies configuration
parsing only; mock image loading and HTTP endpoints are future work. An invalid
port such as `PORT=0 make edge-check` must exit unsuccessfully with a validation
error. Environment variables override optional values in `edge/.env`.

## Phase 1 acceptance record

Verified on 2026-10-28:

| Check | Laptop | Pi |
| --- | --- | --- |
| Locked dependency installation | Pass, Python 3.13.12 / x86_64 | Pass, system Python 3.13.5 / aarch64 |
| Required package imports and OpenCV/NumPy interface | Pass | Pass |
| `cv2.aruco.ArucoDetector` available | Pass | Pass |
| Forbidden inference packages installed | None | None |
| Ruff lint and format checks (`make check`) | Pass | Pass |
| `rpicam-still` on PATH (`make edge-check-pi`) | Not required | Pass |

Both machines installed the same runtime versions: FastAPI 0.162.0, Uvicorn
0.54.0, OpenCV headless 4.14.0.94, NumPy 2.5.4, Pydantic Settings 2.16.2, and
Loguru 0.7.3. Ruff is a development dependency. The Pi has user-local `uv` 0.13.6.
The source snapshot is deployed at `/home/admin/cap-ai-scanner`.

Additional laptop configuration checks passed: default settings, `MOCK_CAMERA`
override, loading a temporary dotenv file, process-environment precedence over
dotenv values, and invalid-port rejection. The Pi also passed the documented
`MOCK_CAMERA=true` and invalid-port command checks.

Reproduce the acceptance checks on the Pi:

```bash
cd ~/cap-ai-scanner
make UV="$HOME/.local/bin/uv" edge-setup
make UV="$HOME/.local/bin/uv" check
make UV="$HOME/.local/bin/uv" edge-check-pi
MOCK_CAMERA=true make UV="$HOME/.local/bin/uv" edge-check
```

The first dependency download required internet and was slow on this connection;
repeat locked sync uses the installed packages. Verification uses `--no-sync` and
does not require internet once installation is complete. At the end of Phase 1,
camera enumeration had passed, but capture, focus, illumination, HTTP access, and
inference remained unverified. Phase 2 capture results are tracked separately in
the [camera capture guide](09-pi-camera-capture.md).

Phase 1 was confirmed by the user on 2026-10-29. SSH key authentication now works;
password entry is unnecessary. Do not copy SSH private keys into the project.
