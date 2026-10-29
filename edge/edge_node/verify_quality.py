"""Verify deployed mock quality checks over HTTP; refuse physical camera mode."""

import argparse
import json
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from edge_node.camera import jpeg_dimensions
from edge_node.config import EDGE_ROOT

CASES = {
    "demo-perfect": [],
    "demo-partial": [],
    "demo-skewed": [],
    "demo-blurry": ["missing_markers", "blurry"],
    "demo-missing-marker": ["missing_markers"],
    "demo-dark": ["too_dark"],
    "demo-uneven-light": ["uneven_lighting"],
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def verify(url: str) -> dict[str, object]:
    def request(method: str, path: str) -> tuple[int, bytes, dict[str, str], float]:
        started = perf_counter()
        try:
            response = urlopen(
                Request(url.rstrip("/") + path, method=method), timeout=20
            )
        except HTTPError as exc:
            response = exc
        with response:
            body = response.read()
            return (
                response.status,
                body,
                {key.lower(): value for key, value in response.headers.items()},
                round((perf_counter() - started) * 1000, 2),
            )

    status, body, _, _ = request("GET", "/health")
    health = json.loads(body)
    require(
        status == 200 and health["camera_mode"] == "mock", "Ready mock mode required"
    )
    require(
        set(CASES) <= {sample["id"] for sample in health["available_samples"]},
        "Phase 4 demo catalog is missing; deploy it and restart the service",
    )
    records = []
    for sample, reasons in CASES.items():
        status, body, headers, round_trip = request("POST", f"/quality?sample={sample}")
        require(status == 200, f"{sample}: quality endpoint returned {status}")
        report = json.loads(body)
        require(report["demo_sample"] == sample, f"{sample}: wrong sample")
        require(report["camera_mode"] == "mock", f"{sample}: wrong source")
        require(
            report["quality"]["reasons"] == reasons,
            f"{sample}: wrong rejection reasons",
        )
        require(
            report["quality"]["accepted"] == (not reasons), f"{sample}: wrong decision"
        )
        require(report["capture_id"] == headers["x-capture-id"], f"{sample}: wrong ID")
        status, body, headers, capture_trip = request(
            "POST", f"/capture?sample={sample}"
        )
        require(status == (422 if reasons else 200), f"{sample}: wrong capture status")
        if not reasons:
            require(
                jpeg_dimensions(body) == (2592, 1944), f"{sample}: wrong dimensions"
            )
            require(
                body == (EDGE_ROOT / "demo_images" / f"{sample}.jpg").read_bytes(),
                f"{sample}: capture was modified",
            )
        else:
            require(
                json.loads(body)["quality"]["reasons"] == reasons,
                f"{sample}: no reasons",
            )
        capture_id = headers["x-capture-id"]
        status, body, _, _ = request("GET", f"/preview?sample={sample}")
        require(status == 200, f"{sample}: preview unavailable after capture")
        require(
            jpeg_dimensions(body) == (640, 480), f"{sample}: wrong preview dimensions"
        )
        require(
            body == (EDGE_ROOT / "demo_images" / f"{sample}-preview.jpg").read_bytes(),
            f"{sample}: wrong preview bytes",
        )
        status, body, _, _ = request("GET", "/health")
        latest = json.loads(body)["last_capture"]
        require(status == 200, f"{sample}: quality rejection degraded service health")
        require(latest["capture_id"] == capture_id, f"{sample}: stale health report")
        require(
            latest["quality"]["reasons"] == reasons, f"{sample}: stale measurements"
        )
        records.append(
            {
                "sample": sample,
                "report": report,
                "quality_round_trip_ms": round_trip,
                "capture_round_trip_ms": capture_trip,
            }
        )
    durations = [item["report"]["quality_ms"] for item in records]
    return {
        "verified_at": datetime.now(UTC).isoformat(),
        "url": url,
        "status": "pass",
        "quality_ms_mean": round(statistics.mean(durations), 2),
        "quality_ms_max": max(durations),
        "cases": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8001")
    parser.add_argument(
        "--output",
        type=Path,
        default=EDGE_ROOT / "data/phase4-verification/report.json",
    )
    args = parser.parse_args()
    try:
        report = verify(args.url)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        return 1
    print(
        f"PASS: all seven quality reports, captures, previews, and health updates. "
        f"Quality mean/max: {report['quality_ms_mean']}/{report['quality_ms_max']} ms. "
        f"Report: {args.output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
