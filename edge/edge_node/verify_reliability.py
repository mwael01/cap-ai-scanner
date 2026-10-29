"""HTTP endurance/concurrency checks for a deployed mock camera; no service control."""

import argparse
import json
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier, Event
from time import perf_counter
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from edge_node.camera import jpeg_dimensions
from edge_node.config import EDGE_ROOT
from edge_node.verify_quality import CASES, require


def verify(url: str, captures: int, burst: int, max_rss_mb: float) -> dict:
    report: dict = {
        "started_at": datetime.now(UTC).isoformat(),
        "url": url,
        "camera_mode": "mock",
        "requested_captures": captures,
        "burst_size": burst,
        "sequential": [],
        "health_under_load": [],
    }

    def request(method: str, path: str) -> tuple[int, bytes, dict[str, str], float]:
        started = perf_counter()
        try:
            response = urlopen(
                Request(url.rstrip("/") + path, method=method), timeout=15
            )
        except HTTPError as exc:
            response = exc
        with response:
            body = response.read()
            return (
                response.status,
                body,
                {k.lower(): v for k, v in response.headers.items()},
                (perf_counter() - started) * 1000,
            )

    def health() -> tuple[dict, float]:
        status, body, _, elapsed = request("GET", "/health")
        require(status == 200, f"Health returned {status}")
        data = json.loads(body)
        require(data["camera_mode"] == "mock", "Refusing to exercise a physical camera")
        require("runtime" in data, "Deploy Phase 5 runtime telemetry first")
        return data, elapsed

    try:
        baseline, _ = health()
        identity = baseline["runtime"]["instance_id"]
        report["baseline"] = baseline
        sample_ids = list(CASES)
        for index in range(captures):
            sample = sample_ids[index % len(sample_ids)]
            reasons = CASES[sample]
            status, body, headers, elapsed = request(
                "POST", f"/capture?sample={sample}"
            )
            require(
                status == (422 if reasons else 200),
                f"Capture {index + 1}: unexpected {status}",
            )
            require(headers["x-camera-mode"] == "mock", "Unexpected camera source")
            require(headers["x-demo-sample"] == sample, "Wrong sample selected")
            if reasons:
                require(
                    json.loads(body)["quality"]["reasons"] == reasons,
                    "Wrong rejection reasons",
                )
            else:
                require(jpeg_dimensions(body) == (2592, 1944), "Wrong JPEG size")
            data, _ = health()
            require(
                data["runtime"]["instance_id"] == identity,
                "Service restarted during endurance test",
            )
            require(
                data["runtime"]["in_flight"] is None,
                "Capture did not release its operation",
            )
            report["sequential"].append(
                {
                    "sample": sample,
                    "status": status,
                    "http_ms": round(elapsed, 2),
                    "edge_total_ms": float(headers["x-edge-total-ms"]),
                    "quality_ms": float(headers["x-edge-quality-ms"]),
                    "rss_mb": data["runtime"]["process"]["rss_mb"],
                }
            )

        barrier = Barrier(burst + 1)

        def overlap() -> tuple[int, bytes, dict[str, str], float]:
            barrier.wait(timeout=10)
            return request("POST", "/quality?sample=demo-perfect")

        with ThreadPoolExecutor(max_workers=burst) as pool:
            futures = [pool.submit(overlap) for _ in range(burst)]
            barrier.wait(timeout=10)
            while len(report["health_under_load"]) < 3 or not all(
                f.done() for f in futures
            ):
                data, elapsed = health()
                report["health_under_load"].append(
                    {
                        "http_ms": round(elapsed, 2),
                        "in_flight": data["runtime"]["in_flight"],
                    }
                )
                Event().wait(0.01)
            replies = [future.result() for future in futures]
        accepted = busy = 0
        for status, body, headers, _ in replies:
            if status == 200:
                accepted += 1
                require(
                    json.loads(body)["quality"]["accepted"],
                    "Good burst image was rejected",
                )
            else:
                require(
                    status == 503 and headers.get("retry-after") == "1",
                    "Busy response was not retryable",
                )
                require(
                    "busy" in json.loads(body)["detail"].lower(),
                    "Unexpected 503 failure",
                )
                busy += 1
        report["burst"] = {"accepted": accepted, "busy": busy}
        require(
            accepted > 0 and busy > 0,
            "Burst did not exercise both processing and busy responses",
        )
        require(
            any(item["in_flight"] for item in report["health_under_load"]),
            "Could not observe health while processing",
        )

        # Invalid client input must not poison the next legitimate capture.
        status, _, _, _ = request("POST", "/capture?sample=not-a-sample")
        require(status == 404, "Unknown sample did not return 404")
        status, body, _, _ = request("POST", "/capture?sample=demo-perfect")
        require(
            status == 200 and jpeg_dimensions(body) == (2592, 1944),
            "Capture failed after busy/client errors",
        )

        deadline = perf_counter() + 2
        while True:
            final, _ = health()
            indicators = final["indicators"]
            if not indicators["feedback_active"] or perf_counter() >= deadline:
                break
            Event().wait(0.025)
        require(
            not any(
                indicators[key]
                for key in ("feedback_active", "green_on", "red_on", "tone_playing")
            ),
            "Feedback did not return to off",
        )
        runtime = final["runtime"]
        require(runtime["instance_id"] == identity, "Service restarted unexpectedly")
        require(runtime["in_flight"] is None, "Camera remained locked")
        before, after = baseline["runtime"]["counts"], runtime["counts"]
        require(
            after["accepted"]
            + after["rejected"]
            - before["accepted"]
            - before["rejected"]
            == captures + accepted + 1,
            "Capture counters disagree (or another capture client is active)",
        )
        require(after["busy"] - before["busy"] == busy, "Busy counter disagrees")
        require(
            after["client_error"] - before["client_error"] == 1,
            "Client error counter disagrees",
        )
        require(
            all(after[k] == before[k] for k in ("capture_error", "internal_error")),
            "Unexpected service error during load",
        )

        rss = [row["rss_mb"] for row in report["sequential"]]
        require(
            all(value is not None for value in rss),
            "Process RSS unavailable on this platform",
        )
        growth = statistics.median(rss[-10:]) - statistics.median(rss[:10])
        peak = max(
            max(rss),
            runtime["process"]["rss_mb"] or 0,
            runtime["process"]["peak_rss_mb"] or 0,
        )
        require(peak <= max_rss_mb, "Process RSS exceeded the configured budget")
        require(
            growth <= 32, "RSS grew over 32 MiB between the first/last ten captures"
        )
        durations = [row["http_ms"] for row in report["sequential"]]
        report.update(
            {
                "status": "pass",
                "final": final,
                "http_mean_ms": round(statistics.mean(durations), 2),
                "http_p95_ms": round(
                    statistics.quantiles(durations, n=100, method="inclusive")[94], 2
                ),
                "http_max_ms": max(durations),
                "sequential_rss_max_mb": max(rss),
                "rss_max_mb": peak,
                "rss_growth_mb": round(growth, 2),
                "rss_budget_mb": max_rss_mb,
                "health_under_load_max_ms": max(
                    row["http_ms"] for row in report["health_under_load"]
                ),
            }
        )
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        report.update({"status": "fail", "error": str(exc)})
    report["finished_at"] = datetime.now(UTC).isoformat()
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8001")
    parser.add_argument("--captures", type=int, default=100)
    parser.add_argument("--burst", type=int, default=16)
    parser.add_argument("--max-rss-mb", type=float, default=256)
    parser.add_argument(
        "--output", type=Path, default=EDGE_ROOT / "data/phase5-verification/load.json"
    )
    args = parser.parse_args()
    if not 10 <= args.captures <= 10000 or not 2 <= args.burst <= 32:
        parser.error("Use 10–10000 captures and a burst of 2–32 clients")
    if not 0 < args.max_rss_mb < 1024:
        parser.error("RSS budget must be between 0 and 1024 MiB")
    report = verify(args.url, args.captures, args.burst, args.max_rss_mb)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    if report["status"] != "pass":
        print(f"FAIL: {report['error']}; report: {args.output}", file=sys.stderr)
        return 1
    print(
        f"PASS: {args.captures} captures; burst {report['burst']}; "
        f"HTTP p95 {report['http_p95_ms']} ms; RSS max {report['rss_max_mb']} MiB; "
        f"report: {args.output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
