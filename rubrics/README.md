# Capstone Exhibition Rubrics (`rubrics/`)

This directory provides the **explicit machine-readable and judge-readable rubrics** used by both:
1. **Google Colab Evaluation Notebooks** (`notebooks/02_omr_benchmark_and_calibration.ipynb`, `notebooks/04_essay_scoring_deberta.ipynb`)
2. **Milestone 9 Heavy AI Scoring Microservice** (`backend/app/ml/grader.py`)

## 1. Local Edge OMR Rubric (Models on Raspberry Pi)
- **Normalized Sheet:** A4 `1654 × 2339` px (`templates/layouts/a4-v1.json`)
- **Classification Rule:**
  - `fill_ratio >= 0.35` → **Marked**
  - `0.20 <= fill_ratio < 0.35` → **Uncertain** (flagged for teacher review)
  - `fill_ratio < 0.20` → **Unmarked**

## 2. Written Short-Answer & Essay Rubric Formula
Every written question (`q11`, `q12`, `q13`) in [`stem_rubrics.json`](stem_rubrics.json) is scored transparently using:

$$S_{\text{total}} = \text{clamp}\left(0.60 \cdot \text{Sim}_{\text{semantic}}(T_{\text{student}}, T_{\text{ref}}) + 0.40 \cdot \frac{|K_{\text{matched}}|}{|K_{\text{required}}|} - P_{\text{contradiction}},\ 0,\ 1\right) \times \text{MaxPoints}$$

- **`Sim_semantic`:** Cosine similarity from the fine-tuned `DeBERTa-v3` / `SBERT` ONNX encoder.
- **`RapidFuzz` Tolerance (`>= 85` partial ratio):** Ensures minor 1-letter handwriting OCR slips (e.g., `"mitochondrla"` vs `"mitochondria"`) do not unfairly penalize students, and supports teacher-defined concept synonyms.
- **Negation / Contradiction Guard (`P_contradiction = 0.25`):** Detects explicit negation of core concepts (e.g., `"does not produce ATP"`).
- **Constructive Feedback:** Automatically lists `matched_concepts` and `missing_concepts` so students see *why* they earned their score.
