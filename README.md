# Smart AI Exam & Homework Scoring System (`cap-ai-scanner`)

> **Grade 12 Semester 1 Capstone Project (2026–2027)**  
> **Challenge Title:** Information Technology and Artificial Intelligence (AI) Applications  
> **Theme:** Communication, Sensing, Information, Informatics  
> **Pathway:** B — Educational Environment (*Automated Homework & Exam Grading with Student Feedback*)  
> **Grand Challenge Addressed:** Improve the Scientific and Technological Environment in Egypt

---

## USB camera and local calibration

USB webcams are now the default camera source. Run `make edge-usb`, then open
`http://<server-ip>:8001/` (also `/calibration` or `/local-dashboard`) from a device
on the same network. The page provides live alignment, measured quality tests,
saved focus curves, and checkerboard lens calibration. Configure the camera device
and requested resolution in `edge/.env`; actual negotiated dimensions are reported.
See [USB camera setup and calibration](docs/19-usb-camera-and-calibration.md).
For more paper detail, see [portrait camera mounting](docs/21-portrait-camera-mount.md)
and its saved preview orientation control. Portrait display is the USB default;
the A4 guide, calibration views and lighting grid follow the viewing orientation.
Physical USB capture and LAN deployment are verified on the Pi at
`http://192.168.0.144:8001/`. The initial USB acceptance recorded a 1.8-second
capture/quality test; the persistent implementation below replaces that path.
Optical calibration and physical grading accuracy remain pending.
The existing CSI provider remains available with
`CAMERA_BACKEND=rpicam`.

The USB preview now uses a persistent MJPEG stream with motion-gated automatic
capture and a durable background analysis queue. All four printed ArUco corners
must pass before capture; remove each sheet to rearm. Choose a saved exam to grade
automatically, or retain the default quality-analysis mode. See
[live streaming and automatic capture](docs/20-live-stream-and-auto-capture.md)
for operation, resource limits, and the attached webcam's exposure limitation.
The current version passed all 132 tests on the Pi, streamed at about 10 FPS, and
completed a warm full-resolution snapshot/quality test in about 325 ms. Physical
OMR accuracy and grading latency still require validation with a printed exam.

## Implementation Status

Implementation is proceeding through confirmed Raspberry Pi phases before model
inference or hosting. Phase 1 is verified on the Pi and laptop: it adds the
independent `edge/` environment, validated configuration, and a read-only dependency
check. Phase 2 adds a camera capture/preview CLI and timing; physical-camera
acceptance remains pending. Phase 3 adds `/health`, `/preview`, and `/capture`, plus
explicit demo-image mode so development can continue without the camera. The Pi
has been restored after reimaging, and the demo service is verified to start on boot.
Phase 4 adds measured sharpness, corner-marker, and lighting checks, quality
rejection responses, and seven demo cases verified on the laptop and Pi. Physical
camera calibration and grading accuracy remain unverified.
Capture feedback originally used 250 ms green/red pulses on BCM24/25. Milestone 7.8
retires discrete LEDs, migrating visual feedback to the 1.54" SPI ST7789 display and
audio feedback to the TMB12A05 active buzzer on BCM23 (driven via an NPN transistor
circuit), alongside automated BCM12 scan box lighting; see `docs/18-hardware-peripherals.md`.
Phase 5 verifies recovery, process-memory telemetry, bounded busy handling, and
supervised GPIO cleanup. It passed 62 tests, 150 demo captures, concurrent-request
checks, controlled restart/crash recovery, and automatic startup after reboot.
Milestone 6 adds a printable A4 template, optional lens undistortion, local
perspective warp, question crops, deterministic MCQ/true-false grading, and
annotated JPEGs via `POST /grade`. The original capture API remains compatible.
Handwriting/essay crops await cloud AI, and physical-camera accuracy remains
unverified. Milestone 6 verification passed 76 tests on both machines and 30 Pi
demo scans, with **486 ms p95** local processing and **119 MiB** peak service memory.
Milestone 7 adds local SQLite persistence: saved exams/answer keys, student IDs,
per-question scores, and all scan JPEGs survive service restarts and reboot.
History is paginated; green grading feedback follows a successful database commit.
Processing works without internet, and records are marked pending for later cloud sync.
Milestone 7 passed **93 tests** and restart/reboot persistence checks. With durable
saves, repeated-run processing p95 was **751 ms** and peak memory **118 MiB**.
The first cold scan after reboot took **1.21 s**, exceeding the local one-second
target; cold-start performance remains an integration item.

**Milestone 7.5 adds the student foundation:** canonical student profiles, multiple
classes/subjects, CSV preview/import, exam assignments, QR sheets/manual selection,
unassigned review, teacher grading revisions, and individual progress APIs.
Schema v2 preserves the original reports and JPEGs. Full local/online dashboard
tools and Supabase synchronization remain later milestones. Use the Pi's
[`/docs`](http://192.168.0.144:8001/docs) to exercise the new APIs now.

- [Current phase plan](docs/06-roadmap-and-stages.md)
- [Pi setup and verification](docs/08-pi-setup.md)
- [Camera capture and preview](docs/09-pi-camera-capture.md)
- [Edge HTTP service and demo mode](docs/10-edge-service-and-demo-mode.md)
- [Image quality checks and verification](docs/11-edge-image-quality.md)
- [LED/buzzer wiring and acceptance feedback](docs/12-capture-indicators.md)
- [Reliability and recovery evidence](docs/13-edge-reliability.md)
- [Printable template and local OMR](docs/14-local-omr.md)
- [Offline SQLite persistence and history](docs/15-local-persistence.md)
- [Agreed student, roster, and progress specification](docs/16-students-and-progress.md)
- [Student foundation: APIs, printing and verification](docs/17-student-foundation.md)
- [USB camera and local calibration workspace](docs/19-usb-camera-and-calibration.md)
- Run `make help` for commands that are implemented now.

The performance and accuracy figures below are design targets, not measured results.

## 1. Project Overview

`cap-ai-scanner` is an AI-driven edge-first optical scanning and automated assessment system designed to grade multi-format student exams and homework sheets in seconds and generate actionable student feedback.

Operating completely without a local runtime host laptop, the system pairs a portable **Raspberry Pi (3B/3B+/Zero 2 W)** edge scanning rig with a **Hybrid Edge-Cloud Ecosystem**:
1. **Edge-First Node (Raspberry Pi):** A 5MP OV5647 camera mounted on an overhead stand captures high-resolution $2592 \times 1944$ frames. The Pi runs **local lens undistortion, ArUco 4-corner homography warp, ROI slicing, visual annotation, and local OMR bubble grading** directly on-device using OpenCV in **$< 800\text{ ms}$**.
2. **Offline-Only Mode & Local Storage:** The Pi functions 100% offline, storing exams, submissions, scores, and annotated overlays in a **local SQLite database (`scanner_local.db`) or structured JSON files**, rendering immediate feedback on the **Local Edge Dashboard** (`/preview` & local results).
3. **Cloud Synchronization:** When internet connectivity is enabled, the Pi automatically syncs local submissions, grades, and raw/annotated images to **Supabase** (Postgres DB + `exam-scans` public bucket with zero login / open RLS).
4. **Cloud Heavy AI (Hugging Face Spaces):** Only for exams requiring handwritten English OCR or multi-line essay grading, the Pi dispatches crops to a containerized FastAPI service running fine-tuned **TrOCR** and **DeBERTa-v3 / SBERT** + **RapidFuzz**.
5. **Model Training:** **Google Colab** (T4 GPU notebooks in `notebooks/`) trains and fine-tunes custom neural models and exports accelerated ONNX Runtime checkpoints.
6. **Teacher Dashboards:** The planned **Vercel dashboard** provides classroom analytics, roster management, CSV import, individual progress and exam/answer-key management. The **local Pi dashboard** provides the same core student tools offline using locally available data. Summaries use latest final attempts and points weighting, with missing zeros after deadline/closure; see the [student specification](docs/16-students-and-progress.md).

---

## 2. Alignment with Capstone Challenge Requirements

| Capstone Guide Requirement | How `cap-ai-scanner` Satisfies It |
| :--- | :--- |
| **No Arduino Allowed** | Powered by a **Raspberry Pi (3B/3B+/Zero 2 W)** single-board computer running Linux communicating with cloud services. |
| **Sensing & Sensor Calibration** | **Optical/Spatial/Radiometric Calibration** of the 5MP OV5647 sensor: (1) Intrinsic checkerboard lens distortion calibration, (2) Laplacian variance sharpness vs. focal distance curve (30 cm macro adjustment), and (3) Gray-card RGB illumination uniformity calibration under the LED rig. |
| **Wireless Data Transfer & IoT** | Direct edge-to-cloud synchronization from Raspberry Pi to Supabase Storage/PostgreSQL and Hugging Face Spaces AI API over Wi-Fi, with full offline-mode fallback. |
| **AI Model Accuracy ($\ge 80\%$)** | Custom-trained/fine-tuned models targeting **$\ge 95\%$ accuracy** on OMR/True-False/Matching and **$\ge 85\%$ accuracy** on English Handwritten OCR & Essay Scoring, backed by Google Colab training datasets, confusion matrices, and rubric correlations. |
| **Change in Output vs. Input** | Online teacher dashboard dynamically updates visual bounding boxes, extracted text, numerical scores, and personalized feedback as different exam sheets, lighting conditions, or teacher rubrics are presented. |
| **Portable & Testable Prototype** | Self-contained overhead camera rig + standalone Raspberry Pi with offline scoring capability + cloud dashboard with deterministic test suites. |

---

## 3. Four Measurable Design Requirements

As mandated by the Capstone Design Requirements, the prototype is evaluated against **four quantitative engineering metrics**:

1. **System & AI Model Accuracy (Mandatory):**
   - **Target:** Overall grading accuracy **$\ge 85\%$** (specifically $\ge 98\%$ for OMR/True-False/Matching grids and $\ge 85\%$ character/word accuracy & rubric correlation for English handwritten short answers and essays), exceeding the mandatory $80\%$ threshold.
2. **System Response Time (Mandatory):**
   - **Target:** End-to-end scan-to-grade latency **$\le 5.0\text{ seconds}$** total (and **$\le 1.0\text{ second}$** for local edge OMR grading) from trigger to dashboard score rendering.
3. **Optical Spatial Resolution & Sharpness (Application-Specific #1):**
   - **Target:** Effective spatial resolution **$\ge 150\text{ DPI}$** across an A4 field of view ($2592 \times 1944$ raw capture) with a calibrated Laplacian variance focus score **$\ge 120$** at the fixed $28\text{–}32\text{ cm}$ stand height.
4. **Illumination Uniformity & Wireless Reliability (Application-Specific #2):**
   - **Target:** Coefficient of variation in surface luminance across the A4 sheet **$< 10\%$** under the LED rig, and **$\ge 99\%$ wireless packet delivery ratio** between the Pi Edge Node and cloud endpoints.

---

## 4. High-Level System Architecture

```mermaid
flowchart TD
    subgraph Edge["Raspberry Pi Edge Node (Standalone Pi 3B / Zero 2 W)"]
        Cam["5MP OV5647 Camera\n(2592x1944 Still Mode)"]
        Pre["Edge Validator\n(Laplacian Blur + ArUco Check)"]
        LocalCV["Local OpenCV Engine\n(Homography Warp + ROI Slicing)"]
        LocalOMR["Local AI / OMR Bubble Classifier\n(Sub-Second Scoring)"]
        LocalAnnotator["OpenCV Visual Annotator\n(Overlay Bounding Boxes)"]
        LocalDB[("Local SQLite / JSON\n'scanner_local.db'")]
        LocalUI["Local Edge Dashboard (:8001)\n(Fast Live Preview & Local Result)"]
        SyncAgent["Supabase Sync Client\n(Active when Online)"]

        Cam --> Pre --> LocalCV --> LocalOMR --> LocalAnnotator --> LocalDB
        LocalDB <--> LocalUI
        LocalDB -. "Read unsynced scans" .-> SyncAgent
    end

    subgraph Supabase["Supabase Cloud Platform (Public / No RLS)"]
        DB[("PostgreSQL Database\n(Synced Exams, Keys, Grades)")]
        Bucket[("Storage Bucket 'exam-scans'\n(Raw, Warped, Crops, Overlays)")]
    end

    subgraph HF["Hugging Face Spaces (Heavy AI Microservice)"]
        API["FastAPI Scoring Microservice"]
        AI_OCR["Fine-Tuned TrOCR\n(English Handwriting OCR)"]
        AI_AES["Fine-Tuned DeBERTa-v3 / SBERT\n(Semantic Rubric Grading & Feedback)"]
        API --> AI_OCR --> AI_AES
    end

    subgraph Colab["Google Colab (Training & Evaluation)"]
        Train["T4 GPU Notebooks\n(Dataset Curation, Fine-Tuning & ONNX Export)"]
    end
    Train -. "Deploy ONNX Models" .-> HF

    subgraph UI["Vercel Hosted Frontend (Teacher Web App)"]
        React["Online Teacher Dashboard\n(React + Tailwind + shadcn/ui)"]
        Analytics["Student Performance Analytics\n(Difficulty Index, Rubric Radar, Roster)"]
        ExamMgr["Exam & Rubric Manager\n(Upload Exam, Answer Keys, Live Re-grade)"]
        React --> Analytics & ExamMgr
    end

    SyncAgent -- "1. Sync Scans, Scores & Images" --> Bucket & DB
    Edge -. "2. If Essay/Handwriting: POST /score-heavy" .-> API
    API -- "3. Return Essay Scores & Feedback" --> Edge
    API -- "4. Sync Essay Grades" --> DB
    React -- "5. Realtime Query & Display" --> DB & Bucket
    React -- "6. Exam Keys & Dynamic Re-Grade" --> DB & API
```

---

## 5. Tech Stack Summary

| Layer | Technology | Purpose |
| :--- | :--- | :--- |
| **Edge Hardware** | Raspberry Pi 3B/3B+/Zero 2 W + 5MP OV5647 Camera + BCM12 LED Switch + BCM23 Buzzer + 1.54" ST7789 LCD | Image sensing, macro focus capture, edge quality check, automated scan lighting, audio feedback, on-device display, Wi-Fi IoT transfer |
| **Edge Software** | Python 3.11+, `uv`, `Picamera2` / `rpicam-still`, `opencv-python-headless`, `numpy`, FastAPI | High-speed camera capture, local homography warp, local OMR scoring, local SQLite/JSON, preview UI & sync |
| **Edge Persistence** | Standard Library `sqlite3` / JSON | Zero-dependency local persistence for 100% offline grading and demo resilience |
| **Cloud Persistence** | **Supabase** (PostgreSQL + S3-Compatible Storage Bucket) | Zero-auth/open-RLS database for synced exams/submissions and public storage for raw & annotated scans |
| **Heavy AI Host** | **Hugging Face Spaces** (Docker / FastAPI container) | 24/7 cloud container executing heavy neural inference (`TrOCR` handwriting OCR, `DeBERTa-v3` essay grading) |
| **AI Training Engine** | **Google Colab** (T4 GPU Notebooks in `notebooks/`) | Training, fine-tuning, and ONNX Runtime Optimum export on EMNIST/IAM/ASAP-SAS datasets |
| **Computer Vision** | OpenCV (`cv2.aruco`, `cv2.warpPerspective`), NumPy | Camera calibration, edge homography warp, ROI slicing, and fast visual bounding-box overlays |
| **Custom AI Models** | OpenCV adaptive thresholding / contour classifier (Edge OMR), Transformers (`TrOCR-small`, `DeBERTa-v3`), Sentence-Transformers, **RapidFuzz** | Sub-second edge OMR ($\le 0.8\text{s}$), accelerated cloud OCR/essay inference, fuzzy rubric keyword matching |
| **Frontend UI (Online)** | React 18, TypeScript, Vite, Tailwind CSS, **shadcn/ui**, **react-zoom-pan-pinch**, **Framer Motion**, **React-Dropzone**, Recharts, `@supabase/supabase-js` | Vercel-hosted teacher dashboard, interactive analytics, exam/rubric manager, zoomable overlays |
| **Frontend UI (Local)** | Lightweight HTML5 / Tailwind / Vanilla JS on Raspberry Pi | Direct LAN high-speed camera preview (`/preview`), instant sensor diagnostics, and local score display |
| **Developer Tooling** | **`uv`** (Python pkg/env manager), **`Makefile`** (task runner), **`ruff`** (linter/formatter), **`pytest`** | Fast, reproducible multi-tier workspace management |
| **Computer Vision** | OpenCV (`cv2.aruco`), **Supervision** (Roboflow), **Albumentations**, **ReportLab**, NumPy | Camera calibration, homography warp, ROI slicing, modern bounding-box overlays & PDF generation |
| **Custom AI Models** | PyTorch, **ONNX Runtime**, **HuggingFace Optimum**, Ultralytics YOLOv8, Transformers (`TrOCR`, `DeBERTa-v3`), Sentence-Transformers, **RapidFuzz**, **JiWER** | Accelerated OMR/OCR/Essay inference ($\le 5.0\text{s}$), fuzzy rubric keyword matching & $\ge 80\%$ accuracy proof |
| **Frontend UI (Online)** | React 18, TypeScript, Vite, Tailwind CSS, **shadcn/ui**, **react-zoom-pan-pinch**, **Framer Motion**, **React-Dropzone**, Recharts, `@supabase/supabase-js` | Vercel-hosted teacher dashboard, interactive analytics, exam/rubric manager, zoomable overlays |
| **Frontend UI (Local)** | Lightweight HTML5 / Tailwind / Vanilla JS on Raspberry Pi | Direct LAN high-speed camera preview (`/preview`) and optical pre-check diagnostics |
| **Developer Tooling** | **`uv`** (Python pkg/env manager), **`Makefile`** (task runner), **`ruff`** (linter/formatter), **`pytest`** | Fast, reproducible multi-tier workspace management |

---

## 6. Repository & Documentation Map

```text
cap-ai-scanner/
├── README.md                          # Project overview & capstone alignment (this file)
├── AGENTS.md                          # Instructions & architecture rules for AI coding agents
├── Makefile                           # Implemented edge setup and verification commands
├── docs/
│   ├── 01-scope-and-limits.md         # Capstone boundaries, non-goals, and exhibition focus
│   ├── 02-system-architecture.md      # Edge-to-Cloud architecture, Supabase schema & HF API
│   ├── 03-hardware-and-calibration.md # 5MP camera calibration curves, macro focus & rig specs
│   ├── 04-ai-and-cv-pipeline.md       # ArUco template, datasets, Colab training & HF inference
│   ├── 05-ui-and-ux-spec.md           # Dual Dashboard spec: Vercel Teacher UI & Pi Local Preview
│   ├── 06-roadmap-and-stages.md       # Phased implementation & testing plan for exhibition day
│   ├── 07-tooling-and-workflow.md     # Implemented uv commands and planned cloud tooling
│   ├── 08-pi-setup.md                 # Verified hardware, setup, and Phase 1 acceptance results
│   ├── 09-pi-camera-capture.md         # Capture/preview commands, settings, and Phase 2 results
│   ├── 10-edge-service-and-demo-mode.md # HTTP endpoints, demo images, and fresh Pi deployment
│   ├── 11-edge-image-quality.md        # Quality metrics, rejection cases, and Pi measurements
│   ├── 12-capture-indicators.md        # Real LED feedback, buzzer configuration, and wiring
│   └── 13-edge-reliability.md          # Recovery, load/memory evidence, and stop-hook behavior
├── edge/                              # Camera CLI, demo JPEGs, HTTP service, indicators, boot unit
├── backend/                           # (Planned) Hugging Face Spaces FastAPI AI scoring microservice
├── frontend/                          # (Planned) Vercel-hosted React + Vite + Tailwind + shadcn/ui dashboard
├── notebooks/                         # (Planned) Google Colab training & sensor calibration notebooks
└── templates/                         # (Planned) Printable A4 ArUco exam sheet PDFs & coordinates JSON
```
