# Milestone 7: Local SQLite Persistence and Offline History

> Implemented schema-v1 contract and verification record. [The student extension](16-students-and-progress.md)
> specifies a future schema-v2 migration in Milestone 7.5: canonical roster IDs,
> memberships/assignments, QR/manual linking, grading history and progress. The
> extension is not implemented by the documentation update; current IDs remain
> optional free text and the existing database/image records are unchanged.

The Pi now saves successful objective grades, their exact exam/answer-key snapshots,
manual student identifiers, per-question results, and raw/warped/annotated/cropped
JPEGs in **`edge/data/scanner_local.db`**. Grading and history access need no runtime
laptop, internet, cloud account, or model download. The camera remains in mock mode.

## What is saved

One SQLite transaction saves the exam snapshot, submission, all question results,
and all JPEGs. Images are SQLite BLOBs rather than loose files, so a failed write
cannot publish a score with missing image files. Foreign keys enforce the record
relationships; a failed transaction rolls back all its inserts.

SQLite uses **WAL**, **`synchronous=FULL`**, a 250 ms busy timeout, and one connection
per operation. The schema version is 1. Unknown versions or existing unrecognized
tables are rejected; there is no destructive automatic database replacement.
Database files and generated runtime artifacts are excluded from Git.

| Table | Contents |
| --- | --- |
| `local_exams` | Stable ID, title, template ID, full versioned layout snapshot, answer key, creation time |
| `local_submissions` | Increasing local sequence, capture/submission ID, exam ID, optional student ID, camera/sample provenance, objective score, review flag, pending sync status, immutable result JSON |
| `local_question_results` | Per-question status, points and full answer details including measured fill ratios |
| `local_images` | Submission ID, image name, SHA-256, original JPEG bytes |

`POST /grade` returns success and starts its **250 ms green pulse only after the
transaction commits**. Storage errors return retryable 503 and red feedback; no
unsaved result is advertised as saved. `/capture` and `/quality` retain their
original image-check behavior and do not save submissions. Their green pulse still
means image quality passed. Rejected images and failed grades create no submission.

Historical images remain accessible after new scans, a service restart, or reboot.
Each image is checked against its stored SHA-256 when read. History pages exclude
JPEGs and detailed result JSON to keep Pi memory use small. No image history is
retained in application RAM. Only the latest capture telemetry remains in memory.

## Configuration and storage pressure

Defaults in `edge/.env.example`:

```dotenv
LOCAL_DB_PATH=data/scanner_local.db
LOCAL_MIN_FREE_MB=128
```

Relative paths resolve from `edge/`. The reserve guard runs before a grading
capture and again with allowance for image data/WAL/checkpoint space before saving.
When the reserve is reached, new grades fail visibly. Existing records are never
automatically pruned. History/image reads and the original capture/quality APIs
remain available when the database itself can still be read.

`GET /health.storage` reports availability, `mode: local_only`, schema version,
exam/submission counts, `pending_sync`, main database size, free space, reserve,
and current error detail (`last_error` retains an earlier database error for
diagnostics). Overall health returns 503 if local persistence is
unavailable. `runtime.counts.storage_error` counts failed grading saves/preflights.
A temporary write lock or repaired database can recover without restarting the app.
The lock timeout bounds contention; it does not turn a broken database into a new,
empty one.

All saved submissions currently have `sync_status: pending` and health reports
`cloud_sync: not_implemented`. This is an explicit future-sync marker, not an active
upload dispatcher or an internet-connectivity indicator. Supabase synchronization
is **Milestone 8**. No cloud credentials are required here.

## Saved exams and grading

Create a saved exam on the Pi using the bundled geometry and an explicit key:

```bash
curl -fsS -H 'Content-Type: application/json' \
  --data '{"title":"Science practice","template_id":"demo-v1","answer_key":{"q1":"B","q2":"C","q3":"A","q4":"D","q5":"B","q6":"T","q7":"F","q8":"T","q9":"T","q10":"F"}}' \
  http://localhost:8001/exams/local
```

Use the returned `id` in a grading request:

```json
{"exam_id":"<returned 32-character id>","student_id":"DEMO-001"}
```

Send it as JSON to `POST /grade?sample=demo-perfect`. Saved exams are immutable:
the stored layout and key are used even if the current template files change.
Create a new exam to revise a key. There is no update/delete or historical regrade
endpoint in this milestone.

The earlier request remains supported:

```bash
curl -fsS -H 'Content-Type: application/json' \
  --data '{"template_id":"demo-v1","student_id":"DEMO-002"}' \
  'http://localhost:8001/grade?sample=demo-partial'
```

This uses the bundled example key unless an explicit `answer_key` is supplied.
An automatic exam snapshot is reused for identical layout/key content; a changed
key creates a different snapshot. Select exactly one of `exam_id` or `template_id`.
A saved exam cannot be combined with a request-time key override. Student IDs are
optional, manually supplied, trimmed strings (up to 64 characters); OCR is not
invented. New exam titles are required and limited to 120 characters.

Only the ten objective points are currently scored. Handwriting crops remain
`pending_heavy_ai`; no complete-exam percentage or essay score is fabricated.

## HTTP contract and timings

| Method | Path | Behavior |
| --- | --- | --- |
| POST | `/exams/local` | Save a title, template snapshot and explicit answer key; 201 |
| GET | `/exams/local?limit=20&offset=0` | Exam summaries, `next_offset`; limit 1–100 |
| GET | `/exams/local/{exam_id}` | Saved exam with exact layout and key; 404 if absent |
| POST | `/grade` | Capture, quality, local grading, atomic save, then success feedback |
| GET | `/grade/latest` | Latest durable result, including after restart; 404 if none |
| GET | `/submissions/local?limit=20&before=<sequence>&exam_id=<id>` | Newest-first summaries with optional exam filter and `next_before` cursor |
| GET | `/submissions/local/{submission_id}` | One durable result; 404 if absent |
| GET | `/grade/{capture_id}/images/{name}` | Persisted JPEG for any saved result; 404 if absent |

History pagination uses a sequence cursor so new scans do not shift subsequent
pages. Pass `next_before` as `before`; a null cursor means the last page. Limits
are 1–100. Exam list offsets are capped at 100000. List responses do not embed
images. All local result/image responses disable browser caching.

A successful live grading response includes the previous grading fields, plus
`exam_id`, `student_id`, `storage: {saved: true, sync_status: pending}`, and:

- `processing_ms`: capture, validation, and CV/OMR/annotation before persistence.
- `persistence_ms`: save operation through successful commit and connection close.
- `total_ms`: whole live operation through commit and feedback scheduling.
- `X-Edge-Persistence-Ms` and `X-Edge-Total-Ms`: corresponding live response headers.

The durable archive keeps **`processing_ms`**, capture/quality timings, and all
CV/OMR stage timings. It omits transient indicator snapshots and the live-only
`total_ms` / `persistence_ms`: the final commit duration cannot be written inside
that same transaction before it has finished. Live totals and persistence timings
are returned/logged after commit; no fabricated pre-commit value is stored as an
end-to-end total. `GET /grade/latest` therefore returns the durable result rather
than a byte-for-byte copy of the earlier live response. After restart,
`/health.last_capture` resets while `/grade/latest` and history remain available.

Storage/read/checksum failures return 503; a missing record returns 404. Invalid
requests return 422 before capture. The existing camera lock also covers saving,
so overlapping image operations still receive retryable 503. History reads can
run during grading; SQLite WAL allows readers alongside the current writer.

## Backup

Use SQLite's backup API for a consistent live backup, rather than copying only a
possibly active `.db` file. On the Pi, from `edge/`:

```bash
uv run --locked --no-sync python - <<'PY'
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from edge_node.config import Settings

path = Settings().local_db_path
backup = path.parent / 'backups' / f"scanner-{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}.db"
backup.parent.mkdir(parents=True, exist_ok=True)
with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(backup)) as target:
    source.backup(target)
print(backup)
PY
```

A restore requires stopping the service and preserving the existing database plus
any `-wal`/`-shm` sidecars before installing the verified backup. Never delete the
live database to clear an error. No automatic history deletion is implemented.

## Verification

```bash
make check
make test
make edge-verify-persistence EDGE_URL=http://192.168.0.144:8001
cd edge
uv run --locked --no-sync python -m edge_node.verify_grading \
  --url http://192.168.0.144:8001 --captures 30 \
  --output data/phase7-verification/grading
```

The persistence checker refuses physical camera mode. It creates two clearly
labeled synthetic saved exams and three scans (10/10, 4/10, and 9/10 with a revised
key), checks persisted results/image hashes, pagination and rejection behavior,
and leaves those records available for review. It does not restart services or
change networking.

After a controlled restart or reboot, verify the saved snapshot without making
new captures:

```bash
cd edge
uv run --locked --no-sync python -m edge_node.verify_persistence \
  --url http://192.168.0.144:8001 \
  --snapshot data/phase7-verification/persistence.json \
  --output data/phase7-verification/after-restart.json
```

Unit tests use isolated temporary databases and mock GPIO. They verify reopened
apps, outbound sockets/DNS blocked, changed-key traceability, bounded pagination,
mid-transaction rollback, killed writers, checksums, locked database recovery,
low-space failures, unknown schemas and repaired corrupt files. A killed-writer
test pauses a real save before its second image insert, terminates that isolated
child, checks all tables remain empty and `integrity_check=ok`, then saves again.
This never kills the actual Pi service.

Verification on **2026-10-29**:

| Check | Observed result |
| --- | --- |
| Unit/integration tests | **93 pass** on the development machine and Pi; Pi **39.852 s**; Ruff lint/format and dependency-isolation checks pass |
| Offline proof | Grading, reopening an app and loading its saved image pass with DNS/outbound socket calls blocked; no attempted network calls |
| Repeated grading + durable saves | **30/30** synthetic scores correct; mean **670.59 ms**, p95 **750.65 ms**, maximum **763.73 ms** total live processing |
| HTTP round trip | p95 **773.78 ms** |
| CV / OMR | Quality + warp + OMR + annotation p95 **566.83 ms**; OMR p95 **38.13 ms** |
| Persistence | p95 **178.75 ms**, including commit and connection close |
| Process memory | Peak **117.88 MiB**; median first/last-five RSS change **+0.06 MiB** |
| Service restart | Same exam/score snapshots and image SHA-256 values read successfully from a new service instance |
| Pi reboot | Boot ID changed; **33 existing scans** and the latest durable grade remained; in-memory telemetry reset |
| New scan after reboot | Accepted and saved, bringing history to **34 scans**; first cold request took **1210.82 ms** including **165.61 ms** persistence |
| Database audit | **3 exams, 34 submissions, 340 question results, 204 JPEGs**; all 204 image hashes match; `integrity_check=ok`; no foreign-key violations |
| Backup | Live SQLite backup created and reopened; integrity check and saved submission count pass |
| Quality regression | All seven reports, original captures, previews, and indicator/health checks pass |
| Hardware/service state | Auto-start enabled; service active; GPIO24/25 low after pulses, GPIO23 remains input; no private config or unit changes |

The **1.21 s first scan after reboot misses the <=1.0 s local response target**.
The 30-scan repeated-run timing gate passes, including persistence; this does not
establish a cold-start guarantee. The first cold request spent 666.59 ms in quality
checking. Cold/warm performance must be measured separately in final integration;
the <=1 s local requirement remains open for cold startup and physical capture.
This limitation does not affect durable-save/recovery acceptance for Milestone 7.

Ignored evidence is under `edge/data/phase7-verification/`: `persistence.json`,
`after-restart.json`, `after-reboot.json`, `reboot-system.json`,
`post-reboot-grade.json`, `grading/report.json`, and `database-audit.json`.
The Pi also holds `edge/data/phase7-verification/verified-backup.db`. Synthetic
verification records are intentionally retained for review. No actual power-cut
test was performed; interrupted writes were tested in an isolated killed process.

Camera hardware/calibration and real-paper grading accuracy remain deferred.
The test evidence establishes local persistence and synthetic integration behavior;
it does not prove the >=85% overall accuracy or the <=5 s cloud workflow targets.
The local graphical dashboard, Supabase sync and heavy AI remain later milestones.

References: [Python sqlite3 transactions and backup](https://docs.python.org/3/library/sqlite3.html),
[SQLite synchronous guarantees](https://sqlite.org/pragma.html#pragma_synchronous),
[SQLite WAL](https://sqlite.org/wal.html).
