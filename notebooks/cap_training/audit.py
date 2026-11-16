"""Check dataset integrity, score construction and split leakage before training."""

import argparse
import json
from collections import Counter
from pathlib import Path

import cv2

from cap_training.generate import (
    SPLITS,
    negate,
    normalized,
    read_jsonl,
    sha,
    write_json,
)


def audit(root: Path) -> dict:
    manifest = json.loads((root / "manifest.json").read_text())
    if manifest.get("eligible_for_real_accuracy_claim") is not False:
        raise ValueError(
            "Synthetic data must not claim real grading accuracy eligibility"
        )
    if manifest.get("human_reviewed_examples") != 0:
        raise ValueError("This generated bundle cannot claim teacher review")
    rubrics = {
        row["id"]: row
        for row in json.loads((root / "rubrics.json").read_text())["questions"]
    }
    for relative, expected in manifest["files"].items():
        path = root / relative
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("Manifest path escapes dataset directory")
        if sha(path.read_bytes()) != expected:
            raise ValueError(f"File checksum mismatch: {relative}")
    families, answers_seen, ocr_seen, fonts, font_hashes = {}, {}, {}, {}, {}
    answer_lookup, all_ids = {}, set()
    counts = {}

    def own(registry: dict, key: str, split: str, label: str) -> None:
        if key in registry and registry[key] != split:
            raise ValueError(f"{label} crosses partitions: {key}")
        registry[key] = split

    for split in SPLITS:
        rows = read_jsonl(root / f"grading/{split}.jsonl")
        if len(rows) != manifest["grading"][split]["examples"]:
            raise ValueError("Grading row count differs from manifest")
        for row in rows:
            if row["split"] != split or row["human_reviewed"] is not False:
                raise ValueError("Grading provenance/split mismatch")
            if row["id"] in all_ids:
                raise ValueError("Duplicate answer ID")
            all_ids.add(row["id"])
            own(families, row["question_family"], split, "Question family")
            rubric = rubrics[row["question_family"]]
            if (
                rubric["split"] != split
                or row["question"] != rubric["question"]
                or row["subject"] != rubric["subject"]
                or row["reference_answer"]
                != " ".join(c["paraphrases"][0] for c in rubric["criteria"])
            ):
                raise ValueError("Answer does not match its recorded rubric")
            own(answers_seen, normalized(row["student_answer"]), split, "Answer text")
            if len(row["criteria"]) != 3:
                raise ValueError("Synthetic rubric requires three criteria")
            for index, (criterion, definition) in enumerate(
                zip(row["criteria"], rubric["criteria"], strict=True)
            ):
                if (
                    criterion["criterion_id"] != f"c{index + 1}"
                    or criterion["concept"] != definition["concept"]
                ):
                    raise ValueError("Criterion does not belong to this rubric")
                allowed = {
                    "missing": [""],
                    "demonstrated": definition["paraphrases"],
                    "misconception": [definition["misconception"]],
                    "negated": [negate(p) for p in definition["paraphrases"]],
                }
                if criterion["evidence"] not in allowed.get(criterion["state"], []):
                    raise ValueError(
                        "Evidence contradicts the constructed criterion state"
                    )
                if criterion["awarded_points"] != int(
                    criterion["state"] == "demonstrated"
                ):
                    raise ValueError("Criterion score contradicts constructed state")
                if (
                    criterion["evidence"]
                    and criterion["evidence"] not in row["student_answer"]
                ):
                    raise ValueError("Criterion evidence missing from answer")
            total = sum(c["awarded_points"] for c in row["criteria"])
            if (
                row["max_points"] != 3
                or row["awarded_points"] != total
                or abs(row["score"] - total / 3) > 1e-12
            ):
                raise ValueError("Invalid rubric total/normalized score")
            kind = row["category"]
            if kind == "correct" and total != 3:
                raise ValueError("Correct answer must earn all rubric points")
            if kind in ("incorrect", "irrelevant") and total != 0:
                raise ValueError("Incorrect/irrelevant answer cannot earn points")
            if kind == "partial" and total not in (1, 2):
                raise ValueError("Partial answer must earn partial credit")
            if kind == "contradictory" and not any(
                c["state"] == "negated" for c in row["criteria"]
            ):
                raise ValueError("Contradictory example has no explicit contradiction")
            answer_lookup[row["id"]] = row
        counts[split] = {
            "grading": len(rows),
            "categories": dict(Counter(r["category"] for r in rows)),
        }
    image_ids = set()
    for split in SPLITS:
        rows = read_jsonl(root / f"ocr/{split}.jsonl")
        if len(rows) != manifest["ocr"][split]["examples"]:
            raise ValueError("OCR row count differs from manifest")
        for row in rows:
            if row["id"] in image_ids:
                raise ValueError("Duplicate OCR image ID")
            image_ids.add(row["id"])
            parent = answer_lookup[row["source_answer_id"]]
            if (
                row["split"] != split
                or parent["split"] != split
                or row["question_family"] != parent["question_family"]
            ):
                raise ValueError("OCR line is in a different partition than its source")
            if row["human_handwriting"] is not False:
                raise ValueError("Font rendering cannot be labeled real handwriting")
            if not row["text"].strip() or "\n" in row["text"]:
                raise ValueError("OCR examples must be nonempty single lines")
            if row["text"] not in parent["student_answer"]:
                raise ValueError("OCR label does not belong to its source answer")
            own(ocr_seen, normalized(row["text"]), split, "OCR transcription")
            own(fonts, row["font_family"], split, "Font family")
            own(font_hashes, row["font_sha256"], split, "Font bytes")
            path = root / row["image"]
            if not path.resolve().is_relative_to(root.resolve()):
                raise ValueError("Image path escapes dataset directory")
            if sha(path.read_bytes()) != row["image_sha256"]:
                raise ValueError("Image does not match its recorded checksum")
            image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            if image is None or image.shape != (128, 1200):
                raise ValueError("OCR image has invalid dimensions or cannot decode")
        counts[split]["ocr"] = len(rows)
    return {
        "status": "pass",
        "dataset_id": manifest["dataset_id"],
        "counts": counts,
        "question_families": len(families),
        "font_families": len(fonts),
        "cross_split_leaks": 0,
        "human_reviewed_examples": 0,
        "eligible_for_real_accuracy_claim": False,
        "checks": [
            "payload hashes",
            "criterion evidence and totals",
            "label provenance",
            "family separation",
            "answer/line separation",
            "font separation",
            "OCR source lineage",
            "image dimensions and hashes",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    args = parser.parse_args()
    result = audit(args.dataset)
    write_json(args.dataset / "audit.json", result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
