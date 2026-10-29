# System Architecture & Data Flow (`02-system-architecture.md`)

> The edge `/health`, `/preview`, and `/capture` endpoints are implemented, including
> explicit mock-camera mode and Phase 4 quality gating with `/quality`. The laptop backend, grading pipeline, and database
> below remain target architecture. See [the edge service guide](10-edge-service-and-demo-mode.md)
> and [the current phase roadmap](06-roadmap-and-stages.md) for runnable functionality.
> The [quality guide](11-edge-image-quality.md) records provisional thresholds and
> measured demo results; these do not establish physical camera calibration.

## 1. Architectural Overview

`cap-ai-scanner` uses a **2-Tier Hybrid Edge-to-Private-Cloud Architecture** engineered specifically for the hardware constraints of a **Raspberry Pi 3B / 3B+ / Zero 2 W ($\le 1\text{ GB}$ RAM)** and the **$\le 5.0\text{ second}$ response time** requirement of the Capstone Challenge.

```mermaid
sequenceDiagram
    autonumber
    actor Judge as Teacher / Judge
    participant UI as React Web Dashboard
    participant Cloud as Local Private Cloud (FastAPI + AI)
    participant Edge as Raspberry Pi Edge Node (5MP Cam)
    participant DB as SQLite Database

    Judge->>UI: Places exam sheet on stand & clicks "Scan & Grade"
    UI->>Cloud: POST /api/scan/trigger (exam_id)
    Cloud->>Edge: POST http://<pi-ip>:8001/capture
    Note over Edge: Captures 2592x1944 raw frame<br/>Computes Laplacian focus score<br/>Checks 4 ArUco markers
    Edge-->>Cloud: Returns JPEG + Edge Telemetry (focus_score, markers_found, capture_ms)
    Note over Cloud: 1. Undistort & ArUco Homography Warp (OpenCV)<br/>2. Illumination Normalization (CLAHE)<br/>3. Slice into Question ROIs
    Note over Cloud: 4. Run YOLOv8 on OMR / T-F ROIs<br/>5. Run Fine-Tuned TrOCR on Handwritten ROIs<br/>6. Run Fine-Tuned DeBERTa/SBERT on Essay Text
    Cloud->>DB: Save Submission, Question Scores, Feedback & Latency Metrics
    Cloud-->>UI: Return Graded Submission JSON + Annotated Image URLs
    UI-->>Judge: Render Bounding Boxes, Score Breakdown, Feedback & Latency (< 5.0s)
```

---

## 2. Tier 1: Raspberry Pi Edge Node (`edge/`)

### 2.1 Responsibilities
1. **Sensor Control:** Interfaces with the **OV5647 5MP Camera Module** via CSI ribbon cable using `Picamera2` (or `rpicam-still` / `libcamera-still`) in full-resolution $2592 \times 1944$ still capture mode.
2. **Edge Pre-Validation (Sensing & Measurement):**
   - **Focus Measurement:** Decodes at 1296 × 972 grayscale and calculates Laplacian variance within the inset page polygon, excluding the tabletop and markers. If no valid page is found, reports central-frame sharpness with a fallback label and rejects the image.
   - **Illumination Measurement:** Estimates paper brightness from nine background patches in a 3 × 3 grid. Reports mean brightness and coefficient of variation; this is a preview of lighting quality, with physical gray-card calibration deferred.
   - **Fiducial Check:** Runs `cv2.aruco.ArucoDetector` (`DICT_4X4_50`) to verify whether corners `0, 1, 2, 3` are visible in the frame.
3. **Wireless IoT Transmission:** Serves a lightweight FastAPI/Uvicorn HTTP micro-service over the local Wi-Fi network (port `8001`).

### 2.2 Edge API Endpoints (`http://<pi-ip>:8001`)

#### `GET /health`
Returns node status, camera availability, CPU temperature, RAM usage, and the latest
completed full-image quality report (`last_capture`, initially null).
```json
{
  "status": "online",
  "device": "Raspberry Pi 3 Model B+",
  "camera_mode": "mock",
  "ram_used_mb": 218.4,
  "cpu_temp_c": 48.2
}
```

#### `GET /preview`
Returns an unchecked $640 \times 480$ JPEG for visual alignment, including for rejected
demo sheets. Does not run quality checks or overwrite `last_capture`.

#### `POST /capture`
Captures a full $2592 \times 1944$ JPEG (`quality=95`) and runs pre-checks. Returns
the unchanged JPEG when accepted, or 422 JSON containing measurements, reasons,
and guidance when rejected. Headers report capture ID, camera mode, capture/quality/
total milliseconds, sharpness, marker IDs, and available lighting measurements.
See the [implemented HTTP contract](10-edge-service-and-demo-mode.md) for names.

#### `POST /quality`
Acquires a fresh full-size image through the same provider and returns a JSON report
without transferring the JPEG. HTTP 200 means measurement succeeded; inspect
`quality.accepted` for image acceptance. Camera/decode failure and busy status are
503. Processing is serialized with preview/capture to bound Pi memory usage.

---

## 3. Tier 2: Local Private Cloud Server (`backend/`)

The Host Laptop acts as the **Local Private Cloud**, running on `http://localhost:8000` (accessible to any device on the local Wi-Fi hotspot).

### 3.1 Processing Pipeline Stages & Latency Budget ($\le 5000\text{ ms}$)

| Stage | Module | Target Time | Description |
| :--- | :--- | :--- | :--- |
| **1. Edge Capture & Wi-Fi Transfer** | `edge/camera.py` | $\le 800\text{ ms}$ | 5MP still capture + edge telemetry + Wi-Fi HTTP transfer. |
| **2. Calibration & Homography Warp** | `backend/app/cv/warp.py` | $\le 150\text{ ms}$ | Apply lens undistortion matrix, detect 4 ArUco corners, warp to $1654 \times 2339$ (200 DPI A4), apply CLAHE lighting normalization, slice ROIs. |
| **3. OMR & Grid Inference** | `backend/app/ml/omr.py` | $\le 250\text{ ms}$ | Batch inference via custom YOLOv8n (`onnxruntime`) / pixel-density verifier on MCQ and True/False ROIs. |
| **4. Handwritten OCR Inference** | `backend/app/ml/ocr.py` | $\le 1800\text{ ms}$ | Batch inference via fine-tuned `TrOCR` accelerated with **`onnxruntime` / HuggingFace `optimum`** (or fp16 PyTorch) on short-answer boxes and segmented essay lines. |
| **5. Semantic Grading & Feedback** | `backend/app/ml/grading.py` | $\le 600\text{ ms}$ | Fine-tuned `DeBERTa-v3` / `SBERT` (`optimum` ONNX) rubric similarity + **`rapidfuzz`** fuzzy keyword matcher ($\ge 85$ ratio) + constructive feedback generator. |
| **6. Annotation & DB Save** | `backend/app/db/` | $\le 150\text{ ms}$ | Draw modern bounding boxes & confidence pills via **`supervision` (`sv.BoxAnnotator`)**, persist unified models via **`SQLModel`** to SQLite, log telemetry via **`loguru`**, return JSON. |
| **Total End-to-End Latency** | **Full System** | **$\approx 3.75\text{ s}$ ($\le 5.0\text{ s}$)** | Meets and exceeds the mandatory Response Time requirement. |

---

### 3.2 Backend REST API Specification (`http://localhost:8000/api`)

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/system/status` | Checks Backend status, GPU/CPU device, loaded AI models, and pings the Raspberry Pi Edge Node. |
| `GET` | `/api/exams` | Lists all configured exam templates and answer keys. |
| `POST` | `/api/exams` | Creates or updates an exam template, answer key, and essay grading rubric. |
| `POST` | `/api/scan/trigger` | Triggers a live scan from the Raspberry Pi Edge Node, runs full CV+AI grading, and returns the graded result. |
| `POST` | `/api/scan/upload` | **Offline/Demo Fallback:** Accepts a direct image upload (`multipart/form-data`) and runs the exact same CV+AI grading pipeline. |
| `GET` | `/api/submissions` | Lists all graded student submissions with summary scores and response times. |
| `GET` | `/api/submissions/{id}` | Returns full per-question OCR, rubric breakdown, feedback, and annotated image URLs for a single submission. |
| `GET` | `/api/calibration/metrics` | Returns stored sensor calibration data (focus vs. distance curve, distortion coefficients, lighting uniformity, and AI model validation metrics) for the UI charts. |
| `POST` | `/api/calibration/test-frame` | Runs a live calibration measurement on a checkerboard or blank/exam sheet to demonstrate real-time sensor calibration to judges. |

---

## 4. Database Schema (SQLite — `scanner.db`)

```mermaid
erDiagram
    EXAMS ||--o{ QUESTIONS : contains
    EXAMS ||--o{ SUBMISSIONS : grades
    SUBMISSIONS ||--o{ QUESTION_RESULTS : produces

    EXAMS {
        int id PK
        string title
        string template_version
        float total_points
        datetime created_at
    }

    QUESTIONS {
        int id PK
        int exam_id FK
        string question_code "e.g., Q1_MCQ, Q6_TF, Q8_SHORT, Q10_ESSAY"
        string question_type "MCQ | TF | SHORT | ESSAY"
        string roi_bbox_json "[x, y, w, h] on normalized 1654x2339 canvas"
        string correct_answer "Option letter or model reference text"
        string rubric_json "Keywords, weights, and rubric criteria for essays"
        float max_points
    }

    SUBMISSIONS {
        int id PK
        int exam_id FK
        string student_id_ocr
        string raw_image_path
        string warped_image_path
        string annotated_image_path
        float total_score
        float max_score
        float percentage
        float capture_ms
        float warp_ms
        float ocr_ms
        float grading_ms
        float total_ms
        float focus_score
        float illumination_uniformity
        datetime created_at
    }

    QUESTION_RESULTS {
        int id PK
        int submission_id FK
        int question_id FK
        string roi_crop_path
        string predicted_answer
        float confidence
        float awarded_points
        float max_points
        string status "CORRECT | PARTIAL | INCORRECT"
        string feedback
    }
```

---

## 5. Network Topologies for Exhibition Day

To guarantee **zero network failures** during the capstone exhibition:
1. **Primary Mode (Laptop Mobile Hotspot):** Enable the built-in Wi-Fi Hotspot on the Host Laptop (`SSID: CapAIScanner`, `WPA2`). The Raspberry Pi automatically connects to this SSID on boot with a static IP (e.g., `192.168.137.50`). Zero external router or school internet required.
2. **Backup Mode (USB-Ethernet Gadget / Direct LAN):** If exhibition hall Wi-Fi interference is extreme, connect the Pi via USB/Ethernet cable or use the UI's live image upload mode (`POST /api/scan/upload`).
