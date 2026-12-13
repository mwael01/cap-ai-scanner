# Datasets and Colab training

Local execution is limited to dataset preparation, audits and packaging.
Run model training and export in a Colab GPU runtime.

## Reviewed scanner papers

Use [the reviewed-paper Colab notebook](05_reviewed_paper_cohort.ipynb) for the
physical assessment. [The collection and review instructions](../datasets/README.md#4-reviewed-scanner-papers)
describe how to assemble the input ZIP. Both models train for three fixed epochs
on the same 20 students. Their final checkpoints are evaluated on the other 10
students. The split uses whole papers, and ONNX parity uses training examples.

OCR results measure recognition on reviewed, segmented lines. The grading
results compare MiniLM's semantic scores from corrected human transcriptions
with teacher points on the same three assessment prompts. A full-system
evaluation would also need to measure line segmentation, OCR errors propagated
into grading, the backend's hybrid rubric rules, and scanner/service latency.

The same notebook also accepts `bio-pilot-data-private.zip`. This pilot uses
readable answers from students whose school ID contains `bio`. Its visual
transcriptions and draft rubric scores support three fixed training epochs.
The notebook reports training loss and ONNX parity on training examples.
The run requires a fresh student cohort for future independent evaluation.

The current dataset is a **synthetic bootstrap**, not teacher-reviewed grading
truth and not real handwriting. It cannot establish the project's >=85% grading
accuracy requirement. Train and inspect it first; use separate human-scored public
data and held-out real exam crops for the acceptance evaluation.

## Prepared data

`output/stem-synthetic-v1/` contains:

| Task | Train | Validation | Test | Total |
| --- | ---: | ---: | ---: | ---: |
| Rubric answers | 4,000 | 1,000 | 1,000 | 6,000 |
| OCR line images | 2,100 | 450 | 450 | 3,000 |

There are 30 question families, six each in Physics, Chemistry, Biology,
Mathematics and Computing. Each question has three draft one-point criteria.
Correct, partial, incorrect, explicitly contradictory and irrelevant answers are
balanced within each partition. A demonstrated criterion earns one point; a
missing, negated or misconception criterion earns zero. There is no extra hidden
contradiction penalty in these labels. Correct answers use combinations of authored
paraphrases; incorrect answers use explicit authored misconceptions. Scores are
constructed from those states, not predictions from a grading model.

Each answer records the question, reference answer, criterion evidence and points,
total points, category, feedback, synthetic provenance and `human_reviewed: false`.
`teacher-review.csv` leaves teacher scores, reviewer and reason blank for review.
Saving a completed review sheet does not automatically change the dataset or its
review status: reviewed data requires a separately versioned and audited release.

The OCR set renders English text using six OFL font families. Caveat, Kalam,
Patrick Hand and Handlee are training styles; Indie Flower is validation only;
Shadows Into Light is test only. Fonts and original licenses are bundled under
`assets/fonts/`, with upstream URLs and SHA-256 hashes. A font family is a
**synthetic style surrogate**, not a human writer identity. Images include mild
rotation, perspective, blur, shadow, JPEG compression and pixel noise. These are
simulated effects, not calibrated measurements of the physical camera.

Question families are split before answer generation. OCR lines inherit their
source answer's split. Identical normalized answers and rendered transcriptions
are prevented from crossing splits, and font families/bytes are separated too.
This reduces obvious leakage; formulaic synthetic data can still be much easier
than real student responses.

The dataset manifest contains file hashes, source hashes, seeds, split membership,
font provenance and explicit ineligibility for real-accuracy claims. The auditor
checks all payload hashes, criterion labels/evidence/totals, source lineage, split
separation, and image dimensions. These checks validate construction and integrity;
they do not replace scientific/content review by a teacher.

## Run in Colab

1. Upload either `03_trocr_handwriting_finetune.ipynb` or
   `04_essay_scoring_deberta.ipynb` to Google Colab.
2. Select **Runtime > Change runtime type > T4 GPU**.
3. Run the notebook and upload `output/colab-training-bundle.zip` when prompted.
4. Run the audit and then the training cell. Default: three epochs. A four-step
   smoke run is optional; use a new output directory for the full run.
5. Download the results archive. It contains checkpoints, actual training logs,
   test predictions, metric JSON, learning curves and ONNX parity results.

The bundle contains the data, source, fonts/licenses and `uv.lock`. Heavy packages
are installed into a separate Colab virtual environment using uv. Base models
are pinned to Hugging Face revisions in the training scripts. Nothing is installed
on the Raspberry Pi or automatically deployed/published.

Notebook subprocesses stream stdout/stderr into the cell and save full logs under
`/content/cap-training-bundle/logs/`. A failed command includes its last output in
the exception, so the underlying error is visible rather than only an exit code.

`04_essay_scoring_deberta.ipynb` retains its existing filename, but now trains
**SBERT/all-MiniLM-L6-v2**, an allowed project design option compatible with the
current backend's mean-pooled encoder. It trains answer/reference pairs against
normalized constructed rubric scores. Validation loss chooses the checkpoint;
test scores are measured only afterward. Metrics include MAE in points, agreement
within **0.5 point**, exact quarter-point agreement, QWK and a confusion matrix.
They measure the semantic encoder alone, not the final hybrid keyword/penalty
pipeline. This is short-answer bootstrapping, not validated long-essay scoring.

The TrOCR notebook trains `microsoft/trocr-small-handwritten`, reports CER, WER
and exact line accuracy, and holds out both text/question families and font styles.
It refuses label truncation. Its single-beam generation and uncached ONNX export
use the source checkpoint's start and stop tokens, which the backend reads from
the exported generation configuration.
This is an explicit fine-tuning setup; no already-trained weights are included.

Check the embedding and decoding parity reports before deploying any ONNX export.

## Reproduce locally

```bash
# Only lightweight generation packages are installed by default.
cd notebooks
uv sync --locked
uv run --locked --no-sync python -m cap_training.generate
uv run --locked --no-sync python -m cap_training.audit output/stem-synthetic-v1
uv run --locked --extra test python -m unittest discover -s tests -v
uv run --locked --no-sync python -m cap_training.build_notebooks
uv run --locked --no-sync python -m cap_training.package
```

Generation refuses a nonempty output directory, preserving earlier evidence.
Use `--output output/another-run --seed 2027` for another run. Defaults produce the
counts above. `--per-topic` and `--ocr-images` allow smaller experiments. Exact
rendered bytes should be compared using the same locked Python/package environment.
Training entry points require `uv sync --locked --extra train` and a CUDA GPU;
do not install that extra in `edge/`.

The `test` extra adds Matplotlib for tiny plotting regression fixtures; it does
not install neural training frameworks or run model training. Colab child
processes force `MPLBACKEND=Agg`, and plotting selects it before importing
Matplotlib, avoiding inheritance of Colab's notebook-only inline backend.
For an already uploaded bundle, run `import os; os.environ["MPLBACKEND"] = "Agg"`
in a Colab cell before launching the training subprocess again. Keep failed run
folders: the grader saves its checkpoint and metrics before drawing the plots.
The grader's export check reads `Pooling.get_config_dict()` and accepts both
legacy boolean settings and the current `pooling_mode` setting. It requires
mean-only pooling without forcing attributes on the library's class.

## Design references

- [TrOCR paper](https://arxiv.org/abs/2109.10282): synthetic pretraining and
  human-labeled fine-tuning are distinct stages.
- [TrOCR-small model card](https://huggingface.co/microsoft/trocr-small-handwritten).
- [Sentence Transformers training](https://sbert.net/docs/sentence_transformer/training_overview.html)
  and [similarity losses](https://sbert.net/docs/sentence_transformer/loss_overview.html).
- [Optimum ONNX export](https://huggingface.co/docs/optimum-onnx/onnx/usage_guides/export_a_model).
- [Google Fonts sources and licenses](https://github.com/google/fonts/tree/main/ofl).
