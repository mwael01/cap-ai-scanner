"""Prepare and audit the 20-student training and 10-student held-out corpus."""

import argparse
import csv
import json
import random
from collections import Counter
from pathlib import Path

from cap_training.generate import read_jsonl, sha, write_json, write_jsonl

COHORT = {"train": 20, "test": 10}
SCHEMA = "reviewed-paper-cohort-v1"
PILOT_SCHEMA = "bio-paper-training-only-v1"


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def checked_image(root: Path, relative: str, digest: str) -> bytes:
    image = (root / relative).resolve()
    if (
        not image.is_relative_to(root.resolve())
        or sha(data := image.read_bytes()) != digest
    ):
        raise ValueError(f"Image integrity check failed for {relative}")
    return data


def prepare_review(source: Path) -> int:
    import sys

    import cv2

    backend = Path(__file__).resolve().parents[2] / "backend"
    sys.path.insert(0, str(backend))
    from app.ml.line_segmenter import segment_lines

    collection = json.loads((source / "collection.json").read_text())
    reviews = read_csv(source / "answer-review.csv")
    pending = source / "line-review.csv"
    if pending.exists():
        raise ValueError("Line review already exists")
    lines = []
    for row in reviews:
        paper, question, crop = (row[key] for key in ("paper", "question", "crop"))
        raw = checked_image(source, crop, collection["files"][crop])
        for index, image in enumerate(segment_lines(raw), 1):
            name = f"lines/{paper}/{question}-{index:02}.png"
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if not cv2.imwrite(str(path), image):
                raise OSError(f"Could not write {name}")
            lines.append(
                {
                    "paper": paper,
                    "question": question,
                    "line": index,
                    "image": name,
                    "sha256": sha(path.read_bytes()),
                    "status": "",
                    "text": "",
                }
            )
    with pending.open("x", encoding="utf-8", newline="") as file:
        fields = ["paper", "question", "line", "image", "sha256", "status", "text"]
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(lines)
    return len(lines)


def build(source: Path, target: Path, seed: int) -> dict:
    collection = json.loads((source / "collection.json").read_text())
    reviews = read_csv(source / "answer-review.csv")
    papers = sorted({row["paper"] for row in reviews})
    if len(papers) != sum(COHORT.values()) or len(papers) != collection["students"]:
        raise ValueError(f"Need exactly 30 distinct students; collected {len(papers)}")
    questions = collection["questions"]
    expected = {(paper, qid) for paper in papers for qid in questions}
    if (
        len(reviews) != len(expected)
        or {(r["paper"], r["question"]) for r in reviews} != expected
    ):
        raise ValueError(
            "Each paper must have exactly one review for every written answer"
        )
    random.Random(seed).shuffle(papers)
    split_by_paper = {
        paper: "train" if index < COHORT["train"] else "test"
        for index, paper in enumerate(papers)
    }
    lines = {}
    seen_lines = set()
    for row in read_csv(source / "line-review.csv"):
        pair = row["paper"], row["question"]
        index = int(row["line"])
        if pair not in expected or index < 1 or (*pair, index) in seen_lines:
            raise ValueError("Unexpected or duplicate reviewed line")
        seen_lines.add((*pair, index))
        if row["status"] not in {"text", "ignore"}:
            raise ValueError(f"Unreviewed line for {pair}")
        if row["status"] == "text":
            text = row["text"].strip()
            if not text or "\n" in text or "\r" in text:
                raise ValueError(f"Expected one transcribed line for {pair}")
            lines.setdefault(pair, []).append(
                (index, row["image"], row["sha256"], text)
            )
    data = {task: {split: [] for split in COHORT} for task in ("ocr", "grading")}
    images = {}
    for row in reviews:
        paper, qid = row["paper"], row["question"]
        split = split_by_paper[paper]
        spec = questions[qid]
        response_lines = sorted(lines.get((paper, qid), []))
        status = row["status"]
        if not row["reviewer"].strip() or status not in {"answered", "blank"}:
            raise ValueError(f"Answer needs a recorded human review for {paper}/{qid}")
        if bool(response_lines) != (status == "answered"):
            raise ValueError(
                f"Reviewed line and answer statuses disagree for {paper}/{qid}"
            )
        points = float(row["human_score"])
        if not 0 <= points <= spec["max_points"] or (status == "blank" and points):
            raise ValueError(f"Invalid teacher score for {paper}/{qid}")
        answer_id = f"{paper}-{qid}"
        data["grading"][split].append(
            {
                "id": answer_id,
                "paper": paper,
                "question": qid,
                "student_answer": " ".join(line[3] for line in response_lines),
                "reference_answer": spec["reference_answer"],
                "max_points": spec["max_points"],
                "score": points / spec["max_points"],
            }
        )
        for index, path, digest, text in response_lines:
            line_id = f"{answer_id}-{index:02}"
            image = f"images/{line_id}.png"
            images[image] = checked_image(source, path, digest)
            data["ocr"][split].append(
                {
                    "id": line_id,
                    "paper": paper,
                    "question": qid,
                    "image": image,
                    "sha256": digest,
                    "text": text,
                }
            )
    target.mkdir(parents=True)
    for name, payload in images.items():
        path = target / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(payload)
    for task, splits in data.items():
        for split, rows in splits.items():
            path = target / task / f"{split}.jsonl"
            path.parent.mkdir(exist_ok=True)
            write_jsonl(path, rows)
    manifest = {
        "schema": SCHEMA,
        "seed": seed,
        "split_by_paper": split_by_paper,
        "questions": sorted(questions),
        "labels": {
            path.relative_to(target).as_posix(): sha(path.read_bytes())
            for path in target.glob("*/*.jsonl")
        },
    }
    write_json(target / "manifest.json", manifest)
    return audit(target)


def audit(root: Path) -> dict:
    manifest = json.loads((root / "manifest.json").read_text())
    membership = manifest["split_by_paper"]
    pilot = manifest["schema"] == PILOT_SCHEMA
    expected_students = {"train": len(membership)} if pilot else COHORT
    if (
        manifest["schema"] not in {SCHEMA, PILOT_SCHEMA}
        or not membership
        or Counter(membership.values()) != expected_students
        or (
            pilot
            and (len(membership) > 20 or manifest.get("student_code_contains") != "bio")
        )
    ):
        raise ValueError("Expected a reviewed 20/10 student split")
    digests = {}
    counts = {}
    seen = set()
    for task in ("ocr", "grading"):
        counts[task] = {}
        for split in expected_students:
            filename = f"{task}/{split}.jsonl"
            path = root / filename
            if sha(path.read_bytes()) != manifest["labels"][filename]:
                raise ValueError(f"Label checksum mismatch for {filename}")
            rows = read_jsonl(path)
            if not rows:
                raise ValueError(f"No {task} labels for {split}")
            counts[task][split] = len(rows)
            pairs = set()
            for row in rows:
                if membership.get(row["paper"]) != split or row["id"] in seen:
                    raise ValueError(
                        "Duplicate label or student appears in wrong split"
                    )
                if row["question"] not in manifest["questions"]:
                    raise ValueError("Unexpected question in label")
                seen.add(row["id"])
                pairs.add((row["paper"], row["question"]))
                if task == "ocr":
                    checked_image(root, row["image"], row["sha256"])
                    if digests.setdefault(row["sha256"], split) != split:
                        raise ValueError("Identical OCR image appears in both splits")
            if task == "grading":
                expected = {
                    (paper, question)
                    for paper, assigned in membership.items()
                    if assigned == split
                    for question in manifest["questions"]
                }
                complete = pairs == expected and len(rows) == len(expected)
                partial = pairs <= expected and len(rows) == len(pairs)
                if not (partial if pilot else complete):
                    raise ValueError("Incomplete grading labels for the cohort")
    return {
        "schema": manifest["schema"],
        "students": expected_students,
        "records": counts,
    }


def build_bio_pilot(source: Path, target: Path) -> dict:
    """Package visually transcribed lines and draft rubric scores as training data."""
    collection = json.loads((source / "collection.json").read_text())
    if collection.get("student_code_contains") != "bio" or collection["students"] > 20:
        raise ValueError("Expected the filtered BIO collection of at most 20 students")
    candidates = {
        (row["paper"], row["question"], row["line"]): row
        for row in read_csv(source / "line-review.csv")
    }
    ocr = []
    grading = []
    images = {}
    transcripts = {}
    for label in (
        (source / "ocr-transcriptions.txt").read_text(encoding="utf-8-sig").splitlines()
    ):
        number, question, line, text = label.split("|", 3)
        paper = f"paper-{number}"
        row = candidates.pop((paper, question, line))
        record_id = f"{paper}-{question}-{int(line):02}"
        image = f"images/{record_id}.png"
        images[image] = checked_image(source, row["image"], row["sha256"])
        ocr.append(
            {
                "id": record_id,
                "paper": paper,
                "question": question,
                "image": image,
                "sha256": row["sha256"],
                "text": text,
            }
        )
        transcripts.setdefault((paper, question), []).append((int(line), text))
    for label in (
        (source / "draft-rubric-scores.txt")
        .read_text(encoding="utf-8-sig")
        .splitlines()
    ):
        number, question, points, text = label.split("|", 3)
        paper = f"paper-{number}"
        spec = collection["questions"][question]
        crop = f"crops/{paper}/{question}.jpg"
        checked_image(source, crop, collection["files"][crop])
        text = text or " ".join(
            value for _, value in sorted(transcripts.get((paper, question), []))
        )
        maximum = spec["max_points"]
        if not text or not 0 <= float(points) <= maximum:
            raise ValueError(f"Invalid draft grading label {paper}/{question}")
        grading.append(
            {
                "id": f"{paper}-{question}",
                "paper": paper,
                "question": question,
                "student_answer": text,
                "reference_answer": spec["reference_answer"],
                "max_points": maximum,
                "score": float(points) / maximum,
            }
        )
    target.mkdir(parents=True)
    (target / "images").mkdir()
    for image, payload in images.items():
        (target / image).write_bytes(payload)
    labels = {}
    for task, records in (("ocr", ocr), ("grading", grading)):
        relative = f"{task}/train.jsonl"
        path = target / relative
        path.parent.mkdir()
        write_jsonl(path, records)
        labels[relative] = sha(path.read_bytes())
    write_json(
        target / "manifest.json",
        {
            "schema": PILOT_SCHEMA,
            "student_code_contains": "bio",
            "source_student_count": collection["students"],
            "split_by_paper": {row["paper"]: "train" for row in ocr + grading},
            "questions": sorted(collection["questions"]),
            "labels": labels,
            "label_provenance": "visual transcriptions and draft rubric scores",
            "teacher_approved": False,
        },
    )
    return audit(target)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("review", "build", "audit", "build-bio-pilot"):
        sub = commands.add_parser(name)
        sub.add_argument("source", type=Path)
        if name in {"build", "build-bio-pilot"}:
            sub.add_argument("target", type=Path)
        if name == "build":
            sub.add_argument("--seed", type=int, default=2027)
    args = parser.parse_args()
    if args.command == "review":
        print(f"Prepared {prepare_review(args.source)} line candidates for review")
    elif args.command == "build":
        print(json.dumps(build(args.source, args.target, args.seed), indent=2))
    elif args.command == "build-bio-pilot":
        print(json.dumps(build_bio_pilot(args.source, args.target), indent=2))
    else:
        print(json.dumps(audit(args.source), indent=2))


if __name__ == "__main__":
    main()
