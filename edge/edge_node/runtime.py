"""Small, thread-safe operation telemetry; no image history or unbounded queues."""

import os
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Literal
from uuid import uuid4

Outcome = Literal[
    "accepted",
    "rejected",
    "preview",
    "capture_error",
    "client_error",
    "internal_error",
    "storage_error",
]


def process_memory() -> dict[str, float | int | None]:
    """Linux process RSS/high-water measurements; null elsewhere."""
    result: dict[str, float | int | None] = {
        "rss_mb": None,
        "peak_rss_mb": None,
        "threads": None,
    }
    try:
        status = dict(
            line.split(":", 1)
            for line in Path("/proc/self/status").read_text().splitlines()
        )
        result["rss_mb"] = round(int(status["VmRSS"].split()[0]) / 1024, 2)
        result["peak_rss_mb"] = round(int(status["VmHWM"].split()[0]) / 1024, 2)
        result["threads"] = int(status["Threads"].strip())
    except (OSError, KeyError, ValueError):
        pass
    return result


class RuntimeStats:
    def __init__(self) -> None:
        self.instance_id = uuid4().hex
        self._started = monotonic()
        self._lock = Lock()
        self._in_flight: dict[str, object] | None = None
        self._operation_started = 0.0
        self._last_error: dict[str, object] | None = None
        self._counts = dict.fromkeys(
            (
                "accepted",
                "rejected",
                "preview",
                "capture_error",
                "client_error",
                "internal_error",
                "storage_error",
                "busy",
            ),
            0,
        )

    def begin(self, capture_id: str, operation: str) -> None:
        with self._lock:
            self._in_flight = {"capture_id": capture_id, "operation": operation}
            self._operation_started = monotonic()

    def busy(self) -> None:
        with self._lock:
            self._counts["busy"] += 1

    def finish(self, outcome: Outcome, detail: str | None = None) -> None:
        with self._lock:
            self._counts[outcome] += 1
            if detail is not None:
                self._last_error = {
                    **(self._in_flight or {}),
                    "kind": outcome,
                    "at": datetime.now(UTC).isoformat(),
                    "detail": detail[:1500],
                }
            self._in_flight = None

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            active = (
                None
                if self._in_flight is None
                else {
                    **self._in_flight,
                    "elapsed_ms": round(
                        (monotonic() - self._operation_started) * 1000, 2
                    ),
                }
            )
            return {
                "instance_id": self.instance_id,
                "process_id": os.getpid(),
                "uptime_s": round(monotonic() - self._started, 2),
                "in_flight": active,
                "completed": sum(
                    value for key, value in self._counts.items() if key != "busy"
                ),
                "counts": self._counts.copy(),
                "last_error": None
                if self._last_error is None
                else self._last_error.copy(),
                "process": process_memory(),
            }
