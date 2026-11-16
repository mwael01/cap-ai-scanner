# Synthetic dataset bootstrap and Colab handoff

Prepared on 2026-11-16 after the user authorized beginning model training and
requested generated datasets while real exam examples were unavailable. The user
will execute the GPU training in Colab. The user explicitly prohibited model
training on this machine; local work is limited to lightweight dataset generation,
auditing, packaging and static notebook checks. This work does not change the deployed Pi
service, student database, cloud weights or existing verification evidence.

The runnable instructions and dataset contract are in
[notebooks/README.md](../notebooks/README.md).

## Delivered

- **6,000 synthetic rubric answers** across 30 STEM question families, with
  criterion-level evidence, proposed scores and feedback. The 4,000/1,000/1,000
  train/validation/test partitions are grouped by question family. Five answer
  categories are balanced within each partition.
- **3,000 synthetic handwriting-style OCR images**, split 2,100/450/450. Six
  licensed font families simulate styles; held-out font families and transcriptions
  do not appear in training. Controlled image degradations provide bootstrap
  variation, not a physical camera calibration claim.
- Reproducible generation, a file/provenance/leakage auditor, a teacher-review CSV,
  an image contact sheet, and downloadable dataset/Colab bundle ZIPs with hashes.
- Two executable Colab entry notebooks replacing previous placeholders: TrOCR-small
  fine-tuning and SBERT/MiniLM semantic scoring, with validation checkpoint selection,
  test diagnostics, actual learning curves and ONNX parity checks after execution.
- A separate `notebooks/pyproject.toml` and `uv.lock`. Heavy training dependencies
  are an explicit `train` extra for Colab, never a Pi dependency.

## Evidence boundary

All rows are marked synthetic and unreviewed. Proposed scores come from authored
compositional rubric states, not independent teacher grading. Fonts are not human
handwriting. The audit verifies construction, integrity and split separation; it
cannot validate the science rubric, human language diversity, OCR accuracy or the
project's >=85% grading target. Every generated manifest and training metric marks
real-accuracy eligibility false. No model metrics or learning curves were fabricated.

The semantic training target is normalized rubric points. Its reported accuracy
band is explicitly **within 0.5 point on a three-point rubric**, not within one
whole point. These are model-only diagnostics, not final hybrid grading metrics.
The current dataset does not establish robust long-essay grading.

Human-scored public data and project-specific teacher-scored responses/real crops
remain necessary for the next stage. Keep human writers/student responses and
question families separated across evaluation splits. Keep a final real test set
untouched during training and hyperparameter selection, and evaluate the full
OCR-to-rubric grading service plus CPU/network latency before exhibition claims.

This host has no available CUDA GPU. The training scripts/notebooks have not yet
executed a GPU training or ONNX export run; that is the Colab handoff. No trained
checkpoint is being claimed or installed. `02_omr_benchmark_and_calibration.ipynb`
remains separate: local bubble OMR is deterministic and does not need neural-model
training for this workflow.

## Generation verification

The final dataset passed its full checksum, criterion-state/score, parent-lineage,
question-family, transcription and font-family audit with zero detected cross-split
leaks. Ten lightweight tests pass, including seeded byte reproducibility and
rejection of corrupted files, invalid labels, cross-split lineage/fonts and false
real-accuracy eligibility. Notebook code cells pass Python syntax checks and have
no executed outputs. The OCR contact sheet was visually inspected.

Both downloadable archives pass ZIP CRC checks. The bundle includes source,
locked dependencies, font licenses, notebooks and the audited data, and excludes
virtual environments and environment secrets. This verification does not execute
any model training or neural inference. PyTorch, Transformers, Sentence
Transformers and ONNX Runtime are absent from the local dataset environment.
