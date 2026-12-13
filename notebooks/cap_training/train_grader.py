"""Colab GPU fine-tuning of the backend-compatible MiniLM/SBERT rubric encoder."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from time import perf_counter

from cap_training.audit import audit
from cap_training.generate import read_jsonl, write_json
from cap_training.metrics import score_metrics
from cap_training.plots import learning_curves
from cap_training.real_papers import PILOT_SCHEMA, SCHEMA
from cap_training.real_papers import audit as audit_papers


def validate_export_pooling(config: dict) -> None:
    """Accept only mean pooling using the saved configuration across ST versions."""
    if "pooling_mode" in config:
        mode = config["pooling_mode"]
        modes = (mode,) if isinstance(mode, str) else mode
        supported = isinstance(modes, (tuple, list)) and tuple(modes) == ("mean",)
    else:
        supported = config.get("pooling_mode_mean_tokens") is True and not any(
            config.get(key, False)
            for key in (
                "pooling_mode_cls_token",
                "pooling_mode_max_tokens",
                "pooling_mode_mean_sqrt_len_tokens",
                "pooling_mode_weightedmean_tokens",
                "pooling_mode_lasttoken",
            )
        )
    if not supported:
        raise RuntimeError("Backend only supports this export's mean-token pooling")


def train(
    dataset: Path,
    output: Path,
    epochs: int,
    seed: int,
    max_steps: int,
    initial: Path | None = None,
) -> None:
    # Training-only imports remain outside edge/ and the dataset generation env.
    import numpy as np
    import torch
    from datasets import Dataset
    from sentence_transformers import (
        SentenceTransformer,
        SentenceTransformerTrainer,
        SentenceTransformerTrainingArguments,
        losses,
    )
    from sklearn.metrics import cohen_kappa_score, confusion_matrix
    from transformers import EarlyStoppingCallback, set_seed

    if not torch.cuda.is_available():
        raise RuntimeError("Select a Colab T4 GPU runtime before training")
    if output.exists():
        raise ValueError(
            "Use a new run output directory; retain previous model evidence"
        )
    schema = json.loads((dataset / "manifest.json").read_text()).get("schema")
    pilot = schema == PILOT_SCHEMA
    real = schema in {SCHEMA, PILOT_SCHEMA}
    if initial and not pilot:
        raise ValueError("Continuation requires the BIO pilot data")
    if real and max_steps > 0:
        raise ValueError("Use full fixed epochs for the reviewed cohort")
    validation = audit_papers(dataset) if real else audit(dataset)
    output.mkdir(parents=True)
    write_json(output / "dataset-audit.json", validation)
    set_seed(seed)
    training_splits = ("train",) if real else ("train", "validation")
    rows = {
        name: read_jsonl(dataset / f"grading/{name}.jsonl") for name in training_splits
    }
    model_id = "sentence-transformers/all-MiniLM-L6-v2"
    revision = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
    model = SentenceTransformer(
        str(initial) if initial else model_id,
        revision=None if initial else revision,
        device="cuda",
    )
    model.max_seq_length = 256  # Matches backend/app/ml/grader.py.

    def predict(items: list[dict]) -> list[float]:
        student = model.encode(
            [r["student_answer"] for r in items],
            batch_size=32,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        reference = model.encode(
            [r["reference_answer"] for r in items],
            batch_size=32,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        scores = np.clip(np.sum(student * reference, axis=1), 0, 1).tolist()
        if real:
            scores = [
                score if row["student_answer"] else 0.0
                for score, row in zip(scores, items, strict=True)
            ]
        return scores

    baseline = (
        None
        if real
        else score_metrics(
            [r["score"] for r in rows["validation"]], predict(rows["validation"])
        )
    )
    datasets = {
        split: Dataset.from_dict(
            {
                "sentence1": [r["student_answer"] for r in items],
                "sentence2": [r["reference_answer"] for r in items],
                "score": [r["score"] for r in items],
            }
        )
        for split, items in rows.items()
    }
    arguments = SentenceTransformerTrainingArguments(
        output_dir=str(output / "checkpoints"),
        num_train_epochs=epochs,
        per_device_train_batch_size=16,
        per_device_eval_batch_size=32,
        gradient_accumulation_steps=1 if initial else 2,
        learning_rate=1e-5 if initial else 2e-5,
        warmup_ratio=0.1,
        fp16=True,
        eval_strategy="no" if real else "epoch",
        save_strategy="no" if initial else "epoch",
        save_total_limit=2,
        load_best_model_at_end=not real,
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        report_to="none",
        seed=seed,
        data_seed=seed,
        logging_steps=1 if real else 10,
        max_steps=max_steps,
    )
    trainer = SentenceTransformerTrainer(
        model=model,
        args=arguments,
        train_dataset=datasets["train"],
        eval_dataset=datasets.get("validation"),
        loss=losses.CosineSimilarityLoss(model),
        callbacks=[] if real else [EarlyStoppingCallback(early_stopping_patience=2)],
    )
    started = perf_counter()
    trainer.train()
    training_seconds = perf_counter() - started
    if pilot:
        metrics = {
            "run_type": PILOT_SCHEMA,
            "model_id": model_id,
            "base_model_revision": revision,
            "training_seconds": training_seconds,
            "train_records": len(rows["train"]),
            "train_students_with_records": len({row["paper"] for row in rows["train"]}),
            "label_provenance": "visual transcriptions and draft rubric scores",
            "teacher_approved": False,
            "held_out_evaluation": "deferred",
            "initial_checkpoint": str(initial) if initial else None,
            "optimizer_steps": trainer.state.global_step,
            "final_train_loss": trainer.state.log_history[-1]["train_loss"],
        }
        write_json(output / "pilot-training-metrics.json", metrics)
    else:
        # Read test answers after training and checkpoint selection.
        test = read_jsonl(dataset / "grading/test.jsonl")
        predicted = predict(test)
        gold = [r["score"] for r in test]
        metrics = score_metrics(gold, predicted)
        gold_bins = np.rint(np.array(gold) * 12).astype(int)
        pred_bins = np.rint(np.array(predicted) * 12).astype(int)
        metrics.update(
            {
                "model_id": model_id,
                "base_model_revision": revision,
                "training_seconds": training_seconds,
                "validation_before_training": baseline,
                "quadratic_weighted_kappa": float(
                    cohen_kappa_score(
                        gold_bins,
                        pred_bins,
                        labels=list(range(13)),
                        weights="quadratic",
                    )
                ),
                "confusion_matrix": confusion_matrix(
                    gold_bins, pred_bins, labels=list(range(13))
                ).tolist(),
                "confusion_matrix_labels": [i / 4 for i in range(13)],
                "seed": seed,
                "epochs_requested": epochs,
                "run_type": SCHEMA
                if real
                else ("smoke" if max_steps > 0 else "synthetic_bootstrap"),
                "scoring_scope": (
                    "semantic encoder only; hybrid keywords/penalties not evaluated"
                ),
                "human_evaluation_required": True,
                "design_requirement_proven": False,
            }
        )
        if real:
            maxima = [row["max_points"] for row in test]
            errors = [
                abs(a - b) * maximum
                for a, b, maximum in zip(gold, predicted, maxima, strict=True)
            ]
            kappa = metrics["quadratic_weighted_kappa"]
            metrics.update(
                {
                    "evaluation_scope": "held_out_students_on_shared_prompts",
                    "human_evaluation_required": False,
                    "test_student_count": len({r["paper"] for r in test}),
                    "mae_points": sum(errors) / len(errors),
                    "within_half_point_accuracy": sum(e <= 0.5 + 1e-9 for e in errors)
                    / len(errors),
                    "quadratic_weighted_kappa": kappa if np.isfinite(kappa) else None,
                    "confusion_matrix_labels": [i / 12 for i in range(13)],
                    "confusion_matrix_scale": "normalized",
                }
            )
            del metrics["max_points"], metrics["exact_quarter_point_accuracy"]
        write_json(output / "essay_eval_metrics.json", metrics)
        write_json(
            output / "test-predictions.json",
            [
                {
                    "id": r["id"],
                    "gold": r["score"],
                    "predicted": p,
                    "max_points": r.get("max_points", 3),
                }
                for r, p in zip(test, predicted, strict=True)
            ],
        )
    write_json(output / "training-log.json", trainer.state.log_history)
    model.save_pretrained(str(output / "sbert"))
    learning_curves(output, real=real)
    texts = [r["student_answer"] for r in rows["train" if real else "validation"][:8]]
    export_encoder(model, output, dataset, model_id, texts, not real, not real or pilot)
    print(json.dumps(metrics, indent=2))


def export_encoder(
    model,
    output: Path,
    dataset: Path,
    model_id: str,
    texts: list[str],
    synthetic: bool,
    needs_review: bool,
) -> None:
    import numpy as np
    import torch

    # Export the trained transformer, not the untrained source checkpoint. Runtime
    # performs attention-mask mean pooling + normalization, just like this model.
    modules = list(model._modules.values())
    if [type(m).__name__ for m in modules] not in (
        ["Transformer", "Pooling", "Normalize"],
        ["Transformer", "Pooling"],
    ):
        raise RuntimeError(
            "Embedding architecture differs from the backend mean-pooling contract"
        )
    pooling = modules[1]
    validate_export_pooling(pooling.get_config_dict())
    encoder_dir = output / "hf-encoder"
    model[0].auto_model.save_pretrained(encoder_dir)
    model.tokenizer.save_pretrained(encoder_dir)
    model.to("cpu")
    torch.cuda.empty_cache()
    onnx_dir = output / "grader-onnx"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "optimum.exporters.onnx",
            "--model",
            str(encoder_dir),
            "--task",
            "feature-extraction",
            "--opset",
            "17",
            str(onnx_dir),
        ],
        check=True,
    )
    model.tokenizer.save_pretrained(onnx_dir)
    import onnxruntime as ort

    session = ort.InferenceSession(
        str(onnx_dir / "model.onnx"), providers=["CPUExecutionProvider"]
    )
    tokens = model.tokenizer(
        texts, padding=True, truncation=True, max_length=256, return_tensors="np"
    )
    hidden = session.run(
        None, {i.name: tokens[i.name].astype(np.int64) for i in session.get_inputs()}
    )[0]
    mask = tokens["attention_mask"][..., None]
    pooled = (hidden * mask).sum(axis=1) / mask.sum(axis=1)
    pooled /= np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-8)
    expected = model.encode(texts, normalize_embeddings=True)
    error = float(np.abs(expected - pooled).max())
    if not np.allclose(expected, pooled, atol=1e-4, rtol=1e-3):
        raise RuntimeError(f"ONNX embedding parity failed: max error {error}")
    write_json(
        output / "onnx-parity.json",
        {
            "status": "pass",
            "max_absolute_embedding_error": error,
            "samples": len(texts),
        },
    )
    write_json(
        onnx_dir / "training-provenance.json",
        {
            "dataset_manifest_sha256": __import__("hashlib")
            .sha256((dataset / "manifest.json").read_bytes())
            .hexdigest(),
            "model_id": model_id,
            "synthetic_only": synthetic,
            "human_evaluation_required": needs_review,
        },
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--seed", type=int, default=2027)
    parser.add_argument("--max-steps", type=int, default=-1)
    parser.add_argument("--initial", type=Path)
    args = parser.parse_args()
    train(
        args.dataset, args.output, args.epochs, args.seed, args.max_steps, args.initial
    )


if __name__ == "__main__":
    main()
