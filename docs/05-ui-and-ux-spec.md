# User Interface & Experience Specification (`05-ui-and-ux-spec.md`)

> Target UI specification: the local camera test/calibration workspace is implemented
> at `/` and `/calibration`; see [USB camera setup](19-usb-camera-and-calibration.md).
> The full teaching dashboards remain planned. The current Pi
> APIs and schema-v2 student persistence are documented in [Milestone 7.5](17-student-foundation.md).
> [Students and Progress](16-students-and-progress.md) defines the agreed roster,
> identification, import, assignment and reporting behavior for both dashboards.

## 1. Dual Dashboard Philosophy

To simultaneously satisfy **instant physical preview latency and sub-second local OMR grading** at the edge, alongside **rich pedagogical analytics** in the cloud without tethering a bulky laptop to the scanner, `cap-ai-scanner` splits its user experience into two distinct interfaces:

```mermaid
flowchart TD
    subgraph LocalEdge["1. Local Edge Dashboard (Raspberry Pi :8001)"]
        Preview["Live Camera Alignment (/preview)"]
        Sensors["Instant Sensor Pre-Checks (Sharpness & ArUco)"]
        LocalGrade["Local OMR Engine & OpenCV Bounding Box Overlay"]
        LocalStore[("Local SQLite / JSON 'scanner_local.db'")]
        Preview --> Sensors --> LocalGrade --> LocalStore
    end

    subgraph OnlineCloud["2. Online Teacher Dashboard (Hosted on Vercel)"]
        Analytics["Class & Student Performance Analytics"]
        Students["Students, CSV Imports & Individual Progress"]
        ExamMgmt["Exam Template & Rubric Builder (Upload & Keys)"]
        SubmissionViewer["Annotated Bounding Box Viewer & Student Feedback"]
        CalibrationHub["Sensor Calibration & AI Accuracy Proof Hub"]
    end

    LocalStore -. "When Online: Auto-Sync Scans & Scores" .-> SupaStorage[("Supabase Storage")] & SupaDB[("Supabase DB")]
    SupaDB -. "Roster / Assignments / Reviewed Results" .-> LocalStore
    LocalEdge -. "If Essay/Handwriting: Query Heavy AI" .-> HF[("Hugging Face Spaces AI")]
    HF -. "Sync Essay Scores" .-> SupaDB
    SupaDB --> OnlineCloud
```

---

## 2. Part A: Online Teacher Web Dashboard (Hosted on Vercel)

The **Online Teacher Dashboard** (`frontend/`) is built with **React 18 + TypeScript + Vite + Tailwind CSS + `shadcn/ui` + Recharts + `@supabase/supabase-js`**. It is deployed on Vercel and accessible anywhere from a teacher's laptop, tablet, or phone.

### 2.1 Core Views Overview

The dashboard provides a top telemetry bar and **5 primary workspaces**:

1. **Class Analytics Hub** — Deep student performance metrics, difficulty distributions, and topic mastery.
2. **Students & Progress** — Roster management, CSV imports, teaching groups, student profiles and cross-exam history.
3. **Exam & Rubric Manager** — Upload exams, set keys/rubrics, assign cohorts and manage deadlines/closure.
4. **Live Grading & Submission Studio** — Annotated exam viewer, QR/manual identification, unassigned queue and grading review.
5. **Sensor Calibration & AI Accuracy Hub** — Interactive calibration curves and $\ge 85\%$ model accuracy evidence.

---

### 2.2 View 1: Class & Student Performance Analytics (Teacher Hub)

Designed specifically to empower teachers with actionable diagnostic insights into classroom performance:

#### A. Class Summary & Grade Distribution Strip
- **Key Metrics Row:** Class Mean Score, Median Score, Pass Rate (%), Highest/Lowest Scores, and Standard Deviation.
- **Score Distribution Histogram:** Bar chart plotting student counts across grade bands (`A: 90-100%`, `B: 80-89%`, `C: 70-79%`, `D: 60-69%`, `F: <60%`).

#### B. Question Difficulty & Discrimination Analysis
- **Difficulty Index Chart:** Horizontal bar chart displaying the percentage of students answering each question correctly ($P = \frac{R}{N}$):
  - **Green ($P \ge 75\%$):** Easy / Well-mastered questions.
  - **Amber ($40\% \le P < 75\%$):** Moderate difficulty / Ideal discrimination.
  - **Red ($P < 40\%$):** Difficult / Class-wide struggle area.
- **Misconception & Distractor Breakdown:** For objective questions, shows which incorrect options were chosen most frequently (e.g., *"45% of students picked Option C instead of B on Question 3"*).

#### C. Rubric Criteria & Concept Mastery Radar
- **Concept Mastery Radar / Progress Bars:** Tracks student comprehension of specific learning objectives across short-answer and essay questions:
  - e.g., *"Photoreceptor Signal Transduction: 88% Mastery"*
  - e.g., *"Hyperpolarization & Calcium Channel Closure: 42% Mastery (Action Needed)"*
- Generates a **Class Recommendations Summary** highlighting topics that require review before the next exam.

#### D. Student Roster Table & Report Export
- **Searchable Roster:** Columns for `Student ID`, `Student Name`, `Total Score`, `Percentage`, `Letter Grade`, `Scan Latency`, and `Status`.
- **Student Drill-Down:** Clicking the student opens their cross-exam profile; clicking a score opens that exam's attempts, annotated images, transcriptions and feedback. Show final, pending, missing and unassigned states explicitly; provisional scores are not complete-exam grades.
- **1-Click Export:** `[Export Grades to CSV]` and `[Print Complete Class Diagnostic Report (PDF)]`.

Class and individual summaries use the same policy: one latest final attempt per
logical exam, its approved grading revision, and points weighting. Missing assigned
exams count as zero after deadline/closure. Pending submitted work and incomplete
local downloads are separate states. Show the counted cohort and pending/missing
counts with every aggregate; see [the calculation rules](16-students-and-progress.md#5-progress-and-grading-policy).

---

### 2.3 View 2: Students & Individual Progress

- **Roster:** Search school ID/name, filter active/archived students and groups,
  add/edit/archive profiles. School ID and name are required; email is optional.
  A stable internal UUID retains history when a name or school ID is corrected.
- **CSV Import:** Download a template, choose target groups, upload CSV, review
  additions/updates/errors and confirm the validated batch. Preserve leading-zero
  IDs and existing emails when cells are blank. Updates match school IDs; do not
  merge by name/email. Other group memberships and historical grades survive.
- **Classes & Subjects:** Manage both, allow multiple student memberships, and
  retain historical membership/assignment context. Archive preserves past results.
- **Student Profile:** Contact details, groups, exam/attempt timeline, subject/date
  filters, percentage trends, weighted totals, completion/missing/pending counts,
  class comparisons, question/topic breakdowns and links to feedback/annotated work.
- **Review & Corrections:** Resolve unidentified work and uncertain answers.
  Individual score/feedback corrections require a reason and retain the original
  automated result plus revision history. Earlier attempts remain inspectable.
- **Reports:** Export individual and filtered class CSV/PDF reports with score
  scope, pending/missing counts and data freshness. Topic views require supplied
  topic/rubric labels; unavailable information is not estimated or invented.
- **Sync Conflicts:** Compare offline/online versions and choose a teacher-reviewed
  resolution. Do not silently use the newest device timestamp.

The same core tools belong in the local dashboard, using locally available data.

### 2.4 View 3: Exam & Rubric Management (Upload & Key Editor)

Allows educators to quickly deploy new exams and test keys without touching any backend code:

#### A. Exam Template Creation & Upload
- **Exam Details:** Form fields for Exam Title, Subject, Grade Level, and Total Points.
- **Assignment:** Choose groups or students, snapshot the audience, set a due time
  and optionally close the exam manually. Overlapping groups create one student
  expectation. Later transfers/imports do not create retroactive missing exams.
- **Identity Printing:** Generate student-specific PDFs with QR identity and
  readable name/school ID. QR contains the internal UUID only; exam selection is
  explicit. Old templates remain usable through manual identification.
- **Template Layout Uploader:** Drag-and-drop an A4 exam template PDF or layout JSON defining the ArUco marker coordinates and question bounding boxes.

#### B. Visual Objective Answer Key Builder
- **Interactive Question Grid:**
  - **Multiple Choice (Questions 1–5):** Clickable `[A] [B] [C] [D]` button toggles to select the correct answer option, with point weight assignment.
  - **True/False & Matching (Questions 6–10):** Clickable `[T] [F]` toggles and matching target selectors.

#### C. Short-Answer & Essay Rubric Builder
- **Model Reference Answer Textbox:** The teacher enters the ideal model response ($T_{\text{ref}}$).
- **Required Rubric Concept Phrases:** Add or remove critical keywords/concepts with fuzzy matching tolerance (powered by `RapidFuzz` $\ge 85$ ratio).
- **Scoring Weights Slider:** Adjust the balance between semantic comprehension ($w_{\text{sem}}$) and keyword coverage ($w_{\text{kw}}$):
  $$\text{Default: } w_{\text{sem}} = 60\%, \quad w_{\text{kw}} = 40\%$$
- **Feedback Templates:** Configure custom suggestions for students missing specific concepts.

#### D. Dynamic Live Re-grading
- **`[Save & Re-Grade All Submissions]` Button:** Create an immutable key/rubric version and new grading revisions. Objective regrading uses the local OMR path; only handwriting/essay inference requires the heavy AI service. Show pending AI work when offline, while teacher review/corrections remain available locally. Updates must visibly change scores and feedback.
- Keep logical exams separate from immutable key/rubric versions. Regrading appends
  a grading revision to the same captured attempt; it must not add another exam
  to a student's average. Preserve the original results and teacher correction reasons.

---

### 2.5 View 4: Live Scanner & Submission Inspection Studio

#### Left Column: Interactive Annotated Sheet Canvas
- **Action Bar:**
  - Choose the exam and optionally a roster student for manual identification.
    Show resolved QR identity before confirming a conflicting manual choice.
  - Primary: `[Scan from Raspberry Pi]` (dispatches IoT capture).
  - Secondary: `[Upload Exam Image]` (direct disk upload fallback via `react-dropzone`).
  - Canvas Modes: `[Raw 5MP Frame]` | `[Warped A4 Sheet]` | `[AI Bounding Box Overlay]`.
- **Zoomable Vector Canvas (`react-zoom-pan-pinch`):**
  - High-resolution aligned canvas ($1654 \times 2339$).
  - Color-coded bounding boxes:
    - **Green (`#10B981`):** Full credit (e.g., `Q1: B [Correct - 99.4%]`).
    - **Amber (`#F59E0B`):** Partial credit on essay (e.g., `Q14: 3.0 / 4.0 pts`).
    - **Red (`#EF4444`):** Incorrect answer, showing student mark vs correct key.
  - Clicking any bounding box smoothly scrolls the Right Column to that question's AI inspection card.

#### Right Column: Telemetry Strip & Question Breakdown
- **Telemetry Badges:** End-to-end Response Time (e.g. `4.12s / 5.00s Target`), AI Confidence (`93.4%`), Sharpness (`168.4`), and Lighting Uniformity (`94.2%`).
- **Score Card:** QR/manual student identity with profile link, or an unassigned
  badge; total points, grading scope, final/pending/review status and valid percentage.
- **Detailed Question Cards:**
  - OMR Cards: Cropped bubble image, detected choice, and model confidence.
  - Handwriting Cards: Cropped handwriting crop beside the TrOCR transcription, matched concept pills (green), missing concept pills (red), and generated constructive feedback paragraph.

An unreadable/missing/unknown QR preserves the accepted scan and grade in the
unassigned queue when manual selection does not resolve it. Teachers link/correct
identity through a recorded action. Identity uncertainty is distinct from image
quality failure and does not discard an otherwise saved scan.

---

### 2.6 View 5: Sensor Calibration & AI Accuracy Proof (Judges' Hub)

1. **Sensor Calibration Sub-Tab:**
   - Interactive plot of **Laplacian Variance vs. Stand Distance ($15\text{–}45\text{ cm}$)** proving optimal focus at $30\text{ cm}$.
   - Checkerboard Intrinsic Matrix $K, D$ with Reprojection Error curve ($< 0.35\text{ px}$).
   - 16-zone surface luminance heatmap demonstrating $<10\%$ lighting variation.
2. **AI Model Accuracy ($\ge 80\%$) Sub-Tab:**
   - Training datasets summary table (IAM, EMNIST, ASAP-SAS).
   - High-resolution Confusion Matrices for OMR ($\ge 98\%$), TrOCR ($\ge 88\%$), and DeBERTa essay grading ($\ge 86\%$), directly verifying the Capstone Rubric requirement.

---

## 3. Part B: Local Edge Dashboard (Served by Raspberry Pi)

The **Local Edge Dashboard** is a high-speed, lightweight web interface served directly by the Raspberry Pi at `http://<pi-ip>:8001/` (or via mDNS `http://cap-scanner.local:8001/`).

```mermaid
flowchart LR
    StandCam["OV5647 5MP Camera"] --> PiStream["FastAPI /preview Stream"]
    PiStream --> LocalUI["Local Edge Dashboard\n(Browser on Phone/Tablet/LAN)"]
    LocalUI --> Operator["Operator aligns paper & presses Scan"]
    Operator --> Trigger["Trigger 5MP Capture + Local OMR"]
    Trigger --> LocalDB[("Save to scanner_local.db")]
    LocalDB --> InstantResult["Render Bounding Box Overlay (< 1.0s)"]
    LocalDB -. "Sync when Online" .-> SupaPush["Upload to Supabase Storage & DB"]
```

### 3.1 Responsibilities & Features
- **Ultra-Low Latency:** Optimized to load instantly on any device connected to the local Wi-Fi network without external cloud round-trips.
- **Live Alignment Stream (`/preview/stream`; `/preview` snapshot):** The USB camera shares one MJPEG stream with an aspect-preserving preview (640×360 for the current 1920×1080 mode). A physically quarter-turned camera defaults to a 90° portrait display. The viewer, A4 framing guide, calibration evidence and lighting grid follow the saved orientation. Preserve native JPEGs and sensor calibration coordinates; ArUco homography produces upright A4 grading output. See [portrait mounting](21-portrait-camera-mount.md).
- **Real-Time Quality Diagnostics Strip:**
  - **Optical Sharpness Meter:** Live Laplacian focus variance score with green/red status badge ($\ge 120$ threshold).
  - **Fiducial Indicators:** 4 indicator pills for ArUco corners `[0] [1] [2] [3]`, lighting up green as soon as each corner is clearly visible in the frame.
  - **Lighting Uniformity Preview:** 3x3 grid brightness uniformity check warning against harsh room shadows.
- **1-Click "Scan & Grade" Button:**
  - Triggers full $2592 \times 1944$ capture and durable grading (`POST /grade`).
  - Activates physical hardware indicators: one 250 ms green pulse on BCM24 for valid captures, or one 250 ms red pulse on BCM25 for rejected captures, with synchronized buzzer support.
  - Executes local homography warp, ROI slicing, and deterministic bubble grading in $< 800\text{ ms}$.
  - Saves the graded submission and generated OpenCV annotated JPEG into the local SQLite database (`scanner_local.db`).
- **Instant Local Result Viewer:**
  - Immediately displays the warped A4 sheet overlaid with green/red bounding boxes, total score badge, and per-question bubble status in **$< 1.0\text{ second}$**.
- **Offline Mode Toggle & Cloud Sync Status:**
  - **Offline Mode Switch:** Allows the operator to force 100% offline grading during demos or unreliable Wi-Fi.
  - **Sync Badge:** Shows current cloud sync status (e.g., `[✓ Synced]` or `[3 Scans Queued for Sync]`), with a manual `[Sync Now]` button.
- **Hardware Telemetry Strip:** Displays Pi CPU temperature, RAM usage, storage space, and camera mode (Physical OV5647 vs. Mock Demo Mode).

### 3.2 Students and Progress Offline

Provide the same core roster/profile/archive, CSV preview/import, class/subject
membership, assignment, QR-printing/manual-identification, unassigned-review,
teacher-correction and student-progress tools specified for the online workspace.
Bundle scripts, styles and required assets so these flows need no internet.

Use SQLite records and cached images. Show the last successful sync, queued edits,
conflicts and incomplete history coverage; cloud-only images may be unavailable
offline. Compute the same latest-final/points-weighted/missing-zero policy over a
complete known metadata snapshot. Unknown or partially downloaded data is not a
zero. Local edits survive restart and synchronize later with teacher-resolved
conflicts. The student page and CSV/PDF reports identify their data freshness.

The schema-v2/APIs/QR foundation is implemented in Milestone 7.5. Sync remains
Milestone 8; these full dashboard flows remain Milestones 10 and 11. Keep the measured 1.21 s first-scan timing miss visible in
telemetry; sub-second UI/scan timing remains a target pending integration.
