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

## 4. Reviewed scanner papers

The Supabase collector retrieves the latest complete physical scan submission
per linked student for a single exam. It verifies the recorded SHA-256 for each
downloaded scan page and answer crop and uses the paper's actual question IDs.
The Biology packet uses `q9`, `q10` and `q11`. Its rubric IDs are resolved by
matching the question prompt and maximum points.

```bash
# Repository root. Choose a fresh local output directory for each collection.
python datasets/collect_paper_corpus.py --exam f58d4dead6334497bbd87100f27d16c8 --out output/biology-paper-collection
cd notebooks
uv sync --locked
uv run --locked --no-sync python -m cap_training.real_papers review ../output/biology-paper-collection
```

In `answer-review.csv`, set each status to `answered` or `blank`, enter the
teacher's points, and record the reviewer. Blank answers receive zero. In
`line-review.csv`, transcribe each handwritten line verbatim with status
`text`. Give ruled lines and other non-answer segments status `ignore`.
Check every candidate against its full answer crop for missed or merged writing.

```bash
# From notebooks/ after all 30 distinct papers are collected and reviewed.
uv run --locked --no-sync python -m cap_training.real_papers build ../output/biology-paper-collection ../output/reviewed-paper-cohort
uv run --locked --no-sync python -m cap_training.real_papers audit ../output/reviewed-paper-cohort
uv run --locked --no-sync python -c "import shutil; shutil.make_archive('../output/reviewed-paper-cohort', 'zip', '../output/reviewed-paper-cohort')"
```

The audited ZIP contains segmented line images and reviewed labels under
pseudonymous paper codes. Keep the collected page scans and review files under
local `output/`. The grouping audit checks all 30 students and rejects identical
line images found in both splits. Keep the built cohort fixed across model runs.

Upload `cap-training-code.zip` and `reviewed-paper-cohort.zip` to Colab, then
execute the reviewed-paper notebook. The notebook prints the results archive
path for download.

```bash
# Repository root.
colab new -s cap-paper-training --gpu T4
colab upload -s cap-paper-training output/cap-training-code.zip /content/cap-training-code.zip
colab upload -s cap-paper-training output/reviewed-paper-cohort.zip /content/reviewed-paper-cohort.zip
colab exec -s cap-paper-training --timeout 720 --env CAP_COLAB_CLI=1 -f notebooks/05_reviewed_paper_cohort.ipynb
```

For the BIO training-only pilot, pass `--student-code-contains bio` to the
collector. In the local collection, record visually checked, single-line
labels in `ocr-transcriptions.txt` as `paper number|question|line|text`. Record
draft rubric points in `draft-rubric-scores.txt` as
`paper number|question|points|answer`. An empty answer field joins the reviewed
OCR lines for that question. Omit unreadable answers and ambiguous OCR lines.
Use three-digit paper numbers matching the collector output.

From `notebooks/`, run
`uv run --locked --no-sync python -m cap_training.real_papers build-bio-pilot <collection> <dataset>`
and zip the contents of the resulting dataset folder as
`bio-pilot-data-private.zip`. Upload that private ZIP in place of
`reviewed-paper-cohort.zip` for the pilot.
