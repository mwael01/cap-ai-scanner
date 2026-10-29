"""Verify deployed mock quality checks over HTTP; refuse physical camera mode."""

import argparse
import json
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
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
    indicator_mode = health.get("indicators", {}).get("mode", "disabled")
    tones_started = health.get("indicators", {}).get("success_tones_started", 0)
    failure_tones = health.get("indicators", {}).get("failure_tones_started", 0)
    buzzer_enabled = health.get("indicators", {}).get("buzzer_enabled", True)

    def check_feedback(feedback: dict, accepted: bool, capture_id: str) -> None:
        if indicator_mode not in ("mock", "gpio"):
            return
        require(feedback["mode"] == indicator_mode, "Feedback mode changed")
        require(feedback["available"], "Feedback is unavailable")
        require(
            feedback.get("buzzer_enabled", True) == buzzer_enabled,
            "Buzzer mode changed",
        )
        if not buzzer_enabled:
            require(not feedback["tone_playing"], "Disabled buzzer started playing")
        require(
            feedback["state"] == ("accepted" if accepted else "rejected"),
            "Feedback state disagrees with quality",
        )
        green, red = feedback["green_on"], feedback["red_on"]
        require(not (green and red), "Both LEDs were enabled together")
        require(not green or accepted, "Green lit for a rejected image")
        require(not red or not accepted, "Red lit for an accepted image")
        if not feedback["feedback_active"]:
            require(not green and not red, "LED remained on after feedback ended")
        require(
            feedback["tone_playing"] == (buzzer_enabled and (green or red)),
            "Buzzer and LED phases disagree",
        )
        require(feedback["capture_id"] == capture_id, "Stale indicator capture ID")
        require(
            feedback["success_tones_started"] == tones_started,
            "Success tone was missed or retriggered by preview/health",
        )
        require(
            feedback["failure_tones_started"] == failure_tones,
            "Wrong failure tone count",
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
        tones_started += int(not reasons and buzzer_enabled)
        failure_tones += int(bool(reasons) and buzzer_enabled)
        check_feedback(report.get("indicators", {}), not reasons, report["capture_id"])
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
        tones_started += int(not reasons and buzzer_enabled)
        failure_tones += int(bool(reasons) and buzzer_enabled)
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
        health = json.loads(body)
        latest = health["last_capture"]
        require(status == 200, f"{sample}: quality rejection degraded service health")
        require(latest["capture_id"] == capture_id, f"{sample}: stale health report")
        require(
            latest["quality"]["reasons"] == reasons, f"{sample}: stale measurements"
        )
        check_feedback(health.get("indicators", {}), not reasons, capture_id)
        if indicator_mode in ("mock", "gpio"):
            deadline = perf_counter() + 2
            while health["indicators"]["feedback_active"] and perf_counter() < deadline:
                Event().wait(0.025)
                status, body, _, _ = request("GET", "/health")
                require(status == 200, f"{sample}: health failed during feedback")
                health = json.loads(body)
            settled = health["indicators"]
            check_feedback(settled, not reasons, capture_id)
            require(not settled["feedback_active"], f"{sample}: feedback never stopped")
            require(not settled["green_on"] and not settled["red_on"], "LED stayed on")
        records.append(
            {
                "sample": sample,
                "report": report,
                "quality_round_trip_ms": round_trip,
                "capture_round_trip_ms": capture_trip,
                "settled_indicators": health.get("indicators"),
            }
        )
    durations = [item["report"]["quality_ms"] for item in records]
    return {
        "verified_at": datetime.now(UTC).isoformat(),
        "url": url,
        "status": "pass",
        "indicator_mode": indicator_mode,
        "buzzer_enabled": buzzer_enabled,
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
