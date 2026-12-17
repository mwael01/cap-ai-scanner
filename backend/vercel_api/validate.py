"""Evaluate the staged ONNX models locally with the project's available labels.

Run from backend/ using uv run --no-sync python -m vercel_api.validate.
This is a development benchmark, not an independent evaluation.
"""

import csv
import json
import re
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from rapidfuzz.distance import Levenshtein

from app.ml.grader import RubricSpec, SemanticRubricGrader
from app.ml.ocr import HandwritingOCR

ROOT = Path(__file__).resolve().parents[2]
MODELS = ROOT / "output/vercel-bio/models"
SAMPLES = ROOT / "output/bio-current"


def weights(kind: str) -> dict[str, bytes]:
    folder = "grade" if kind == "grader" else "ocr"
    manifest = json.loads((MODELS / "manifest.json").read_text())
    with ZipFile(ROOT / f"output/bio-{folder}13/bio-{kind}.zip") as archive:
        result = {}
        for path in archive.namelist():
            if not path.endswith(".onnx"):
                continue
            name = Path(path).name
            data = archive.read(path)
            if sha256(data).hexdigest() != manifest[name][1]:
                raise ValueError(f"Different model: {name}")
            result[name] = data
        return result


def grading() -> None:
    grader = SemanticRubricGrader(model_id="biology", model_dir=MODELS / "grader")
    grader.load(weights=weights("grader"))
    if grader.mock_mode:
        raise RuntimeError("Grader unavailable")
    rules = json.loads((ROOT / "rubrics/stem_rubrics.json").read_text(encoding="utf8"))
    specs = {
        q["question_id"]: RubricSpec(
            **{
                k: q[k]
                for k in (
                    "question_id",
                    "max_points",
                    "model_answer",
                    "required_keywords",
                    "synonyms",
                    "misconceptions",
                )
            },
            keyword_weight=0.0,
            semantic_weight=1.0,
        )
        for q in rules["written_questions"]
    }
    with (ROOT / "datasets/stem_essay_benchmark.csv").open(encoding="utf8") as source:
        errors = [
            abs(
                grader.grade(
                    r["student_answer"], specs[r["question_id"]]
                ).awarded_points
                - float(r["human_score"])
            )
            for r in csv.DictReader(source)
        ]
    print("Within half a point", sum(e <= 0.5 for e in errors), len(errors), flush=True)


def normalize(text: str) -> str:
    return " ".join(re.findall("[a-z0-9]+", text.lower()))


def handwriting() -> None:
    ocr = HandwritingOCR(model_id="biology", model_dir=MODELS / "ocr")
    ocr.load(weights=weights("ocr"))
    if ocr.mock_mode:
        raise RuntimeError("OCR unavailable")
    for label, filename in [
        ("training lines", "ocr-transcriptions.txt"),
        ("draft full crops", "draft-rubric-scores.txt"),
    ]:
        chars = words = edits = word_edits = count = 0
        for line in (SAMPLES / filename).read_text(encoding="utf-8-sig").splitlines():
            paper, qid, n, ref = line.split("|", 3)
            if not ref.strip():
                continue
            path = (
                f"lines/paper-{paper}/{qid}-{int(n):02d}.png"
                if label == "training lines"
                else f"crops/paper-{paper}/{qid}.jpg"
            )
            text = normalize(ocr.transcribe_crop((SAMPLES / path).read_bytes()).text)
            ref = normalize(ref)
            chars += len(ref)
            words += len(ref.split())
            edits += Levenshtein.distance(ref, text)
            word_edits += Levenshtein.distance(ref.split(), text.split())
            count += 1
        print(label, count, "CER", edits / chars, "WER", word_edits / words, flush=True)


if __name__ == "__main__":
    grading()
    handwriting()
