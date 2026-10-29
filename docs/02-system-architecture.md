# System Architecture & Data Flow (`02-system-architecture.md`)

> Edge capture, quality checks, indicators, local CV/OMR, and SQLite persistence are implemented. Successful grades, exam/key snapshots, student IDs, and JPEGs survive restarts and reboot. See [local OMR](14-local-omr.md) and [offline persistence](15-local-persistence.md) for current contracts and measured limits. Cloud sync, heavy AI, and dashboards remain later milestones; physical-camera calibration remains deferred.

> [Student rosters and progress](17-student-foundation.md) are implemented locally
> through schema v2 and API/print workflows. Legacy free-text IDs remain preserved
> alongside nullable canonical references. Milestones 8, 10 and 11 add Supabase
> synchronization and the full local/online dashboard tools.

---

## 1. Architectural Overview

`cap-ai-scanner` uses an **Edge-First Hybrid Architecture** engineered specifically to deliver **instant sub-second local grading ($\le 1.0\text{s}$)** on objective exams, guarantee **100% offline demo resilience**, and seamlessly sync to cloud services without requiring a bulky local runtime laptop.

```mermaid
sequenceDiagram
    autonumber
    actor Teacher as Teacher / Evaluator
    participant LocalUI as Local Edge Dashboard (Pi :8001)
    participant Edge as Raspberry Pi Edge Node
    participant LocalDB as Local SQLite (Pi Disk)
    participant SupaStorage as Supabase Storage ('exam-scans')
    participant AIService as Hugging Face Spaces (Heavy AI)
    participant SupaDB as Supabase Database (PostgreSQL)
    participant OnlineUI as Online Teacher Dashboard (Vercel)

    Teacher->>LocalUI: Inspects live camera stream (/preview) & aligns sheet
    LocalUI->>Edge: GET /preview (640x480 low-latency JPEG)
    Teacher->>LocalUI: Clicks "Scan & Grade" (or presses hardware button)
    LocalUI->>Edge: POST /grade (template_id, answer_key)
    Note over Edge: 1. Energizes BCM12 Scan Box Lighting (TIP122)<br/>2. Captures full 2592x1944 still & de-energizes BCM12<br/>3. Measures Laplacian focus & 3x3 lighting<br/>4. Detects ArUco corners 0, 1, 2, 3
    Note over Edge: 5. Optional measured undistortion & Homography Warp<br/>6. Slice Question ROIs<br/>7. Local OMR Bubble Scoring<br/>8. Draw Visual Annotations
    Edge->>LocalDB: Atomically save exam, submission, scores & JPEGs
    LocalDB-->>Edge: Commit succeeds
    Note over Edge: Updates ST7789 on-device display (visual banner & local score) and beeps Buzzer (BCM23)
    LocalDB-->>LocalUI: Display Local Scored Result & Overlays (< 1.0s)

    opt If Exam Contains Handwritten Short-Answer or Essay Questions
        Edge->>AIService: POST /score-heavy (handwriting crops, exam_id)
        Note over AIService: 1. TrOCR on Handwritten ROIs<br/>2. DeBERTa-v3 + RapidFuzz Rubric Scoring<br/>3. Generate Student Feedback
        AIService-->>Edge: Return OCR Text, Essay Scores & Feedback
        Edge->>LocalDB: Update Submission with Essay Scores & Feedback
    end

    opt When Online (Sync Enabled)
        OnlineUI->>SupaDB: Roster edits, assignments & reviewed corrections (planned)
        SupaDB-->>Edge: Pull roster, assignments, grading metadata & revisions
        Edge->>SupaDB: Push local edits; surface conflicts for teacher resolution
        Edge->>SupaStorage: Upload raw.jpg, warped.jpg, & annotated.jpg
        Edge->>SupaDB: Upsert Submission & Question Results
        SupaDB-->>OnlineUI: Realtime Subscription pushes to Teacher Dashboard
        OnlineUI-->>Teacher: Live updates class distribution & topic mastery (< 5.0s)
    end
```

---

## 2. Component Tier Breakdown

### Tier 1: Raspberry Pi Edge Node (`edge/`)
- **Hardware:** Raspberry Pi 3B / 3B+ / Zero 2 W + 5MP OV5647 Camera Module mounted on a 30 cm stand + BCM23 buzzer driver + BCM12 scan box lighting switch + 1.54" SPI ST7789 display (replaces discrete LEDs). Detailed schematics in [Hardware Peripherals (18-hardware-peripherals.md)](18-hardware-peripherals.md).
- **Edge-First CV Pipeline (OpenCV):**
  - Camera lens undistortion using calibrated intrinsic parameters ($K, D$).
  - 4-corner ArUco homography warp to normalized 200 DPI A4 canvas ($1654 \times 2339$).
  - Deterministic ROI slicing for objective bubbles, short-answer boxes, and essay sections.
  - Visual overlay annotation: draws color-coded bounding boxes (green = correct, red = incorrect, amber = partial) and score pills directly on the warped image using OpenCV.
- **Local AI / Edge OMR Engine:**
  - Evaluates MCQ and True/False questions in $< 200\text{ ms}$ via adaptive thresholding, contour extraction, and fill-ratio density checking.
- **Local Persistence Layer (Offline Storage):**
  - Stores exam/key snapshots, submissions, per-question results and JPEG BLOBs atomically in **`edge/data/scanner_local.db`**, using WAL and FULL synchronization.
  - Provides paginated local history, persistent image URLs, manual student IDs, disk-reserve checks and pending-sync metadata without internet. Heavy AI and graphical dashboards remain separate milestones.
- **Cloud Sync Agent:**
  - Planned background worker synchronizes submissions/images and bidirectional student, membership, assignment and grading/link changes. Stable IDs and revisions prevent duplicate deliveries; conflicts need teacher resolution.
- **Local Edge Dashboard:**
  - Served directly from `http://<pi-ip>:8001/` for fast camera alignment (`/preview`), instant sensor pre-checks, and immediate locally scored results.
  - Planned roster/CSV import, multiple teaching groups, QR/manual identification,
    unassigned review, score corrections and student progress. Offline reports use
    known local metadata with explicit freshness/coverage status.

### Tier 2: Cloud Persistence & Storage (Supabase BaaS)
- **Zero-Friction Access:** Configured with **no user authentication** and **no Row-Level Security (RLS)**. The public `anon` key allows direct reading, writing, and real-time event subscriptions from both the edge node and web dashboard.
- **PostgreSQL Database:** Hosts relational tables for synced `exams`, `questions`, `submissions`, `submission_answers`, and `calibration_logs`.
- **Supabase Storage Bucket (`exam-scans`):** Public S3-compatible bucket organized into:
  - `/raw/` — High-resolution 5MP captures.
  - `/warped/` — Aligned 200 DPI A4 sheets ($1654 \times 2339$).
  - `/crops/` — Individual cropped question answer boxes.
  - `/annotated/` — Sheets overlaid with color-coded bounding boxes and confidence pills.

### Tier 3: Cloud Heavy AI Microservice (Hugging Face Spaces)
- **Deployment:** Packaged as a Docker container running FastAPI on **Hugging Face Spaces**, providing a persistent, public HTTPS API endpoint (`https://<space-name>.hf.space/api`).
- **Heavy Neural Inference:** Only called when an exam includes handwritten text or essays:
  - **TrOCR-small** (`onnxruntime` / `optimum`) for English handwriting OCR.
  - **DeBERTa-v3 / SBERT** + **RapidFuzz** for semantic rubric scoring and constructive student feedback generation.
- **Offline Training Platform (Google Colab):** All deep learning models are trained and fine-tuned offline in Google Colab (using free T4 GPUs) and exported to ONNX format before deployment to Hugging Face Spaces.

### Tier 4: Online Teacher Web Dashboard (Vercel)
- **Deployment:** React 18 + Vite + Tailwind CSS + `shadcn/ui` hosted globally on **Vercel**.
- **Teacher Workspace:**
  - **Class Performance Analytics:** Score histograms, question difficulty indices (% correct), and rubric concept mastery radar charts.
  - **Exam & Rubric Manager:** Upload exam templates, visually configure MCQ/TF keys, write essay rubrics, and dynamically re-grade submissions.
  - **Live Submission Viewer:** Zoomable vector bounding box inspection, student feedback breakdown, and CSV/PDF export.
  - **Sensor Calibration Hub:** Interactive charts verifying the 4 measurable capstone design requirements.
  - **Students & Progress:** Names/school IDs/optional emails, CSV preview/import,
    group memberships, assigned exams, individual history, teacher review and
    reports. Local/online summaries share the [agreed calculations](16-students-and-progress.md#5-progress-and-grading-policy).

---

## 3. Processing Pipeline Stages & Latency Budgets

### 3.1 Local Objective Exam Flow (Offline-First, Sub-Second)
For exams containing Multiple Choice, True/False, and matching questions:

| Stage | Execution Location | Target Time | Description |
| :--- | :--- | :--- | :--- |
| **1. Edge Acquisition & Pre-Check** | Raspberry Pi | $\le 400\text{ ms}$ | 5MP capture, Laplacian focus check, ArUco corner check, LED pulse trigger. |
| **2. Homography Warp & ROI Slicing** | Raspberry Pi (OpenCV) | $\le 180\text{ ms}$ | Lens undistortion, 4-corner perspective warp to $1654 \times 2339$, slice question ROIs. |
| **3. Local OMR Bubble Scoring** | Raspberry Pi (OpenCV/NumPy) | $\le 120\text{ ms}$ | Adaptive thresholding, contour extraction, fill-ratio density check. |
| **4. Visual Annotation & Local Save** | Raspberry Pi (OpenCV + SQLite) | $\le 150\text{ ms}$ | Draw bounding boxes, write row to `scanner_local.db`, save annotated JPEG. |
| **Total Local Response Time** | **Raspberry Pi On-Device** | **$\approx 850\text{ ms}$ ($\le 1.0\text{ s}$)** | **Instant local grading at the edge!** |

### 3.2 Full Hybrid Cloud Flow (With Heavy Handwritten & Essay AI)
When an exam includes handwritten short-answer or multi-line essay questions:

| Stage | Execution Location | Target Time | Description |
| :--- | :--- | :--- | :--- |
| **1. Local Edge Processing & OMR** | Raspberry Pi | $\le 850\text{ ms}$ | Capture, warp, slice, score MCQ bubbles, and draw local overlays. |
| **2. Handwriting Crops Upload** | Pi $\rightarrow$ Hugging Face Spaces | $\le 450\text{ ms}$ | Send cropped handwriting boxes to cloud microservice. |
| **3. Handwriting OCR (`TrOCR`)** | Hugging Face Spaces | $\le 1400\text{ ms}$ | Accelerated ONNX `TrOCR-small` batch inference on short answers and essay lines. |
| **4. Essay Scoring (`DeBERTa-v3`)** | Hugging Face Spaces | $\le 450\text{ ms}$ | Semantic rubric similarity + `RapidFuzz` keyword coverage + feedback generator. |
| **5. Cloud Sync & Save** | Pi / HF $\rightarrow$ Supabase | $\le 500\text{ ms}$ | Sync complete submission record and images to Supabase Postgres & Storage Bucket. |
| **6. Realtime Dashboard Render** | Supabase $\rightarrow$ Vercel | $\le 150\text{ ms}$ | Online Teacher Dashboard updates analytics and displays complete graded sheet. |
| **Total End-to-End Latency** | **Full Hybrid Ecosystem** | **$\approx 3.80\text{ s}$ ($\le 5.0\text{ s}$)** | **Target budget; full hybrid latency remains unverified.** |

---

## 4. REST API Contracts

### 4.1 Raspberry Pi Edge API (`http://<pi-ip>:8001`)

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/` | Serves the **Local Edge Dashboard** (preview, diagnostics, and locally scored overlays). |
| `GET` | `/health` | Returns hardware status, camera mode (physical vs mock), CPU temperature, and RAM usage. |
| `GET` | `/preview` | Returns an unchecked $640 \times 480$ JPEG stream for real-time camera alignment. |
| `POST` | `/capture` | Implemented: quality-gated original JPEG; no grading or SQLite write. |
| `POST` | `/quality` | Runs full-frame quality checks without transferring image bytes; returns JSON metrics. |
| `GET` | `/templates` | Implemented: versioned A4 and legacy demo layouts. |
| `POST` | `/grade` | Implemented: fresh capture, quality, local CV/OMR, atomic SQLite save, then success feedback. |
| `GET` | `/grade/latest` | Implemented: most recent durable local grading report, including after reboot. |
| `GET` | `/grade/{capture_id}/images/{name}` | Implemented: persisted raw/warped/annotated/cropped JPEG for any saved scan. |
| `GET` | `/submissions/local` | Implemented: paginated SQLite history with optional exam filter. |
| `GET` | `/submissions/local/{id}` | Implemented: stored result and stage timings. |
| `GET/POST` | `/exams/local` | Implemented: list/save immutable exams with layout and answer-key snapshots. |
| `GET` | `/exams/local/{id}` | Implemented: saved exam details. |
| `POST` | `/sync` | Triggers background synchronization of unsynced local records to Supabase. |

`/` and `/sync` above are planned interfaces. They are not
implemented in Milestone 7. `/preview` returns a single JPEG per request, not an
MJPEG stream. Latency tables and the persistence/cloud parts of the sequence are
design targets; implemented measurements are in [the OMR guide](14-local-omr.md).

### 4.2 Hugging Face Spaces Heavy AI API (`https://<space-name>.hf.space/api`)

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Verifies microservice health and loaded ONNX models (`TrOCR`, `DeBERTa-v3`). |
| `POST` | `/api/score-heavy` | Accepts handwriting/essay image crops and rubric config; returns OCR transcriptions, scores, and feedback. |
| `POST` | `/api/regrade` | Accepts `{ "exam_id": 1 }`, re-evaluates submissions against an updated answer key or rubric. |

---

## 5. Local & Cloud Database Schemas

### 5.1 Local SQLite Schema on Raspberry Pi (`scanner_local.db`)

The original capture tables remain in `edge/edge_node/local_store.py`; the
additive schema-v2 migration is in `edge/edge_node/student_schema.py`:

- `local_exams`: immutable title, template/layout JSON, answer-key JSON and creation time.
- `local_submissions`: monotonic sequence, stable capture ID, exam/student references,
  camera provenance, objective score, review flag, pending-sync state and result JSON.
- `local_question_results`: per-question status/points and full measured answer details.
- `local_images`: named JPEG BLOBs with SHA-256, linked to the submission.

Foreign keys, WAL and FULL synchronization support atomic publication of complete
results and images. The [persistence guide](15-local-persistence.md) documents
pagination, timing fields, backup, recovery and verification. Earlier filesystem-path
schema sketches have been replaced by this implementation. Cloud tables remain a
separate Milestone 8 design.

### 5.2 Supabase Cloud Schema (PostgreSQL — Public / No RLS)

The cloud schema remains planned. It must mirror the roster, membership,
assignment, logical-assessment/version and grading-history relationships in
[the shared schema specification](16-students-and-progress.md#2-matching-sqlite-and-supabase-data-models),
alongside submissions, answers, calibration logs and image storage references.
Use the same stable IDs locally/cloud-side and indexed foreign keys. Preserve
the existing public/no-login/no-RLS application-table requirement.

### 5.3 Implemented student foundation (Milestone 7.5)

SQLite schema v2 adds canonical students,
classes, subjects, enrollments, assessments, assignments and grading/link history.
The existing immutable `local_exams` rows remain exam versions under logical
assessments; public exam/capture IDs and original reports/JPEGs remain unchanged.
Student references are nullable so legacy/unidentified scans can be retained and
linked through teacher review. No names/emails are inferred during migration.

Progress selects one latest final attempt per logical exam, then its approved
grading revision. Use points weighting and missing zeros after deadline/closure.
Class changes do not rewrite assignment audiences; pending work and unavailable
local history must not become false missing zeros. Exact fields, planned
interfaces, migration steps and acceptance scenarios are in the student spec.
The [implementation record](17-student-foundation.md) lists callable APIs and
verified limits.

---

## 6. Offline-First Operation & Exhibition Topologies

1. **Standalone Offline Mode (Exhibition Hall Zero-Wi-Fi Fallback):**
   - The Raspberry Pi requires **no internet access**.
   - The operator connects a phone, tablet, or monitor to the Pi's local network (`http://192.168.x.x:8001/` or `http://cap-scanner.local:8001/`).
   - The Pi captures, warps, grades MCQ/TF sheets locally, draws visual bounding boxes, and persists everything in `scanner_local.db` in $< 1.0\text{ second}$.
2. **Online Cloud Sync Mode:**
   - The Pi connects to available Wi-Fi (school internet or phone hotspot).
   - Once grading completes, the sync agent pushes records to Supabase.
   - The teacher opens `cap-ai-scanner.vercel.app` on any device to view class analytics and live submissions.
