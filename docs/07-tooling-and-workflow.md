# Tooling and Workflow

## Implemented now

Python dependencies are managed with `uv`, never raw `pip`, Poetry, or manually
created virtual environments. The edge environment and lockfile live in `edge/`;
future laptop inference dependencies belong in a separate `backend/` project.

From the repository root:

```bash
make help
make edge-setup
make edge-check
make edge-capture       # On the Pi: one full-resolution JPEG
make edge-preview       # On the Pi: one 640x480 preview JPEG
make edge-capture-test  # On the Pi: ten consecutive full-resolution captures
make check
make test
```

`make edge-setup` uses `uv sync --locked`. `make check` runs Ruff linting, a
non-mutating format check, and the environment smoke check. `make test` runs the
environment check and camera subprocess/filesystem tests using standard-library
`unittest`. It does not access camera hardware. API tests arrive in Phase 3.
Run setup first because verification uses `--no-sync` to avoid hidden installations.

On the Pi, use `make edge-check-pi` to additionally require `rpicam-still` on PATH.
The checker does not open the camera, create captures, or start an HTTP service.
It prints package versions and fails on missing ArUco support or installed heavy
inference packages. It also exercises the compiled OpenCV/NumPy interface.

Python 3.13 is selected by `edge/.python-version`, matching the installed Pi
interpreter. The code targets Python 3.11+; other interpreter versions have not yet
been hardware-tested. The committed lockfile controls dependency versions across
ARM64 and the development laptop.

## Configuration and dependency updates

`edge/.env.example` documents the current defaults. An optional `edge/.env` is read
regardless of the working directory; process environment variables take precedence.
Real camera mode is the default. `MOCK_CAMERA` is parsed now; sample loading will be
implemented in Phase 3. Host and port settings reserve the future HTTP service's
binding configuration and do not start a listener in Phase 2. See the
[capture guide](09-pi-camera-capture.md) for camera settings and real hardware tests.

For an intentional dependency change:

```bash
cd edge
uv add <package-name>
uv sync --locked
uv run --locked --no-sync ruff check .
uv run --locked --no-sync ruff format --check .
uv run --locked --no-sync python -m edge_node.check
```

Keep heavy AI libraries out of the edge environment, including PyTorch,
Transformers, Ultralytics, ONNX Runtime, and Optimum. Use the laptop for inference.
Do not install `uvicorn[standard]` or GUI OpenCV extras without a demonstrated need.

## Planned tooling

Backend, frontend, training notebooks, template generation, and full-stack task
commands are not implemented yet. The architecture documents describe their target
design, including React/TypeScript/Vite, Tailwind and shadcn/ui, TanStack Query,
SQLite/SQLModel, and laptop-only ML acceleration.

Add task commands as their services become runnable. Use Ruff for Python linting
and formatting, and keep camera and API tests independent of physical hardware.
Commit each verified phase with its updated documentation and wait for user
confirmation before proceeding.

## References

- [uv installation](https://docs.astral.sh/uv/getting-started/installation/)
- [uv project environment management](https://docs.astral.sh/uv/concepts/projects/sync/)
- [Pydantic Settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)
- [Pi setup and verification](08-pi-setup.md)
