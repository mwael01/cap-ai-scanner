# AI & Computer Vision Pipeline Specification (`04-ai-and-cv-pipeline.md`)

## 1. End-to-End Vision & AI Pipeline Overview

The `cap-ai-scanner` grading pipeline uses an **Edge-First Hybrid Architecture**:
- **On the Raspberry Pi Edge:** The Pi executes full-resolution capture, lens undistortion, ArUco 4-corner homography warp, ROI slicing, **deterministic OMR bubble grading**, and visual annotation in **$< 800\text{ ms}$**.
- **On Hugging Face Spaces (Heavy AI):** For exams with handwritten answers or essays, crops are dispatched to the cloud microservice for **TrOCR handwriting OCR** and **DeBERTa-v3 semantic rubric scoring**.

```mermaid
flowchart TD
    subgraph EdgePi["Raspberry Pi Edge Node (Local & Offline-Capable)"]
        Raw["1. Raw 5MP Frame\n(2592 x 1944 RGB)"] --> Undistort["2. Lens Undistortion\n(Intrinsic Matrix K, D)"]
        Undistort --> ArUco["3. ArUco Fiducial Detection\n(DICT_4X4_50, IDs 0-3)"]
        ArUco --> Warp["4. Perspective Homography Warp\n(Normalized 1654 x 2339 A4 @ 200 DPI)"]
        Warp --> Illum["5. Radiometric Normalization\n(Flat-Field Gain + CLAHE)"]
        Illum --> Slice["6. Deterministic ROI Slicing\n(template_layout.json)"]

        Slice --> ROI_OMR["Section A & B Crops\n(MCQ Bubbles, T/F, Matching)"]
        ROI_OMR --> Model_OMR["Model 1 (Edge OMR Engine):\nOpenCV Adaptive Thresholding +\nContour Fill Density Classifier"]
        Model_OMR --> LocalAgg["Local Score Aggregator & Annotator\n(Draws Bounding Boxes via OpenCV)"]
        LocalAgg --> LocalDB[("Local SQLite / JSON\n'scanner_local.db'")]
    end

    subgraph CloudHF["Hugging Face Spaces (Heavy AI Microservice)"]
        Slice -. "If Essay/Handwriting" .-> ROI_Short["Section C Crops\n(Handwritten Boxes)"] & ROI_Essay["Section D Crops\n(Essay Box)"]
        ROI_Short --> Model_OCR["Model 2: Fine-Tuned TrOCR\n(English Handwriting OCR)"]
        ROI_Essay --> LineSeg["Horizontal Line Slicer"] --> Model_OCR
        Model_OCR --> Model_AES["Model 3: Fine-Tuned DeBERTa-v3 / SBERT\n+ RapidFuzz Keyword Matcher & Feedback Generator"]
        Model_AES --> CloudSync["Cloud Sync Engine\n(Updates Supabase DB & Storage)"]
    end
```

---

## 2. Deterministic Exam Sheet Template (`templates/`)

Milestone 6 implements `templates/layouts/a4-v1.json`, normalized to **1654 × 2339**
pixels (approximately 200 DPI A4). `make exam-template` generates its printable PDF.
The JSON is the shared source of marker locations and objective/crop ROIs:

- Four **120 × 120** markers, IDs 0–3 clockwise from upper left, inset **80 px**
  (approximately 10 mm). All **16 detected corners** map to their exact layout
  coordinates with `cv2.findHomography` and `cv2.warpPerspective`; the maximum
  corner reprojection error must not exceed 6 normalized pixels.
- Header: name/class fields and a student-ID crop. Student-ID reading is deferred.
- Section A: five four-option MCQs. Section B: five T/F questions. Matching-grid
  grading is not implemented in this version.
- Section C: two short-answer crops (`q11`, `q12`). Section D: a four-line essay
  crop (`q13`). Handwritten sections are cropped, not yet scored.
- `templates/layouts/demo-v1.json` separately describes the older demo JPEGs,
  whose question and marker positions differ from the new printable template.

See [the local OMR guide](14-local-omr.md) for thresholds, API contracts, measured
timings, and limits. Sub-millimeter physical alignment and real-paper accuracy
require the working camera and calibration rig; synthetic fixtures do not prove
them. The model/dataset sections below describe future training and evaluation
targets, not already trained models or collected datasets. Current OMR uses
adaptive thresholding and interior fill ratios, with uncertain/multiple marks
flagged for review; crossed-out/erased answers are not reliably classified yet.

---

## 3. Custom AI Models, Datasets & Training Strategy

The Capstone Guide states:
> *"Students must provide datasets and a rubric for machine/deep learning algorithms during the exhibition. Students must provide evidence of the accuracy of the AI model, which must be at least 80%."*

To satisfy this requirement thoroughly, we use a two-tier AI engineering approach:
- **Model Training & Fine-Tuning on Google Colab (T4 GPU):** Datasets, training pipelines, loss curves, and evaluation plots are executed in Google Colab notebooks (`notebooks/`) and exported to optimized ONNX models.
- **Model Serving & Inference on Hugging Face Spaces:** The trained ONNX models are deployed inside a containerized FastAPI microservice on Hugging Face Spaces for 24/7 continuous scoring without requiring local laptop infrastructure.

---

### 3.1 Model 1: Edge OMR Bubble & Checkbox Classifier (Runs on Raspberry Pi)
- **Task:** Classify individual cropped bubble/checkbox patches ($64 \times 64\text{ px}$) into 3 classes:
  1. `marked` (filled bubble or clear checkmark)
  2. `unmarked` (empty bubble/box)
  3. `crossed_out` (X-ed out or erased correction—allows students to change their mind!)
- **Edge-First Execution:** Implemented directly on the Raspberry Pi using **OpenCV adaptive thresholding, morphological filtering, and contour fill-ratio density checking** (paired with a compact numpy classifier). Runs in $< 120\text{ ms}$ for an entire sheet without external cloud requests.
- **Dataset:**
  - **Base Synthetic + Public OMR Dataset:** $6,000$ patches generated with varying pen thicknesses, shading densities, and slight translations.
  - **Real 5MP Pi Camera Calibration Set:** $1,200$ real bubble/box crops captured from 20 printed sheets under the OV5647 camera rig.
- **Verification & Colab Benchmarking:** Evaluated in Google Colab against synthetic and real camera crops to establish optimal fill thresholds and contrast margins.
- **Target Exhibition Accuracy:** **$\ge 98.5\%$ F1-Score** (far exceeding the $80\%$ requirement).

---

### 3.2 Model 2: Handwritten English OCR (`Fine-Tuned TrOCR`)
- **Task:** Convert cropped single-line handwritten images (short answers and segmented essay lines) into digital English text strings.
- **Dataset:**
  - **Public Benchmark Dataset:** **IAM Handwriting Database** (words & lines subset, $\sim 10,000$ samples) + **EMNIST** (digits & uppercase characters for Student ID / numeric answers).
  - **Custom Capstone In-Domain Dataset:** $300\text{–}500$ handwritten lines written by team members and classmates on the actual printed exam template and photographed with the 5MP Pi Camera under the LED rig.
- **Architecture & Fine-Tuning:**
  - **Base Checkpoint:** `microsoft/trocr-small-handwritten` (Vision Encoder-Decoder with DeiT + MiniLM).
  - **Camera Augmentation Pipeline (`albumentations`):** Applies realistic OV5647 sensor augmentations (`A.RandomBrightnessContrast`, `A.RandomShadow`, `A.Perspective`, `A.GaussianBlur`, `A.GaussNoise`) during Colab fine-tuning so the model is resilient to ambient lighting and slight paper skew.
  - **Inference Acceleration (`onnxruntime` + HuggingFace `optimum`):** Export fine-tuned weights via `optimum-cli export onnx` (`ORTModelForVision2Seq`) to achieve **2.5x–4x faster inference** inside the Hugging Face Spaces container, keeping OCR latency under $1.4\text{s}$.
- **Evaluation Metrics for Exhibition (`jiwer`):**
  - Computed automatically using **`jiwer.cer`** and **`jiwer.wer`**:
  - **Character Accuracy ($1 - \text{CER}$):** Target **$\ge 91\%$**
  - **Exact/Fuzzy Word Accuracy ($1 - \text{WER}$ with `rapidfuzz` domain vocabulary normalization):** Target **$\ge 87\%$**

---

### 3.3 Model 3: Semantic Short-Answer & Essay Grading (`Fine-Tuned DeBERTa-v3` / `SBERT` + `RapidFuzz`)
- **Task:** Grade the OCR-extracted student answer ($T_{\text{student}}$) against the teacher's reference model answer ($T_{\text{ref}}$) and explicit rubric criteria ($R$), outputting a numerical score ($0.0\text{ to }\text{MaxPoints}$) plus constructive student feedback.
- **Dataset:**
  - **Public Benchmark Dataset:** **ASAP-SAS (Automated Student Assessment Prize — Short Answer Scoring, STEM Science subsets)** and **Mohler Short-Answer Grading Dataset** ($\sim 15,000$ graded student responses across Biology, Chemistry, Physics, and Computer Science).
  - **Custom Capstone STEM Exam Set:** $150$ graded responses across 5 Grade 12 STEM questions annotated by two human graders according to a 4-point rubric.
- **Architecture & Hybrid Rubric Scoring Formula:**
  - **Fine-Tuned Cross-Encoder / Bi-Encoder (`optimum` ONNX Runtime):** `microsoft/deberta-v3-small` or `sentence-transformers/all-MiniLM-L6-v2` fine-tuned with Cosine Similarity / Regression loss on Colab and served via ONNX Runtime on Hugging Face Spaces.
  - **Fuzzy Rubric Keyword Matching (`rapidfuzz`):** Uses `rapidfuzz.fuzz.partial_ratio(keyword, student_text) >= 85` so a 1-letter handwriting OCR slip (e.g., `"mitochondrla"` instead of `"mitochondria"`) still awards full concept credit.
  - **Interpretable Rubric Scoring Equation:**
    $$S_{\text{total}} = w_{\text{sem}} \cdot \text{Sim}_{\text{DeBERTa}}(T_{\text{student}}, T_{\text{ref}}) + w_{\text{kw}} \cdot \frac{|K_{\text{matched\_rapidfuzz}}|}{|K_{\text{required}}|} - P_{\text{contradiction}}$$
    where:
    - $w_{\text{sem}} = 0.60$ is the semantic comprehension weight from the fine-tuned neural model,
    - $w_{\text{kw}} = 0.40$ is the `rapidfuzz` rubric concept/keyword coverage ratio (supports synonyms and fuzzy OCR tolerance),
    - $P_{\text{contradiction}}$ penalizes explicit negation of core scientific facts.
- **Constructive Feedback Generator:**
  - Automatically identifies which rubric concepts were present (`matched_concepts`) and which were missed (`missing_concepts`), producing actionable feedback such as:
    > *"Good explanation of photoreceptor transduction (3/4 pts). To earn full credit, explicitly mention how hyperpolarization closes voltage-gated calcium channels."*
- **Evaluation Metrics for Exhibition:**
  - **Agreement Accuracy (within $\pm 0.5\text{–}1.0$ rubric band):** Target **$\ge 86.4\%$**
  - **Quadratic Weighted Kappa (QWK) / Pearson Correlation ($r$):** Target **$\ge 0.84$**

---

## 4. Exhibition Rubric & Dataset Evidence Package

The planned evidence package for Capstone Judges is:
1. **`notebooks/02_omr_yolo_training.ipynb`** — Dataset samples, training loss curves, and confusion matrix ($>98\%$ accuracy).
2. **`notebooks/03_trocr_handwriting_finetune.ipynb`** — IAM + Pi Camera dataset visualization, CER/WER curves before vs. after fine-tuning ($>88\%$ accuracy).
3. **`notebooks/04_essay_scoring_deberta.ipynb`** — ASAP-SAS STEM dataset distribution, rubric definition table, QWK/Accuracy evaluation ($>86\%$ accuracy).
4. **Online Dashboard "Model & Calibration Evidence" Tab** — Renders these exact confusion matrices, sample predictions, and dataset statistics right inside the Vercel-hosted web interface using data stored in Supabase.
