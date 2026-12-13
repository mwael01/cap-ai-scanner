"""Continue the BIO OCR pilot and measure transcription fit on training lines."""

import argparse
from pathlib import Path

import jiwer
import torch
from PIL import Image
from transformers import TrOCRProcessor, VisionEncoderDecoderModel, set_seed

from cap_training.generate import read_jsonl, write_json
from cap_training.real_papers import PILOT_SCHEMA, audit
from cap_training.train_ocr import export_ocr


def train(
    data: Path, initial: Path, output: Path, epochs: int, decoder_only: bool = False
) -> None:
    report = audit(data)
    if report["schema"] != PILOT_SCHEMA or epochs < 1:
        raise ValueError("Expected BIO pilot data and positive epochs")
    output.mkdir(parents=True)
    set_seed(2027)
    rows = read_jsonl(data / "ocr/train.jsonl")
    processor = TrOCRProcessor.from_pretrained(initial)
    model = VisionEncoderDecoderModel.from_pretrained(initial).cuda()
    # Keep dropout disabled for deterministic fitting and greedy decoding.
    model.eval()
    texts = [row["text"] for row in rows]
    images = []
    for row in rows:
        with Image.open(data / row["image"]) as image:
            images.append(image.convert("RGB"))
    pixels = processor(images=images, return_tensors="pt").pixel_values.cuda()
    labels = processor.tokenizer(
        texts, padding=True, return_tensors="pt"
    ).input_ids.cuda()
    if labels.size(1) > 64:
        raise ValueError("Transcription exceeds decoder budget")
    labels[labels == processor.tokenizer.pad_token_id] = -100

    @torch.no_grad()
    def measure(epoch: int) -> tuple[dict, list[str]]:
        predictions = []
        for batch in pixels.split(8):
            ids = model.generate(batch, num_beams=1, do_sample=False, max_length=65)
            predictions.extend(
                t.strip() for t in processor.batch_decode(ids, skip_special_tokens=True)
            )
        metrics = dict(
            epoch=epoch,
            cer=jiwer.cer(texts, predictions),
            wer=jiwer.wer(texts, predictions),
            exact=sum(a == b for a, b in zip(texts, predictions, strict=True)),
        )
        print(metrics, flush=True)
        return metrics, predictions

    if decoder_only:
        model.encoder.requires_grad_(False)
        with torch.no_grad():
            hidden = torch.cat(
                [model.encoder(batch).last_hidden_state for batch in pixels.split(8)]
            )
    optimizer = torch.optim.AdamW(model.parameters(), lr=2e-5 if decoder_only else 1e-5)
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(
        optimizer, epochs, eta_min=1e-6
    )
    best = None
    history = []
    for epoch in range(epochs + 1):
        if epoch:
            for index in torch.randperm(len(rows), device="cuda").split(8):
                optimizer.zero_grad(set_to_none=True)
                target = labels[index]
                target = target[:, : int((target != -100).sum(1).max())]
                inputs = (
                    {"encoder_outputs": (hidden[index],)}
                    if decoder_only
                    else {"pixel_values": pixels[index]}
                )
                loss = model(**inputs, labels=target, use_cache=False).loss
                loss.backward()
                torch.nn.utils.clip_grad_norm_(
                    model.parameters(), 1, error_if_nonfinite=True
                )
                optimizer.step()
            schedule.step()
        if epoch % 5 and epoch != epochs:
            continue
        metrics, predictions = measure(epoch)
        history.append(metrics)
        write_json(output / "history.json", history)
        rank = (metrics["cer"], metrics["wer"], -metrics["exact"])
        if best is None or rank < best:
            best = rank
            model.save_pretrained(output / "trocr")
            processor.save_pretrained(output / "trocr")
            write_json(
                output / "predictions.json",
                [
                    dict(id=r["id"], reference=r["text"], prediction=p)
                    for r, p in zip(rows, predictions, strict=True)
                ],
            )
            write_json(
                output / "fit.json",
                dict(
                    scope="BIO training only",
                    lines=len(rows),
                    students=len({r["paper"] for r in rows}),
                    baseline=history[0],
                    selected=metrics,
                    teacher_approved=False,
                ),
            )
        if metrics["exact"] == len(rows):
            break
    del optimizer, schedule
    model = VisionEncoderDecoderModel.from_pretrained(output / "trocr").cuda().eval()
    reloaded, _ = measure(-1)
    if (reloaded["cer"], reloaded["wer"], -reloaded["exact"]) != best:
        raise RuntimeError("Saved model differs from selected checkpoint")
    export_ocr(
        model,
        processor,
        output,
        data,
        rows[::8],
        "microsoft/trocr-small-handwritten",
        False,
        True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("../data"))
    parser.add_argument("--initial", type=Path, default=Path("../trocr"))
    parser.add_argument("--output", type=Path, default=Path("../fit"))
    parser.add_argument("--epochs", type=int, default=50)
    parser.add_argument("--decoder-only", action="store_true")
    args = parser.parse_args()
    train(args.dataset, args.initial, args.output, args.epochs, args.decoder_only)
