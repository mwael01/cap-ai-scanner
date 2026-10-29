# Edge Reliability and Recovery — Phase 5

Phase 5 is verified on the laptop and Raspberry Pi 3B using the **mock camera** and
**real LED feedback**, with the TMB12A05 buzzer disabled pending its driver.
Physical camera capture, audible buzzer testing, and host grading remain separate.

## Runtime behavior

- One image operation at a time, including preview, capture, and quality checks.
  Overlap returns 503 with `Retry-After: 1` and `Cache-Control: no-store`; it does
  not replace the active operation or interfere with its feedback.
- Missing/invalid startup demo catalogs are retried by health/image requests.
  Restoring valid files recovers the provider without restarting or changing modes.
  Existing catalog edits still require restart once a provider is initialized.
- Missing/corrupt JPEGs return 503. Restoring the file permits the next capture.
  Quality rejection remains 422 for `/capture`, or a measured rejection in a 200
  `/quality` response; a rejected page does not make the service unavailable.
- Unexpected processing exceptions return a clear 500 response, are logged, and
  release the capture lock. The next request can succeed. Full-image failures
  trigger brief failure feedback; preview/health polls do not trigger feedback.
- `rpicam-still` remains a direct subprocess with a configured deadline (default
  10 seconds). Timeout kills and reaps that process. A real executable stub test
  verifies termination and a subsequent successful capture, without camera access.

## Health telemetry

`GET /health` now includes a bounded `runtime` object:

| Field | Meaning |
| --- | --- |
| `instance_id` | New ID for each application instance; changes after restart/reboot |
| `process_id`, `uptime_s` | Actual Python worker PID and monotonic application uptime |
| `in_flight` | Current capture ID, operation (`preview`, `capture`, `quality`), and elapsed milliseconds; otherwise null |
| `completed`, `counts` | Completed image operations, plus accepted/rejected/preview/capture-error/client-error/internal-error/busy counters |
| `last_error` | Latest historical image-handler error with capture ID, kind, UTC timestamp, and bounded detail; otherwise null |
| `process.rss_mb`, `process.peak_rss_mb`, `process.threads` | Linux `/proc/self/status` measurements for the Python worker; null where unsupported |

Counters cover requests that reach the image handler, not every HTTP endpoint or
FastAPI validation error. Busy attempts do not count as completed image operations.
Historical errors remain visible after recovery; health readiness and the latest
capture identify current behavior. Statistics and last-capture data are memory-only
and reset with the application. Image data is never retained in this telemetry.

Memory values use MiB despite the historical `_mb` field suffix. The root
`ram_used_mb` still means total host memory use; it is different from process RSS.
Linux RSS/high-water values are reported kernel observations, not instrumented
allocation measurements.

## Service startup, shutdown, and crash recovery

The updated unit keeps the existing `admin` user, GPIO access, required private
`.env`, and offline locked `uv` environment. It adds:

- `Restart=on-failure`, with a three-second restart delay and at most five starts
  per 60-second window, to prevent an endless startup-failure loop.
- `SuccessExitStatus=143`, because `uv` can map forwarded SIGTERM to exit code 143.
  An orderly stop is successful; a killed worker returning 137 still triggers recovery.
- `KillMode=control-group` to include worker/camera children in service termination.
- A 75-second stop allowance, covering the maximum configurable camera timeout and
  cleanup. Uvicorn uses one worker, a five-second keep-alive timeout, and a graceful
  request-drain allowance of camera timeout plus five seconds.
- `ExecStopPost` running `python -m edge_node.reset_outputs` through offline `uv`.
  In native mode it drives only enabled outputs low, then releases them as inputs
  with pull-down bias. GPIO Zero's ordinary close leaves floating inputs, so the
  stop hook explicitly establishes the final bias through lgpio. A disabled buzzer
  is not claimed or driven. Mock/disabled modes never access real GPIO.

Graceful ASGI shutdown cancels feedback and closes devices. The separate stop hook
also runs after a worker crash. Abrupt process death cannot execute Python cleanup
immediately; observed cleanup/restart times are recorded below. These checks cover
supervised process failure, not arbitrary electrical or kernel faults.

Install the unit after deploying the matching source and environment:

```bash
cd ~/cap-ai-scanner
sudo install -m 644 edge/systemd/cap-edge.service /etc/systemd/system/cap-edge.service
sudo systemctl daemon-reload
sudo systemctl restart cap-edge.service
systemctl show cap-edge.service --no-pager -p ActiveState -p NRestarts -p ExecStopPost
```

Keep using `make edge-setup-gpio` when syncing a Pi with physical LEDs. Do not run
`reset_outputs` alongside the active GPIO service: the stop hook owns pins only
after the service has released them. After fixing a configuration problem that
exhausted the start limit, use `sudo systemctl reset-failed cap-edge.service`, then
`sudo systemctl start cap-edge.service` and verify `/health`.

## Repeatable checks

```bash
make check
make test
make edge-verify-quality EDGE_URL=http://192.168.0.144:8001
make edge-verify-reliability EDGE_URL=http://192.168.0.144:8001 CAPTURES=150
```

The reliability checker refuses a physical camera and performs no service control.
Run it with no other capture client active. It cycles the seven demo cases, checks
full-size JPEGs or expected rejection reasons, measures response time and process
RSS, starts a synchronized 16-client burst, checks health during processing, and
confirms recovery after busy/invalid requests and automatic feedback completion.
It verifies operation counters against observed outcomes and detects unexpected
application restarts. Reports, including partial failure results, are written to
ignored `edge/data/phase5-verification/load.json`.

The default verification budget is 256 MiB process RSS/high-water, with no more
than 32 MiB median RSS growth between the first and last ten sequential captures.
These are test thresholds, not an enforced runtime memory limit. A bounded run is
useful evidence, not proof of leak-free operation over unlimited time. The camera
and fixtures stay fixed to full 2592 × 1944 images; heavy ML remains off the Pi.

For an intentional crash test, use the currently installed service only during a
test window; it will briefly be unavailable. First verify mock camera mode and the
buzzer setting in `/health`, then kill the reported Python worker PID as `admin`:

```bash
# Substitute the current runtime.process_id, after verifying it belongs to cap-edge.service.
kill -KILL <python-worker-pid>
systemctl show cap-edge.service --no-pager -p ActiveState -p NRestarts
```

Poll `/health` until it returns online with a new `instance_id`, check GPIO outputs,
and make another capture. For graceful verification, use `sudo systemctl stop`,
check inactive/successful state and low LED inputs, then `sudo systemctl start`.
The detailed controlled probe and JSON observations from this session are in the
ignored verification directory; the committed automated tests use mock pins and
temporary files, never real camera/GPIO hardware.

## Verification record — 2026-10-29

Ruff and all **62 automated tests pass on laptop and Pi** (Pi: 15.517 seconds).
Recovery tests cover startup catalog restoration, corrupt-file repair, unexpected
processing errors, busy-operation preservation, real subprocess timeout/reaping,
GPIO stop-hook cleanup, and preserving the disabled buzzer. No fixture in the
running service was deliberately corrupted; failure tests use temporary copies.

| Check | Observed result |
| --- | --- |
| Consecutive demo captures | 150/150 expected responses: 66 accepted JPEGs and 84 quality rejections |
| HTTP response latency, sequential run | Mean 218.83 ms; p95 300.26 ms; maximum 402.65 ms |
| Simultaneous 16-client burst | 1 completed quality check; 15 retryable busy responses |
| Health during active processing | Remained online; maximum observed response 130.58 ms |
| Sequential process RSS | Maximum 114.49 MiB; first/last-ten median growth 0.73 MiB |
| Reported process peak including concurrency | 115.77 MiB, below the 256 MiB verification budget |
| Invalid request followed by valid capture | 404 followed by successful full-size JPEG; counters matched observed requests |
| Unexpected service errors during load | None; instance ID remained constant |
| SIGKILL during active green feedback | Auto-restarted once; online in 8.765 seconds with new worker/instance |
| LED cleanup after worker kill | Both inputs observed low after 1.517 seconds; GPIO23 remained input |
| Graceful stop/start | Stop ended inactive/successfully, stop hook exited 0, LED inputs low; online again in 6.052 seconds |
| Feedback after request errors and rapid captures | Returned to all-off; no tone started while buzzer disabled |
| Pi reboot and boot startup | Changed boot ID; SSH key access restored; unit enabled/active, both LEDs off initially |
| Post-boot image checks | Accepted and rejected samples produced expected results; feedback ended with both outputs off |
| HTTP capture file accumulation | None; existing capture-file count unchanged before/after all checks |

The load report retains the original sequential RSS maximum. The separate
`memory-audit.json` derives the whole-run peak from its recorded final Linux
high-water value and confirms the same budget. `crash.json` and `graceful.json`
record process/instance changes, register observations, and post-recovery captures.
`reboot.json` and `post-reboot-system.txt` record boot/startup checks. The final unit
is enabled and active, still in mock-camera / real-LED mode with the buzzer disabled.

These are synthetic capture/quality/Wi-Fi measurements, not physical camera
latency, grading accuracy, or scan-to-rendered-grade time. The original camera
fault and TMB12A05 driver requirement remain unchanged. Phase 5 completion does
not satisfy those deferred hardware or end-to-end grading requirements.

## Primary references

- [systemd service configuration](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html)
- [uv signal handling](https://docs.astral.sh/uv/concepts/projects/run/#signal-handling)
- [FastAPI lifespan cleanup](https://fastapi.tiangolo.com/advanced/events/)
