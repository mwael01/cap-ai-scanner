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


def train(dataset: Path, output: Path, epochs: int, seed: int, max_steps: int) -> None:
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
    validation = audit(dataset)
    output.mkdir(parents=True)
    write_json(output / "dataset-audit.json", validation)
    set_seed(seed)
    rows = {
        name: read_jsonl(dataset / f"grading/{name}.jsonl")
        for name in ("train", "validation", "test")
    }
    model_id = "sentence-transformers/all-MiniLM-L6-v2"
    revision = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
    model = SentenceTransformer(model_id, revision=revision, device="cuda")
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
        return np.clip(np.sum(student * reference, axis=1), 0, 1).tolist()

    baseline = score_metrics(
        [r["score"] for r in rows["validation"]], predict(rows["validation"])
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
        gradient_accumulation_steps=2,
        learning_rate=2e-5,
        warmup_ratio=0.1,
        fp16=True,
        eval_strategy="epoch",
        save_strategy="epoch",
        save_total_limit=2,
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        report_to="none",
        seed=seed,
        data_seed=seed,
        logging_steps=10,
        max_steps=max_steps,
    )
    trainer = SentenceTransformerTrainer(
        model=model,
        args=arguments,
        train_dataset=datasets["train"],
        eval_dataset=datasets["validation"],
        loss=losses.CosineSimilarityLoss(model),
        callbacks=[EarlyStoppingCallback(early_stopping_patience=2)],
    )
    started = perf_counter()
    trainer.train()
    training_seconds = perf_counter() - started
    # Test is read by the trainer only here, after checkpoint selection on validation.
    predicted = predict(rows["test"])
    gold = [r["score"] for r in rows["test"]]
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
                    gold_bins, pred_bins, labels=list(range(13)), weights="quadratic"
                )
            ),
            "confusion_matrix": confusion_matrix(
                gold_bins, pred_bins, labels=list(range(13))
            ).tolist(),
            "confusion_matrix_labels": [i / 4 for i in range(13)],
            "seed": seed,
            "epochs_requested": epochs,
            "run_type": "smoke" if max_steps > 0 else "synthetic_bootstrap",
            "scoring_scope": (
                "semantic encoder only; hybrid keywords/penalties not evaluated"
            ),
            "human_evaluation_required": True,
            "design_requirement_proven": False,
        }
    )
    write_json(output / "essay_eval_metrics.json", metrics)
    write_json(output / "training-log.json", trainer.state.log_history)
    write_json(
        output / "test-predictions.json",
        [
            {"id": r["id"], "gold": r["score"], "predicted": p}
            for r, p in zip(rows["test"], predicted, strict=True)
        ],
    )
    model.save_pretrained(str(output / "sbert"))
    learning_curves(output)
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
    texts = [r["student_answer"] for r in rows["validation"][:8]]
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
            "synthetic_only": True,
            "human_evaluation_required": True,
        },
    )
    print(json.dumps(metrics, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--seed", type=int, default=2027)
    parser.add_argument("--max-steps", type=int, default=-1)
    args = parser.parse_args()
    train(args.dataset, args.output, args.epochs, args.seed, args.max_steps)


if __name__ == "__main__":
    main()
