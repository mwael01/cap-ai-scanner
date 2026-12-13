"""Colab TrOCR-small training, CER/WER evaluation and checked ONNX export."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from time import perf_counter

from cap_training.audit import audit
from cap_training.generate import read_jsonl, write_json
from cap_training.plots import learning_curves
from cap_training.real_papers import PILOT_SCHEMA, SCHEMA
from cap_training.real_papers import audit as audit_papers


def decode_export(directory: Path, image_path: Path) -> str:
    """Mirror the current backend's encoder + uncached greedy decoder contract."""
    import numpy as np
    import onnxruntime as ort
    from PIL import Image
    from transformers import TrOCRProcessor

    processor = TrOCRProcessor.from_pretrained(directory, local_files_only=True)
    encoder = ort.InferenceSession(
        str(directory / "encoder_model.onnx"), providers=["CPUExecutionProvider"]
    )
    decoder = ort.InferenceSession(
        str(directory / "decoder_model.onnx"), providers=["CPUExecutionProvider"]
    )
    names = {i.name for i in decoder.get_inputs()}
    if not names <= {"input_ids", "encoder_hidden_states", "encoder_attention_mask"}:
        raise RuntimeError(f"Export requires inputs unsupported by backend: {names}")
    with Image.open(image_path) as image:
        pixels = processor(
            images=image.convert("RGB"), return_tensors="np"
        ).pixel_values.astype(np.float32)
    hidden = encoder.run(None, {encoder.get_inputs()[0].name: pixels})[0]
    generation = json.loads((directory / "generation_config.json").read_text())
    generated = [generation["decoder_start_token_id"]]
    eos = generation["eos_token_id"]
    eos_ids = eos if isinstance(eos, list) else [eos]
    for _ in range(64):
        feed = {
            "input_ids": np.array([generated], np.int64),
            "encoder_hidden_states": hidden,
        }
        if "encoder_attention_mask" in names:
            feed["encoder_attention_mask"] = np.ones(hidden.shape[:2], np.int64)
        token = int(decoder.run(None, feed)[0][0, -1].argmax())
        generated.append(token)
        if token in eos_ids:
            break
    return processor.tokenizer.decode(generated, skip_special_tokens=True).strip()


def train(
    dataset: Path,
    output: Path,
    epochs: int,
    seed: int,
    max_steps: int,
    initial: Path | None = None,
) -> None:
    import albumentations as A
    import jiwer
    import numpy as np
    import torch
    from PIL import Image
    from torch.utils.data import Dataset
    from transformers import (
        EarlyStoppingCallback,
        Seq2SeqTrainer,
        Seq2SeqTrainingArguments,
        TrOCRProcessor,
        VisionEncoderDecoderModel,
        default_data_collator,
        set_seed,
    )

    if not torch.cuda.is_available():
        raise RuntimeError("Select a Colab T4 GPU runtime before training")
    if output.exists():
        raise ValueError(
            "Use a new output directory to preserve previous training runs"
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
    model_id = "microsoft/trocr-small-handwritten"
    revision = "b4648cfa171985a6745f37ddd637e98c0da958ac"
    processor = TrOCRProcessor.from_pretrained(
        str(initial) if initial else model_id, revision=None if initial else revision
    )
    model = VisionEncoderDecoderModel.from_pretrained(
        str(initial) if initial else model_id, revision=None if initial else revision
    )
    # Keep the checkpoint's start and stop tokens through training and ONNX decoding.
    model.config.decoder_start_token_id = model.generation_config.decoder_start_token_id
    model.config.pad_token_id = processor.tokenizer.pad_token_id
    model.config.eos_token_id = model.generation_config.eos_token_id
    model.generation_config.pad_token_id = processor.tokenizer.pad_token_id
    model.generation_config.max_length = 65
    model.generation_config.num_beams = 1
    model.generation_config.do_sample = False
    model.decoder.config.use_cache = False
    training_splits = ("train",) if real else ("train", "validation")
    rows = {
        split: read_jsonl(dataset / f"ocr/{split}.jsonl") for split in training_splits
    }
    transforms = A.Compose(
        [
            A.RandomBrightnessContrast(
                brightness_limit=0.08, contrast_limit=0.08, p=0.3
            ),
            *(
                [A.Affine(scale=(0.96, 1.0), rotate=(-0.4, 0.4), fill=255, p=0.4)]
                if initial
                else []
            ),
            A.GaussianBlur(blur_limit=(3, 3), p=0.2),
        ],
        seed=seed,
    )

    class Lines(Dataset):
        def __init__(self, items: list[dict], augment: bool = False) -> None:
            self.items, self.augment = items, augment
            # Refuse label truncation; it would teach the wrong transcription.
            for row in items:
                if len(processor.tokenizer(row["text"]).input_ids) > 64:
                    raise ValueError(f"OCR label exceeds decoder budget: {row['id']}")

        def __len__(self) -> int:
            return len(self.items)

        def __getitem__(self, index: int) -> dict:
            row = self.items[index]
            with Image.open(dataset / row["image"]) as image:
                rgb = np.asarray(image.convert("RGB"))
            if self.augment:
                rgb = transforms(image=rgb)["image"]
            pixels = processor(
                images=Image.fromarray(rgb), return_tensors="pt"
            ).pixel_values[0]
            labels = processor.tokenizer(
                row["text"],
                padding="max_length",
                max_length=64,
                truncation=False,
                return_tensors="pt",
            ).input_ids[0]
            labels[labels == processor.tokenizer.pad_token_id] = -100
            return {"pixel_values": pixels, "labels": labels}

    def compute_metrics(prediction) -> dict:
        ids = prediction.predictions
        if isinstance(ids, tuple):
            ids = ids[0]
        predicted = processor.batch_decode(
            np.where(ids < 0, processor.tokenizer.pad_token_id, ids),
            skip_special_tokens=True,
        )
        labels = np.where(
            prediction.label_ids == -100,
            processor.tokenizer.pad_token_id,
            prediction.label_ids,
        )
        references = processor.batch_decode(labels, skip_special_tokens=True)
        return {
            "cer": float(jiwer.cer(references, predicted)),
            "wer": float(jiwer.wer(references, predicted)),
            "exact_line_accuracy": sum(
                a.strip() == b.strip()
                for a, b in zip(references, predicted, strict=True)
            )
            / len(references),
        }

    arguments = Seq2SeqTrainingArguments(
        output_dir=str(output / "checkpoints"),
        num_train_epochs=epochs,
        per_device_train_batch_size=4,
        per_device_eval_batch_size=4,
        gradient_accumulation_steps=2 if initial else 4,
        learning_rate=2e-5,
        warmup_ratio=0.1,
        fp16=not pilot,
        predict_with_generate=True,
        generation_max_length=65,
        generation_num_beams=1,
        eval_strategy="no" if real else "epoch",
        save_strategy="no" if initial else "epoch",
        save_total_limit=2,
        load_best_model_at_end=not real,
        metric_for_best_model="cer",
        greater_is_better=False,
        report_to="none",
        seed=seed,
        data_seed=seed,
        logging_steps=1 if real else 10,
        dataloader_num_workers=0,
        remove_unused_columns=False,
        max_steps=max_steps,
    )
    trainer = Seq2SeqTrainer(
        model=model,
        args=arguments,
        train_dataset=Lines(rows["train"], augment=True),
        eval_dataset=None if real else Lines(rows["validation"]),
        data_collator=default_data_collator,
        processing_class=processor,
        compute_metrics=compute_metrics,
        callbacks=[] if real else [EarlyStoppingCallback(early_stopping_patience=2)],
    )
    baseline = (
        None
        if real
        else {
            **trainer.evaluate(Lines(rows["validation"][:64])),
            "sample_count": min(64, len(rows["validation"])),
        }
    )
    started = perf_counter()
    trainer.train()
    elapsed = perf_counter() - started
    if pilot:
        metrics = {
            "run_type": PILOT_SCHEMA,
            "model_id": model_id,
            "base_model_revision": revision,
            "training_seconds": elapsed,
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
        test = read_jsonl(dataset / "ocr/test.jsonl")
        predicted = trainer.predict(Lines(test))
        metrics = {
            **predicted.metrics,
            "model_id": model_id,
            "base_model_revision": revision,
            "training_seconds": elapsed,
            "baseline_validation_subset": baseline,
            "evaluation_scope": (
                "reviewed_lines_from_held_out_students"
                if real
                else "synthetic_font_rendering_not_human_handwriting"
            ),
            "human_evaluation_required": not real,
            "test_students_with_transcribed_lines": (
                len({row["paper"] for row in test}) if real else None
            ),
            "eligible_for_real_accuracy_claim": False,
            "design_requirement_proven": False,
            "seed": seed,
            "run_type": SCHEMA
            if real
            else ("smoke" if max_steps > 0 else "synthetic_bootstrap"),
        }
        write_json(output / "trocr_eval_metrics.json", metrics)
        decoded = processor.batch_decode(
            predicted.predictions, skip_special_tokens=True
        )
        write_json(
            output / "test-predictions.json",
            [
                {"id": row["id"], "reference": row["text"], "predicted": text}
                for row, text in zip(test, decoded, strict=True)
            ],
        )
    write_json(output / "training-log.json", trainer.state.log_history)
    saved = output / "trocr"
    trainer.save_model(str(saved))
    processor.save_pretrained(saved)
    model.generation_config.save_pretrained(saved)
    learning_curves(output, real=real)
    export_ocr(
        model,
        processor,
        output,
        dataset,
        rows["train" if real else "validation"][:3],
        model_id,
        not real,
        not real or pilot,
    )
    print(json.dumps(metrics, indent=2))


def export_ocr(
    model,
    processor,
    output: Path,
    dataset: Path,
    samples: list[dict],
    model_id: str,
    synthetic: bool,
    needs_review: bool,
) -> None:
    import torch
    from PIL import Image

    saved = output / "trocr"
    # Uncached export matches the service's two-session decoder, not a cached
    # decoder whose extra past-key inputs the service does not currently support.
    onnx_dir = output / "trocr-onnx"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "optimum.exporters.onnx",
            "--model",
            str(saved),
            "--task",
            "image-to-text",
            "--opset",
            "17",
            str(onnx_dir),
        ],
        check=True,
    )
    processor.save_pretrained(onnx_dir)
    model.generation_config.save_pretrained(onnx_dir)
    model.eval().to("cuda")
    parity = []
    for row in samples:
        path = dataset / row["image"]
        with Image.open(path) as image:
            pixels = processor(
                images=image.convert("RGB"), return_tensors="pt"
            ).pixel_values.to("cuda")
        with torch.no_grad():
            ids = model.generate(pixels, max_length=65, num_beams=1, do_sample=False)
        expected = processor.batch_decode(ids, skip_special_tokens=True)[0].strip()
        actual = decode_export(onnx_dir, path)
        parity.append(
            {
                "id": row["id"],
                "pytorch": expected,
                "onnx": actual,
                "equal": expected == actual,
            }
        )
    write_json(
        output / "onnx-parity.json",
        {
            "samples": parity,
            "status": "pass" if all(p["equal"] for p in parity) else "fail",
        },
    )
    if not all(p["equal"] for p in parity):
        raise RuntimeError(
            "ONNX/PyTorch decoding differs; inspect parity report before deployment"
        )
    write_json(
        onnx_dir / "training-provenance.json",
        {
            "model_id": model_id,
            "synthetic_only": synthetic,
            "human_evaluation_required": needs_review,
            "decoder_start_token_id": model.generation_config.decoder_start_token_id,
            "eos_token_id": model.generation_config.eos_token_id,
            "maximum_decode_steps": 64,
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
