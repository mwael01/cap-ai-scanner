"""Fit MiniLM against BIO draft points. All measurements are in-sample."""

import argparse
import json
from pathlib import Path

import numpy as np
import torch
from sentence_transformers import SentenceTransformer
from torch.nn.functional import cosine_similarity
from transformers import set_seed

from cap_training.generate import read_jsonl, sha, write_json
from cap_training.real_papers import PILOT_SCHEMA
from cap_training.train_grader import export_encoder

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"


def train(data: Path, output: Path, epochs: int) -> None:
    manifest = json.loads((data / "manifest.json").read_text())
    name = "grading/train.jsonl"
    if (
        manifest["schema"] != PILOT_SCHEMA
        or manifest["student_code_contains"] != "bio"
        or sha((data / name).read_bytes()) != manifest["labels"][name]
    ):
        raise ValueError("Invalid BIO pilot input")
    rows = read_jsonl(data / name)
    writers = {r["paper"] for r in rows}
    if not writers or any(manifest["split_by_paper"][w] != "train" for w in writers):
        raise ValueError("Unexpected student in training file")
    output.mkdir(parents=True)
    set_seed(2027)
    model = SentenceTransformer(MODEL, revision=REVISION, device="cuda")
    model.max_seq_length = 256
    answers = [r["student_answer"] for r in rows]
    refs = [r["reference_answer"] for r in rows]
    texts = list(dict.fromkeys(answers + refs))
    indices = torch.tensor([texts.index(t) for t in answers + refs], device="cuda")
    features = model.tokenizer(
        texts, padding=True, truncation=True, max_length=256, return_tensors="pt"
    ).to("cuda")
    maximum = torch.tensor([r["max_points"] for r in rows], device="cuda")
    gold = maximum * torch.tensor([r["score"] for r in rows], device="cuda")
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-5)
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(
        optimizer, epochs, eta_min=1e-6
    )
    # Disable dropout for deterministic full-batch optimization on this small cohort.
    model.eval()
    best = (-1, -float("inf"))
    history = []
    for step in range(epochs + 1):
        optimizer.zero_grad(set_to_none=True)
        vectors = model(dict(features))["sentence_embedding"]
        left, right = vectors[indices].chunk(2)
        similarity = cosine_similarity(left, right)
        errors = (similarity.clamp(0, 1) * maximum - gold).abs().detach()
        matches = int((errors <= 0.5).sum())
        mae = float(errors.mean())
        history.append(dict(step=step, within_half=matches, mae_points=mae))
        if (matches, -mae) > best:
            best = matches, -mae
            best_step = step
            weights = {
                k: v.detach().cpu().clone() for k, v in model.state_dict().items()
            }
        if step % 10 == 0:
            print(history[-1], flush=True)
        if step == epochs or (matches == len(rows) and mae < 0.08):
            break
        # A smooth margin penalty emphasizes responses near or outside the band.
        residual = (similarity * maximum - gold).abs()
        loss = (residual.square() + 2 * torch.relu(residual - 0.35).square()).mean()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1, error_if_nonfinite=True)
        optimizer.step()
        schedule.step()
    model.load_state_dict(weights)
    model.save_pretrained(str(output / "sbert"))
    write_json(output / "history.json", history)
    model = SentenceTransformer(str(output / "sbert"), device="cuda")
    emb = model.encode(answers + refs, normalize_embeddings=True)
    a, b = np.split(emb, 2)
    scores = (a * b).sum(1).clip(0, 1) * maximum.cpu().numpy()
    errors = abs(scores - gold.cpu().numpy())
    report = dict(
        scope="training only",
        teacher_approved=False,
        model=MODEL,
        revision=REVISION,
        students=len(writers),
        answers=len(rows),
        dataset_sha256=manifest["labels"][name],
        base=history[0],
        selected_step=best_step,
        within_half=int((errors <= 0.5).sum()),
        mae_points=float(errors.mean()),
        per_question={},
    )
    for q in sorted({r["question"] for r in rows}):
        subset = errors[[r["question"] == q for r in rows]]
        report["per_question"][q] = [int((subset <= 0.5).sum()), len(subset)]
    print(report, flush=True)
    write_json(output / "fit.json", report)
    write_json(
        output / "predictions.json",
        [
            dict(
                id=r["id"],
                draft_points=r["score"] * r["max_points"],
                predicted=float(score),
            )
            for r, score in zip(rows, scores, strict=True)
        ],
    )
    export_encoder(model, output, data, MODEL, answers + refs, False, True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, default=Path("fit"))
    parser.add_argument("--epochs", type=int, default=160)
    args = parser.parse_args()
    train(args.dataset, args.output, args.epochs)
