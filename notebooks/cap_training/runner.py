"""Stream subprocess output into notebooks and retain the actual failure trace."""

from pathlib import Path


def run_logged(command: list[str], cwd: Path, log_dir: Path):
    # Keep imports inside the function so notebook generation can embed it and
    # users can paste the helper into an already uploaded Colab session.
    import os
    import subprocess
    from collections import deque
    from datetime import UTC, datetime

    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
    log_path = log_dir / f"command-{stamp}.log"
    tail = deque(maxlen=40)
    print(f"Command log: {log_path}", flush=True)
    with (
        log_path.open("w", encoding="utf-8") as log,
        subprocess.Popen(
            command,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            bufsize=1,
            env={**os.environ, "PYTHONUNBUFFERED": "1", "MPLBACKEND": "Agg"},
        ) as process,
    ):
        try:
            assert process.stdout is not None
            for line in process.stdout:
                print(line, end="", flush=True)
                log.write(line)
                log.flush()
                tail.append(line)
            returncode = process.wait()
        except BaseException:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            raise
    if returncode:
        raise RuntimeError(
            f"Command failed with exit code {returncode}. Full log: {log_path}\n"
            f"Last output:\n{''.join(tail)[-16000:]}"
        )
    return subprocess.CompletedProcess(command, returncode)
