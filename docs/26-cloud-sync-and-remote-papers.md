# Pi cloud synchronization and remote exam papers

The Vercel dashboard uses the existing Supabase database and `exam-scans`
bucket. The Pi connects outward to Supabase; PDF preparation and JPEG submission
uploads do not require R2, an inbound router port, a domain, or a public Pi URL.
The updated dashboard is live at https://cap-ai-scanner.vercel.app/.

Direct streaming, preview and calibration pages still require a browser-reachable
Pi URL. The cloud relay is a small request queue, not a video proxy.

## Data synchronization

`SyncWorker` pulls rosters, classes, subjects, memberships, assessments, exam
versions, assignments/class links, submissions, grading revisions, answers and
student-link history. Deferred foreign-key validation handles assessment/exam
and submission/active-grade cycles in one SQLite transaction.

Pushes follow dependency order. A new submission is acknowledged only after its
answers, grading revisions and selected revision reference have uploaded. File
uploads have independent durable acknowledgements. Original capture JSON and
JPEG bytes are retained; cloud teacher decisions change links and selected
revisions without rewriting capture evidence.

A confirmed base revision is retained for optimistic updates. Multiple offline
edits can sync against that base. A local edit made during an HTTP request remains
pending. Concurrent edits produce teacher-visible conflicts. Conflicting teacher
grade sequence numbers retain both decisions: only an unconfirmed local grade
receives the next sequence number; its original sequence and complete payload
remain in the resolved conflict history. Different UUIDs sharing a school ID are
flagged for identity/code review and are never automatically merged.

The REST client paginates table reads and sends new publishable keys in `apikey`,
without treating them as JWT bearer tokens. Images upload individually rather
than loading the full image outbox into the Pi's RAM.

## Remote request protocol

- `remote/cap-scanner/requests/<uuid>.json`: browser requests with a five-minute
  expiry. The browser waits up to three minutes and shows the request ID.
- `remote/cap-scanner/results/<uuid>.json`: durable completion/error responses.
- `remote/cap-scanner/uploads/<uuid>.jpg`: JPEG input, limited to 10 MiB.
- `remote/cap-scanner/status.json`: scanner heartbeat, camera availability, sync
  queue/conflicts and multi-page collection status.
- `papers/<exam-uuid>/<export-uuid>.pdf`: generated PDFs, independently downloadable
  after the scanner disconnects. Local exports also enter a SQLite upload outbox.
- `papers/scans/<exam>/<attempt>/page<number>/<name>.jpg`: individual page images,
  including incomplete attempts. Final submissions also use `submission_images`.

Only named operations are supported: prepare paper, export PDF, upload scan,
capture a selected saved exam, list paper attempts, synchronize and review/resolve
conflicts. Requests cannot specify executable commands, filesystem paths or
arbitrary remote URLs. The upload path is derived from the request UUID.

The SQLite request ledger prevents replay after retries/restarts. The bridge also
checks completed cloud responses after restoring an older local database. An
interrupted operation with an uncertain outcome is reported for review rather
than silently repeated. Expired captures do not execute later. Only one active
relay may use a given `SCANNER_ID`; keep it disabled on development/mock services.
Request, result and upload objects are retained as prototype evidence; no automatic
cleanup or expiry of stored files is configured. Expiry prevents execution, not
storage retention. Public access follows this project's agreed no-login design.

Incomplete packets are published as pending metadata, not fabricated final grades.
The online progress calculation excludes them from missing-work zeros after a
deadline. A final score requires an approved revision pointer, and stale grading
versions remain pending when an assessment requires a newer version.

## Dashboard behavior

Exams & Rubrics includes the remote paper workspace. Teachers can edit/import
objective question JSON, prepare a saved paper, select roster students, generate
and download personalized PDFs, and upload a completed JPEG for local Pi grading.
Submission Studio's upload action now sends the JPEG through the same Pi pipeline;
it is no longer a preview-only action. Camera requests include an explicit exam.
Cloud records refresh by Realtime plus a polling fallback and paginate beyond the
first REST response. Online edits use revision checks rather than unconditional
student/submission replacements.

The Pi remains required for new PDF generation and grading. Existing PDFs,
submissions and images remain available through Supabase when it is disconnected.
Remote requests include queue, polling and network time; their browser wait is
not a measurement of the local OMR processing-time requirement.

## Configuration and deployment

Keep the existing Supabase public URL, publishable/anon key and bucket. On the Pi:

```dotenv
SYNC_ENABLED=true
CLOUD_BRIDGE_ENABLED=true
SCANNER_ID=cap-scanner
SYNC_INTERVAL_S=30
CLOUD_BRIDGE_INTERVAL_S=5
```

The frontend defaults to `cap-scanner`; set `VITE_SCANNER_ID` if changing it.
`VITE_EDGE_URL` remains optional for direct network access. CORS defaults permit
the production Vercel dashboard and local Vite origins; additional origins can be
configured through the JSON-array `CORS_ORIGINS` setting.

`edge/install-cloud-sync.sh` installs a prepared source/layout archive on the Pi,
backs up code/configuration and SQLite, preserves GPIO libraries with
`uv sync --locked --inexact --no-dev`, and restarts `cap-edge.service`. The original
schema version remains 2; sync, export and request bookkeeping are additive tables.
The initial attempt stopped safely in preflight because building optional lgpio
needed SWIG. The corrected installer reuses the existing working lgpio/spidev
libraries and checks their imports without rebuilding them.

Production installation succeeded with backup:
`edge/data/backups/cloud-sync-20261116-215954/`. An independent pre-deployment
SQLite backup confirmed exact preservation of both original reports and all 18
original JPEGs. SQLite integrity is `ok` and `user_version` remains 2. The main Pi
reports synchronization enabled, zero pending items and zero conflicts after its
first cycle. The staged integration service was stopped during the installation.

## Software verification

- Full edge suite: 203 tests passed, including the restored-database replay guard.
  The focused relay suite passes six tests, including explicit opt-in for cloud request execution.
- Frontend: five progress tests pass, including incomplete packets and approved-revision handling; TypeScript/Vite production build passes.
- Real Supabase JSON upload/download/list succeeded.
- A staged copy of the original Pi DB pushed 12 records and 18 images, then reported
  zero pending records and zero conflicts.
- A real browser requested a personalized PDF through Supabase. The Pi generated a
  two-page A4 PDF, stored it in the cloud and returned a download. Both rendered
  pages were inspected for name, school ID, metadata, QR, markers and page numbers.
- On the deployed main service, JPEGs rasterized from that exact cloud PDF were
  filled programmatically and uploaded through the browser relay. Page one stayed
  pending with no final submission; page two finalized the correct student at
  8/8. Supabase contains the approved grading revision and submission images.
  Main sync status returned zero pending items and zero conflicts afterwards.
  Attempt UUID: `4cf63352a5ef4e498734bf186880b428`.
- On the public Vercel dashboard, a teacher correction changed that virtual attempt
  to 7/8. The main Pi pulled the selected teacher revision and its reason. A second
  teacher correction restored 8/8; automated and both teacher revisions are retained.
- Public deployment loaded Supabase data, showed the connected Pi and saved cloud
  PDF, and displayed both submission pages. Browser console: zero errors/warnings.
- Pi service remained lightweight (approximately 137 MiB RSS in the observed idle
  check); its LCD stayed ready. Camera availability remains false and is independent
  of PDF preparation or uploaded-image grading.

Ignored artifacts are in `output/cloud-sync/`. These are software integration
checks using clearly labeled generated exams; no physical camera accuracy or
trained AI accuracy is claimed.

## Remaining technical work outside this sync release

Heavy handwriting/rubric scoring still needs verified Colab exports, deployed
Hugging Face models and the complete written-answer inference handoff. The older
general rubric/version editor also needs its exam template/question definitions
and regrade request format reconciled with the Pi/backend contracts; use the
personalized paper workspace for the verified objective-paper flow. Remote live
video/calibration access needs a direct reachable HTTPS endpoint if required.
Physical calibration, real-paper accuracy and timing evidence follow these
technical integrations; they are not certified by cloud connectivity.

## Objective answer-key corrections

Open **Correct answer key** in either paper workspace, change the expected
answers, and enter a reason. The scanner creates a new immutable paper version
and recalculates completed automated grades from their original detected marks.
It retains teacher revisions, review flags, capture reports, and image bytes.
Regrading creates no new submission. Download fresh PDFs from the current
version before accepting further scans. Collected pages from superseded copies
remain visible, and old cloud PDFs stay available in the paper history.

The local endpoint is `POST /papers/local/{exam_id}/answer-key`. The online
workspace uses the `change_paper_key` relay operation. The Pi is the writer for
both paths. Deploy the edge release before publishing the dashboard build.
