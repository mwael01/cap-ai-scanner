# Milestone 7.5: Local Student Foundation

The later [exam paper verification](23-exam-papers-verification.md) adds personalized
multi-page PDFs and page collection without replacing this foundation's records.

Implemented on 2026-10-29. The Pi runs SQLite schema v2 and the student APIs
without internet, login, cloud services, or a runtime laptop. The complete
requirements remain in [Students and Progress](16-students-and-progress.md).
This release supplies API and print workflows; the full dashboard tools remain
Milestones 10/11, and Supabase synchronization remains Milestone 8.

## Implemented behavior

- Student profiles require a string school ID and name, preserve leading zeros,
  and support optional email, edits, archives, and stable internal UUIDs. Classes,
  subjects and multiple class memberships retain their history.
- UTF-8/BOM CSV imports use `student_id,name` and optional `email`. Preview first;
  commit applies the entire valid batch atomically. Existing codes update the same
  profile; blank emails preserve existing values. Group additions are additive.
  Duplicate/invalid rows and stale edits cannot partially import. Retrying the same
  committed preview returns its original result. Limits: 2 MiB and 5,000 rows.
- Assignments snapshot the selected class/student audience, deduplicating students
  in overlapping groups. Later enrollment changes do not invent old absences.
  Withdrawal retains a reason and history.
- `a4-student-v1` adds an identity QR outside answer ROIs and marker quiet zones.
  The first question's annotation rectangle is narrowed to leave room; bubble
  coordinates and scoring are unchanged. Payloads contain only the internal UUID,
  never a name/email or exam selection. OpenCV reads the warped QR region, with
  bounded retries for resampling blur and finder-pattern tolerance.
- Unknown/missing/malformed/ambiguous identities retain the scan unassigned.
  Explicit manual selection is supported; a known QR/manual mismatch or archived
  QR requires teacher review. Identity changes append events without rewriting
  the original report or JPEGs. Correcting an accidental capture-created assignment
  withdraws it if no attempts remain; explicit teacher assignments remain due.
- Teacher reviews require a reason and valid scores for every active question.
  Each correction creates a revision on the original physical attempt. Active
  written questions remain pending until finalized; merely printing writing crops
  does not make an objective exam pending. Changed maximum points require explicit
  approval and results on the new score basis before they count again.
- Progress uses the latest final capture per logical assessment, points weighting,
  and missing zeros after deadline/closure. Open, pending and withdrawn assignments
  are excluded from the score denominator. A zero denominator returns `null`.
  Results expose completion/status counts, unresolved work, subject/date/class
  filters, topic totals, cohort comparisons and the latest 100 attempt summaries.
  Complete attempt history remains available through paginated submission reads.
  **80/100 + 10/20 + missing 10 = 69.23%** is an acceptance test.

All metadata changes retain revisions and pending-sync state. No cloud delivery
or metadata completeness claim is made: progress explicitly reports `local_records`
and `cloud_sync: not_implemented`.

## API and printing

Open `http://192.168.0.144:8001/docs` for executable request schemas and examples.
Fields named `student_ref`, `class_ref`, `subject_ref` and `assessment_ref` are
32-character internal UUIDs; `student_code` is the school ID.

| Operation | Endpoint |
| --- | --- |
| Find/create/edit/archive students | `GET/POST /students/local`, `GET/PATCH /students/local/{id}` |
| Class membership history/update | `GET /students/local/{id}`, `POST /students/local/{id}/memberships` |
| Classes and subjects | `GET/POST /classes/local`, `PATCH /classes/local/{id}`; equivalent `/subjects/local` routes |
| CSV example, preview, atomic commit | `GET /students/local/import/template`, `POST /students/local/import/preview`, `POST /students/local/import/commit` |
| Create immutable exam/key version | `POST /exams/local`; optionally set `assessment_ref`, `objective_points`, `written_questions`, `question_topics` |
| Logical assessment title/subject/deadline/closure | `GET /assessments/local`, `PATCH /assessments/local/{id}` |
| Snapshot assignments | `GET/POST /assessments/local/{id}/assignments` |
| Withdraw/reinstate assignment | `PATCH /assignments/local/{id}` |
| Grade with manual fallback | `POST /grade` with `exam_id` or `template_id`, and optional canonical `student_ref` |
| Unassigned queue | `GET /submissions/local?unassigned=true` |
| Current identity and grading history | `GET /submissions/local/{id}/state` |
| Confirm/correct identity | `POST /submissions/local/{id}/student` |
| Append/finalize teacher review | `POST /submissions/local/{id}/reviews` |
| Progress, filters and basic CSV | `GET /students/local/{id}/progress`, `/progress.csv` |
| Personalized A4 print view | `GET /students/local/{id}/sheet` |

Edits, reviews, links, memberships, and assignment operations require
`expected_revision` from the current record. Stale changes return 409; invalid
input returns 422 and missing records 404. Import commit uses its preview token.
The original `/submissions/local/{id}` and image URLs remain immutable; clients
must use `/state` for corrections and confirmed identities.

The print view embeds its image, style and sizing script. It supports Unicode
names through browser fonts; print **A4, 100%, no margins/headers/footers**, or use
browser Save as PDF. It fits long names/IDs within their fields. Rich student/class
PDF reports and dashboard print controls remain later work. The command-line
renderer generates Latin-text engineering PDFs and QR/JPEG fixtures:

```bash
cd edge
uv run --locked --group print python ../templates/generate_exam.py \
  --student-ref <existing-student-uuid> \
  --student-name 'Demo Student' --student-code '0012'
```

Exam selection stays explicit: the student QR does not identify the exam or key.
Old `a4-v1` and `demo-v1` layouts remain supported. Do not overwrite bundled demo
JPEGs with curl output; use `edge/data/` for captures.

## Migration and recovery

The first database operation migrates recognized v1 databases to v2. Before DDL,
`student_schema.py` checks disk reserve, writes an SQLite-consistent backup under
`edge/data/backups/`, and verifies it. DDL, metadata backfill and `user_version=2`
commit together; failure rolls them back and keeps the backup. Unknown schemas
are refused. Each legacy exam becomes a distinct logical assessment; legacy
student text stays unassigned until an explicitly confirmed link.

New tables are `local_students`, `local_classes`, `local_subjects`,
`local_enrollments`, `local_assessments`, `local_exam_assignments`,
`local_exam_assignment_classes`, `local_grading_revisions`,
`local_student_link_events` and `local_import_previews`. Existing exams/submissions
receive additive references and status fields. Assignment `origin` distinguishes
teacher expectations from capture-created links; mirror it during Milestone 8.
No original report, question result or image bytes are rewritten.

Backups are intentionally retained. Stop the service before restoring a backup;
keep the current database and its WAL/SHM together as a recovery copy. Do not copy
a bare database file while the service is writing it. A v1 backup opened by this
release migrates again; run the matching old code only when deliberately reverting.

## Verification evidence

- Host: **108 tests pass**, plus Ruff lint/format and the lightweight environment
  check. Pi: **108 tests pass**; the final student-focused regression run also
  passes after the archived-identity and strict-CSV refinements.
- Tests cover legacy migration/backup and injected rollback; roster/CSV atomicity,
  stale edits, repeat imports and confirmed legacy links; overlapping groups and
  transfers; attempts/corrections, mixed exams, changed point bases, missing zeros,
  weighted totals and filters; QR/manual/conflict/archived states and offline reopen.
- QR sweep: **64/64** generated UUIDs decode after synthetic 5MP JPEG capture and
  alternating perspective distortion on the host. Seventeen varied payloads plus
  the Pi-observed regression payload are retained in the automated test suite.
- Production migration was first exercised on a database copy. Before and after
  the real migration: **3 exams, 34 submissions, 340 answers and 204 images**;
  integrity check `ok`; every original report and image hash unchanged.
  The subsequent API/benchmark checks add 11 synthetic scans; final totals are
  **45 submissions and 270 images**.
- Live API verification creates two clearly named synthetic students, a class,
  subject and assigned exam, imports idempotently, grades with manual identity,
  appends a teacher correction, and checks **80%** and a closed missing **0%**.
  Original JSON/JPEG hashes, revision history, progress, CSV and print view are
  checked again after service restart.
- Ten warm durable scans: **706.35 ms p95**, **491.60 ms** quality/CV/OMR/annotation
  p95, **31.24 ms** OMR p95, **195.99 ms** persistence p95; service peak
  **120.62 MiB**. These scans use the legacy demo layout without QR; QR-specific
  end-to-end timing is not claimed from this benchmark.
- Camera remains mocked; native green/red indicators retain equal **250 ms**
  pulses and automatic all-off. BCM23 buzzer remains disabled. No new runtime
  dependencies, camera firmware changes, or heavy inference packages were added.

Ignored verification artifacts are under `edge/data/phase75-verification/` on the
Pi (pre-migration backup/hash audits, test logs, API snapshot and benchmark report).
Generated print artifacts remain under `templates/output/phase75/` on the host.
Reproduce the live API checks with:

```bash
make edge-verify-students EDGE_URL=http://192.168.0.144:8001
# Then, after restarting the Pi service, recheck the same retained records:
cd edge
uv run --locked --no-sync python -m edge_node.verify_students \
  --url http://192.168.0.144:8001 --verify-only
```

The verifier intentionally retains synthetic records and never edits an existing
roster. Each creation run adds a separate small verification group/exam; use
`--verify-only` to recheck without creating more records.

Physical camera/printed-page identity acceptance, actual grading accuracy, rich
reports, cloud/dashboard parity and full metadata synchronization remain unverified.
The earlier **1.21 s cold first scan** timing gap remains open; this milestone's
warm measurements do not close it. Proceed to Milestone 8 only after this phase is
reviewed and the user authorizes the next phase.
