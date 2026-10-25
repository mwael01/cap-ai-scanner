# AI & Computer Vision Pipeline Specification (`04-ai-and-cv-pipeline.md`)

## 1. End-to-End Vision & AI Pipeline Overview

The `cap-ai-scanner` grading pipeline transforms a raw $2592 \times 1944$ 5MP camera frame into structured, rubric-aligned student grades and personalized feedback in **under 5.0 seconds**.

```mermaid
flowchart TD
    Raw["1. Raw 5MP Frame\n(2592 x 1944 RGB)"] --> Undistort["2. Lens Undistortion\n(Intrinsic Matrix K, D)"]
    Undistort --> ArUco["3. ArUco Fiducial Detection\n(DICT_4X4_50, IDs 0-3)"]
    ArUco --> Warp["4. Perspective Homography Warp\n(Normalized 1654 x 2339 A4 @ 200 DPI)"]
    Warp --> Illum["5. Radiometric Normalization\n(Flat-Field Gain + CLAHE)"]
    Illum --> Slice["6. Deterministic ROI Slicing\n(template_layout.json)"]

    Slice --> ROI_OMR["Section A & B Crops\n(MCQ Bubbles, T/F, Matching)"]
    Slice --> ROI_Short["Section C Crops\n(Short Handwritten Boxes)"]
    Slice --> ROI_Essay["Section D Crops\n(Multi-Line Essay Box)"]

    ROI_OMR --> Model_OMR["Model 1: Custom YOLOv8n-cls / OMR Net\n+ OpenCV Pixel Density Verifier"]
    ROI_Short --> Model_OCR["Model 2: Fine-Tuned TrOCR\n(English Handwriting OCR)"]
    ROI_Essay --> LineSeg["Horizontal Projection Line Slicer"]
    LineSeg --> Model_OCR

    Model_OCR --> Model_AES["Model 3: Fine-Tuned DeBERTa-v3 / SBERT (Optimum ONNX)\n+ RapidFuzz Keyword Scorer & Feedback Generator"]
    Model_OMR --> Agg["Score Aggregator & Supervision Visual Annotator\n(sv.BoxAnnotator + sv.LabelAnnotator)"]
    Model_AES --> Agg
```

---

## 2. Deterministic Exam Sheet Template (`templates/`)

To guarantee sub-millimeter ROI alignment on a 5MP sensor, all exams use our standardized A4 template (`1654 × 2339 px` at 200 DPI):
- **Corner Fiducials:** Four $120 \times 120\text{ px}$ ($15\text{ mm}$) ArUco markers (`cv2.aruco.DICT_4X4_50`, IDs `0` = Top-Left, `1` = Top-Right, `2` = Bottom-Right, `3` = Bottom-Left) inset $10\text{ mm}$ from the page edges.
- **Homography Calculation:**
  - The inner corners of the 4 detected ArUco markers map deterministically to target canvas coordinates `[(100, 100), (1554, 100), (1554, 2239), (100, 2239)]` via `cv2.getPerspectiveTransform()` and `cv2.warpPerspective()`.
- **Predefined Question Zones (`template_v1.json`):**
  - **Header Zone:** Student Name & 4-Digit Student ID OMR/Handwritten Boxes.
  - **Section A (Questions 1–5):** 4-option (`A, B, C, D`) Multiple Choice OMR bubbles.
  - **Section B (Questions 6–10):** True/False (`T / F`) & 3-item Matching Grid checkboxes.
  - **Section C (Questions 11–13):** Single-line bounded boxes ($550 \times 90\text{ px}$) for handwritten English terms, formulas, or numeric values.
  - **Section D (Question 14):** 4-line structured essay box ($1350 \times 420\text{ px}$) with faint dropout guide lines for a 40–80 word conceptual answer.

---

## 3. Custom AI Models, Datasets & Training Strategy

The Capstone Guide states:
> *"Students must provide datasets and a rubric for machine/deep learning algorithms during the exhibition. Students must provide evidence of the accuracy of the AI model, which must be at least 80%."*

To satisfy this requirement thoroughly, we train/fine-tune **three task-specific models** on Google Colab / Kaggle (T4 GPU) and store their datasets, training logs, and evaluation plots in `notebooks/`.

---

### 3.1 Model 1: OMR Bubble & Checkbox Classifier (`YOLOv8n-cls` / Custom CNN)
- **Task:** Classify individual cropped bubble/checkbox patches ($64 \times 64\text{ px}$) into 3 classes:
  1. `marked` (filled bubble or clear checkmark)
  2. `unmarked` (empty bubble/box)
  3. `crossed_out` (X-ed out or erased correction—allows students to change their mind!)
- **Dataset:**
  - **Base Synthetic + Public OMR Dataset:** $6,000$ patches generated with varying pen thicknesses, shading densities, and slight translations.
  - **Real 5MP Pi Camera Calibration Set:** $1,200$ real bubble/box crops captured from 20 printed sheets under the OV5647 camera rig.
- **Architecture & Training:**
  - **Architecture:** `YOLOv8n-cls` (or lightweight 3-layer ConvNet with BatchNorm & Dropout, $< 1.5\text{M}$ parameters) trained for 30 epochs (`lr=1e-3`, AdamW).
  - **Hybrid Ensemble Verification:** Combines neural network softmax probability with OpenCV adaptive thresholding fill-ratio to achieve near-100% reliability.
- **Target Exhibition Accuracy:** **$\ge 98.5\%$ F1-Score** (far exceeding the $80\%$ requirement).

---

### 3.2 Model 2: Handwritten English OCR (`Fine-Tuned TrOCR`)
- **Task:** Convert cropped single-line handwritten images (short answers and segmented essay lines) into digital English text strings.
- **Dataset:**
  - **Public Benchmark Dataset:** **IAM Handwriting Database** (words & lines subset, $\sim 10,000$ samples) + **EMNIST** (digits & uppercase characters for Student ID / numeric answers).
  - **Custom Capstone In-Domain Dataset:** $300\text{–}500$ handwritten lines written by team members and classmates on the actual printed exam template and photographed with the 5MP Pi Camera under the LED rig.
- **Architecture & Fine-Tuning:**
  - **Base Checkpoint:** `microsoft/trocr-small-handwritten` (or `trocr-base-handwritten` Vision Encoder-Decoder with DeiT + RoBERTa/MiniLM).
  - **Camera Augmentation Pipeline (`albumentations`):** Applies realistic OV5647 sensor augmentations (`A.RandomBrightnessContrast`, `A.RandomShadow`, `A.Perspective`, `A.GaussianBlur`, `A.GaussNoise`) during Colab fine-tuning so the model is resilient to ambient lighting and slight paper skew.
  - **Inference Acceleration (`onnxruntime` + HuggingFace `optimum`):** Export fine-tuned weights via `optimum-cli export onnx` (`ORTModelForVision2Seq`) to achieve **2.5x–4x faster inference** on laptop CPU/GPU, keeping OCR latency under $1.8\text{s}$.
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
  - **Fine-Tuned Cross-Encoder / Bi-Encoder (`optimum` ONNX Runtime):** `microsoft/deberta-v3-small` or `sentence-transformers/all-MiniLM-L6-v2` fine-tuned with Cosine Similarity / Regression loss against human rubric scores.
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

To make it effortless for Capstone Judges to verify our AI models during the exhibition, the repository includes:
1. **`notebooks/02_omr_yolo_training.ipynb`** — Dataset samples, training loss curves, and confusion matrix ($>98\%$ accuracy).
2. **`notebooks/03_trocr_handwriting_finetune.ipynb`** — IAM + Pi Camera dataset visualization, CER/WER curves before vs. after fine-tuning ($>88\%$ accuracy).
3. **`notebooks/04_essay_scoring_deberta.ipynb`** — ASAP-SAS STEM dataset distribution, rubric definition table, QWK/Accuracy evaluation ($>86\%$ accuracy).
4. **Live UI "Model & Calibration Evidence" Tab** — Displays these exact confusion matrices, sample predictions, and dataset statistics right inside the web dashboard.
