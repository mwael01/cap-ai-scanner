# Smart AI Exam & Homework Scoring System (`cap-ai-scanner`)

> **Grade 12 Semester 1 Capstone Project (2026–2027)**  
> **Challenge Title:** Information Technology and Artificial Intelligence (AI) Applications  
> **Theme:** Communication, Sensing, Information, Informatics  
> **Pathway:** B — Educational Environment (*Automated Homework & Exam Grading with Student Feedback*)  
> **Grand Challenge Addressed:** Improve the Scientific and Technological Environment in Egypt

---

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
Capture feedback uses a brief green pulse for acceptance and two red pulses for
failure, with synchronized beep patterns supported. Both LEDs switch off afterward.
The Pi drives real LEDs on BCM24/25. The identified TMB12A05 active buzzer on BCM23
is disabled until its transistor driver is connected.
Phase 5 verifies recovery, process-memory telemetry, bounded busy handling, and
supervised GPIO cleanup. It passed 62 tests, 150 demo captures, concurrent-request
checks, controlled restart/crash recovery, and automatic startup after reboot.

- [Current phase plan](docs/06-roadmap-and-stages.md)
- [Pi setup and verification](docs/08-pi-setup.md)
- [Camera capture and preview](docs/09-pi-camera-capture.md)
- [Edge HTTP service and demo mode](docs/10-edge-service-and-demo-mode.md)
- [Image quality checks and verification](docs/11-edge-image-quality.md)
- [LED/buzzer wiring and acceptance feedback](docs/12-capture-indicators.md)
- [Reliability and recovery evidence](docs/13-edge-reliability.md)
- Run `make help` for commands that are implemented now.

The performance and accuracy figures below are design targets, not measured results.

## 1. Project Overview

`cap-ai-scanner` is an AI-driven edge-to-private-cloud optical scanning and automated assessment system designed to grade multi-format student exams and homework sheets in seconds and generate actionable student feedback.

Using a portable **Raspberry Pi (3B/3B+/Zero 2 W)** equipped with a **5MP Camera Module (OV5647)** mounted on an LED-illuminated overhead stand, the edge unit captures high-resolution images of custom ArUco-anchored exam templates, validates image sharpness and alignment at the edge, and transmits the payload wirelessly over Wi-Fi to a **Local Private Cloud Server** (Host Laptop). The server executes a multi-stage Computer Vision and Deep Learning pipeline—combining custom-trained/fine-tuned **YOLOv8** (bubble/grid detection), **TrOCR / CRNN** (handwriting recognition), and **DeBERTa-v3 / SBERT** (semantic short-answer & essay scoring with feedback generation)—and displays real-time visual overlays, grades, and rubric analytics on a **React + FastAPI Web Dashboard**.

---

## 2. Alignment with Capstone Challenge Requirements

| Capstone Guide Requirement | How `cap-ai-scanner` Satisfies It |
| :--- | :--- |
| **No Arduino Allowed** | Powered by a **Raspberry Pi (3B/3B+/Zero 2 W)** single-board computer running Linux paired with a Local Private Cloud server. |
| **Sensing & Sensor Calibration** | **Optical/Spatial/Radiometric Calibration** of the 5MP OV5647 sensor: (1) Intrinsic checkerboard lens distortion calibration, (2) Laplacian variance sharpness vs. focal distance curve (30 cm macro adjustment), and (3) Gray-card RGB illumination uniformity calibration under the LED rig. |
| **Wireless Data Transfer & IoT** | Wireless IEEE 802.11 (Wi-Fi) REST/WebSocket telemetry between the Raspberry Pi Edge Node and the Local Private Cloud Server (SQLite + FastAPI), ensuring 100% offline reliability on exhibition day. |
| **AI Model Accuracy ($\ge 80\%$)** | Custom-trained/fine-tuned models targeting **$\ge 95\%$ accuracy** on OMR/True-False/Matching and **$\ge 85\%$ accuracy** on English Handwritten OCR & Essay Scoring, backed by datasets, confusion matrices, and rubric correlations. |
| **Change in Output vs. Input** | Live web dashboard dynamically updates visual bounding boxes, extracted text, numerical scores, and personalized feedback as different exam sheets or lighting conditions are presented. |
| **Portable & Testable Prototype** | Self-contained overhead camera rig + Raspberry Pi + Local Private Cloud laptop with deterministic test suites and exhibition demo scripts. |

---

## 3. Four Measurable Design Requirements

As mandated by the Capstone Design Requirements, the prototype is evaluated against **four quantitative engineering metrics**:

1. **System & AI Model Accuracy (Mandatory):**
   - **Target:** Overall grading accuracy **$\ge 85\%$** (specifically $\ge 98\%$ for OMR/True-False/Matching grids and $\ge 85\%$ character/word accuracy & rubric correlation for English handwritten short answers and essays), exceeding the mandatory $80\%$ threshold.
2. **System Response Time (Mandatory):**
   - **Target:** End-to-end scan-to-grade latency **$\le 5.0\text{ seconds}$** per exam sheet from trigger to full dashboard score & feedback rendering.
3. **Optical Spatial Resolution & Sharpness (Application-Specific #1):**
   - **Target:** Effective spatial resolution **$\ge 150\text{ DPI}$** across an A4 field of view ($2592 \times 1944$ raw capture) with a calibrated Laplacian variance focus score **$\ge 120$** at the fixed $28\text{–}32\text{ cm}$ stand height.
4. **Illumination Uniformity & Wireless Reliability (Application-Specific #2):**
   - **Target:** Coefficient of variation in surface luminance across the A4 sheet **$< 10\%$** under the LED rig, and **$\ge 99\%$ wireless packet delivery ratio** between the Pi Edge Node and Local Private Cloud server.

---

## 4. High-Level System Architecture

```mermaid
flowchart LR
    subgraph Edge["Raspberry Pi Edge Node (Pi 3B/Zero 2W)"]
        Cam["5MP OV5647 Camera\n(2592x1944 Still Mode)"]
        Pre["Edge Validator\n(Laplacian Blur + ArUco Check)"]
        Agent["FastAPI Edge Agent\n(Wi-Fi REST / Stream)"]
        Cam --> Pre --> Agent
    end

    subgraph Cloud["Local Private Cloud (Host Laptop / GPU)"]
        API["FastAPI Backend Server"]
        CV["OpenCV Engine\n(Homography Warp + ROI Slicer)"]
        AI_OMR["Custom YOLOv8\n(OMR Bubbles / T-F / Matching)"]
        AI_OCR["Fine-Tuned TrOCR / CRNN\n(English Handwriting OCR)"]
        AI_AES["Fine-Tuned DeBERTa / SBERT\n(Essay Grading + Feedback)"]
        DB[("SQLite Database\n(Exams, Keys, Grades)")]

        API --> CV
        CV --> AI_OMR
        CV --> AI_OCR
        AI_OCR --> AI_AES
        AI_OMR --> DB
        AI_AES --> DB
    end

    subgraph UI["Exhibition Web Dashboard"]
        React["React + Vite + Tailwind UI\n(Live Scan, Overlays, Analytics)"]
    end

    Agent -- "Wi-Fi (HTTP / Multipart)" --> API
    API <--> React
```

---

## 5. Tech Stack Summary

| Layer | Technology | Purpose |
| :--- | :--- | :--- |
| **Edge Hardware** | Raspberry Pi 3B/3B+/Zero 2 W + 5MP OV5647 Camera + LED Stand | Image sensing, macro focus capture, edge quality check, Wi-Fi IoT transfer |
| **Edge Software** | Python 3.11+, `uv`, `Picamera2` / `rpicam-still`, `opencv-python-headless`, FastAPI | Lightweight camera capture & wireless transmission agent |
| **Private Cloud Backend** | Python 3.11+, `uv`, FastAPI, Uvicorn, **SQLModel** (SQLAlchemy + Pydantic v2), **Pydantic-Settings**, **Loguru**, SQLite | REST API, unified DB/schema models, structured telemetry logging, local persistence |
| **Computer Vision** | OpenCV (`cv2.aruco`), **Supervision** (Roboflow), **Albumentations**, **ReportLab**, NumPy | Camera calibration, homography warp, ROI slicing, modern bounding-box overlays & PDF generation |
| **Custom AI Models** | PyTorch, **ONNX Runtime**, **HuggingFace Optimum**, Ultralytics YOLOv8, Transformers (`TrOCR`, `DeBERTa-v3`), Sentence-Transformers, **RapidFuzz**, **JiWER**, Scikit-Learn | Accelerated OMR/OCR/Essay inference ($\le 5.0\text{s}$), fuzzy rubric keyword matching & $\ge 80\%$ accuracy proof |
| **Training Platforms** | Google Colab / Kaggle Notebooks (T4 GPU) | Training and fine-tuning custom weights on EMNIST/IAM/ASAP datasets |
| **Frontend UI** | React 18, TypeScript, Vite, Tailwind CSS, **shadcn/ui**, **React-Konva**, **react-zoom-pan-pinch**, **Framer Motion**, **React-Dropzone**, Recharts, TanStack Query | Interactive grading dashboard, zoomable SVG/Canvas bounding boxes, drag-and-drop upload & calibration charts |
| **Developer Tooling** | **`uv`** (Python pkg/env manager), **`just` / `Makefile`** (task runner), **`ruff`** (linter/formatter), **`pytest`** | Fast, reproducible multi-tier workspace management |

---

## 6. Repository & Documentation Map

```text
cap-ai-scanner/
├── README.md                          # Project overview & capstone alignment (this file)
├── AGENTS.md                          # Instructions & architecture rules for AI coding agents
├── Makefile                           # Implemented edge setup and verification commands
├── docs/
│   ├── 01-scope-and-limits.md         # Capstone boundaries, non-goals, and exhibition focus
│   ├── 02-system-architecture.md      # Edge-to-Private-Cloud API contracts, data flow & DB schema
│   ├── 03-hardware-and-calibration.md # 5MP camera calibration curves, macro focus & rig specs
│   ├── 04-ai-and-cv-pipeline.md       # ArUco template, datasets, custom model training & >=80% metrics
│   ├── 05-ui-and-ux-spec.md           # React + Tailwind + shadcn/ui dashboard screens & workflows
│   ├── 06-roadmap-and-stages.md       # Phased implementation & testing plan for exhibition day
│   ├── 07-tooling-and-workflow.md     # Implemented uv commands and planned tooling
│   ├── 08-pi-setup.md                 # Verified hardware, setup, and Phase 1 acceptance results
│   ├── 09-pi-camera-capture.md         # Capture/preview commands, settings, and Phase 2 results
│   ├── 10-edge-service-and-demo-mode.md # HTTP endpoints, demo images, and fresh Pi deployment
│   ├── 11-edge-image-quality.md        # Quality metrics, rejection cases, and Pi measurements
│   ├── 12-capture-indicators.md        # Real LED feedback, buzzer configuration, and wiring
│   └── 13-edge-reliability.md          # Recovery, load/memory evidence, and stop-hook behavior
├── edge/                              # Camera CLI, demo JPEGs, HTTP service, and boot unit
├── backend/                           # (Planned) FastAPI server, OpenCV, AI inference & SQLite (own pyproject.toml)
├── frontend/                          # (Planned) React + Vite + Tailwind + shadcn/ui web dashboard
├── notebooks/                         # (Planned) Colab/Kaggle training & sensor calibration notebooks
└── templates/                         # (Planned) Printable A4 ArUco exam sheet PDFs & coordinates JSON
```
