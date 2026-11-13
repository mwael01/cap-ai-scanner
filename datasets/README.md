# Capstone Exhibition Datasets (`datasets/`)

This directory documents the **training, fine-tuning, and held-out evaluation datasets** required for the Capstone Exhibition ($\ge 80\%$ accuracy proof; $\ge 85\%$ project target).

## 1. Public Benchmark Datasets (Trained in Google Colab)
Large public datasets are fetched directly inside `notebooks/` on Google Colab T4 GPUs (not committed to git):
1. **IAM Handwriting Database** (lines & words, ~10,000 samples) + **EMNIST** — used in `notebooks/03_trocr_handwriting_finetune.ipynb` to fine-tune `microsoft/trocr-small-handwritten` with `albumentations` camera/lighting augmentations.
2. **ASAP-SAS (STEM Science Subsets)** & **Mohler Short-Answer Grading Dataset** (~15,000 graded responses) — used in `notebooks/04_essay_scoring_deberta.ipynb` to train & validate semantic rubric scoring.

## 2. In-Domain Capstone Benchmark (`stem_essay_benchmark.csv`)
- **File:** [`stem_essay_benchmark.csv`](stem_essay_benchmark.csv)
- **Contents:** 30 human-scored Grade 12 STEM student responses across `q11` (Cellular Respiration, 4 pts), `q12` (Osmosis, 4 pts), and `q13` (Photoreceptor Transduction, 5 pts), aligned with [`../rubrics/stem_rubrics.json`](../rubrics/stem_rubrics.json).
- **Use:** Directly evaluated in `notebooks/04_essay_scoring_deberta.ipynb` and testable live against `POST /score-heavy`.

## 3. Real Raspberry Pi Camera Crops (`export_pi_crops.py`)
Run on the Raspberry Pi or laptop against real scanned sheets in `edge/data/captures/`:
```bash
python datasets/export_pi_crops.py --captures-dir edge/data/captures --out-dir datasets/pi_samples
```
This slices `q11`, `q12`, `q13` handwritten crops and generates `datasets/pi_samples/labels.csv` so your team can record ground-truth text and scores for real camera accuracy proof.
