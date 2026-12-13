"""Generate auditable synthetic rubric answers and handwriting-style OCR lines."""

import argparse
import csv
import hashlib
import json
import random
import textwrap
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from cap_training.catalog import CATALOG, Topic

ROOT = Path(__file__).resolve().parents[1]
SPLITS = ("train", "validation", "test")
KINDS = ("correct", "partial", "incorrect", "contradictory", "irrelevant")
PREFIXES = ("", "My answer is: ", "I would explain it this way. ", "In this case, ")
JOINERS = (" ", " Also, ", " In addition, ")
ORIGIN = "synthetic_compositional_unreviewed"


def normalized(text: str) -> str:
    return " ".join(text.casefold().split())


def negate(phrase: str) -> str:
    imperative = {
        "subtract",
        "divide",
        "multiply",
        "add",
        "count",
        "apply",
        "run",
        "find",
        "fix",
    }
    lowered = phrase[0].lower() + phrase[1:]
    if phrase.split()[0].lower() in imperative:
        return "It is wrong to " + lowered
    return "It is not true that " + lowered


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )


def read_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def topic_splits(seed: int) -> dict[str, str]:
    """Group BEFORE generating variants. Every subject appears in all partitions."""
    grouped = defaultdict(list)
    for topic in CATALOG:
        grouped[topic.subject].append(topic.id)
    result = {}
    rng = random.Random(seed)
    for subject in sorted(grouped):
        ids = sorted(grouped[subject])
        rng.shuffle(ids)
        # Six families per subject: four training, one validation, one test.
        result.update({ref: "train" for ref in ids[:-2]})
        result[ids[-2]], result[ids[-1]] = "validation", "test"
    return result


def answer(topic: Topic, kind: str, rng: random.Random) -> tuple[str, list[dict]]:
    if kind == "correct":
        states = [1, 1, 1]
    elif kind == "partial":
        correct = set(rng.sample(range(3), rng.choice((1, 2))))
        states = [1 if i in correct else rng.choice((0, 3)) for i in range(3)]
    elif kind == "incorrect":
        states = [rng.choice((0, 3)) for _ in range(3)]
        states[rng.randrange(3)] = 3
    elif kind == "contradictory":
        states = [rng.choice((0, 1, 3)) for _ in range(3)]
        states[rng.randrange(3)] = 2
    else:
        states = [0, 0, 0]
    evidence, criteria = [], []
    for index, (criterion, state) in enumerate(
        zip(topic.criteria, states, strict=True)
    ):
        phrase = rng.choice(criterion.paraphrases)
        if state == 0:
            phrase = ""
        elif state == 2:
            phrase = negate(phrase)
        elif state == 3:
            phrase = criterion.misconception
        if phrase:
            evidence.append(phrase)
        criteria.append(
            {
                "criterion_id": f"c{index + 1}",
                "concept": criterion.concept,
                "max_points": 1,
                "awarded_points": int(state == 1),
                "state": {
                    0: "missing",
                    1: "demonstrated",
                    2: "negated",
                    3: "misconception",
                }[state],
                "evidence": phrase,
            }
        )
    rng.shuffle(evidence)
    if kind == "irrelevant":
        # Unrelated prose varies independently of rubric score; duplicates are
        # kept in one partition only by the generator's text ownership check.
        actor = rng.choice(("A musician", "My neighbour", "The visitor", "A traveller"))
        verb = rng.choice(("carried", "found", "painted", "photographed"))
        item = rng.choice(
            ("a blue suitcase", "a wooden chair", "a red umbrella", "a small boat")
        )
        place = rng.choice(
            (
                "near the station",
                "outside the theatre",
                "by the park",
                "beside the shop",
            )
        )
        evidence = [f"{actor} {verb} {item} {place}."]
    return rng.choice(PREFIXES) + rng.choice(JOINERS).join(evidence), criteria


def grading_rows(per_topic: int, seed: int) -> tuple[dict[str, list[dict]], dict]:
    if per_topic < 10 or per_topic > 300:
        raise ValueError("Use between 10 and 300 answers per rubric family")
    rng = random.Random(seed)
    groups = topic_splits(seed)
    rows = {split: [] for split in SPLITS}
    owners: dict[str, str] = {}
    for topic in CATALOG:
        split = groups[topic.id]
        seen = set()
        for index in range(per_topic):
            kind = KINDS[index % len(KINDS)]
            for _ in range(10000):
                text, criteria = answer(topic, kind, rng)
                key = normalized(text)
                if key not in seen and owners.get(key, split) == split:
                    seen.add(key)
                    owners[key] = split
                    break
            else:
                raise ValueError(f"Could not generate enough distinct {kind} answers")
            points = sum(c["awarded_points"] for c in criteria)
            missing = [c["concept"] for c in criteria if c["awarded_points"] == 0]
            rows[split].append(
                {
                    "id": f"{topic.id}-{index:04d}",
                    "split": split,
                    "question_family": topic.id,
                    "subject": topic.subject,
                    "question": topic.question,
                    "reference_answer": " ".join(
                        c.paraphrases[0] for c in topic.criteria
                    ),
                    "student_answer": text,
                    "category": kind,
                    "awarded_points": points,
                    "max_points": 3,
                    "score": points / 3,
                    "criteria": criteria,
                    "feedback": "Address: " + ", ".join(missing) + "."
                    if missing
                    else "All draft rubric criteria demonstrated.",
                    "origin": ORIGIN,
                    "human_reviewed": False,
                    "label_method": (
                        "one point per constructed demonstrated criterion; "
                        "no extra penalty"
                    ),
                }
            )
    return rows, groups


def load_fonts() -> list[dict]:
    root = ROOT / "assets/fonts"
    fonts = json.loads((root / "manifest.json").read_text())
    for item in fonts:
        for field in ("font", "license"):
            data = (root / item[field]["file"]).read_bytes()
            if sha(data) != item[field]["sha256"]:
                raise ValueError(f"Font/license checksum mismatch: {item['family']}")
    return fonts


def render_line(
    text: str, font_path: Path, rng: random.Random, seed: int
) -> tuple[bytes, dict]:
    width, height = 1200, 128
    size = rng.randint(34, 48)
    while True:
        font = ImageFont.truetype(str(font_path), size)
        if font.getlength(text) <= width - 100:
            break
        size -= 1
        if size < 22:
            raise ValueError("OCR line exceeds the safe printable width")
    background, ink = rng.randint(242, 255), rng.randint(15, 70)
    image = Image.new("L", (width, height), background)
    draw = ImageDraw.Draw(image)
    # Generous margins retain ascenders/descenders through later transforms.
    x, y = rng.randint(35, 50), rng.randint(32, 44)
    draw.text((x, y), text, font=font, fill=ink, anchor="lt")
    level = rng.choices(("clean", "mild", "moderate"), weights=(2, 5, 3))[0]
    angle = 0.0 if level == "clean" else rng.uniform(-1.8, 1.8)
    if angle:
        image = image.rotate(angle, Image.Resampling.BICUBIC, fillcolor=background)
    blur = 0.0 if level == "clean" else rng.uniform(0.1, 0.65)
    if blur:
        image = image.filter(ImageFilter.GaussianBlur(blur))
    pixels = np.asarray(image).astype(np.float32)
    noise = 0.0 if level == "clean" else rng.uniform(1.0, 4.0)
    generator = np.random.default_rng(seed)
    if noise:
        pixels += generator.normal(0, noise, pixels.shape)
    shadow = 0.0 if level == "clean" else rng.uniform(0.0, 0.12)
    pixels *= np.linspace(1.0 - shadow, 1.0, width)[None, :]
    perspective = 0.0
    if level == "moderate":
        perspective = rng.uniform(1.0, 4.0)
        source = np.float32(
            [[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]]
        )
        destination = source + np.float32(
            [[3, 0], [-3, perspective], [0, -perspective], [2, 0]]
        )
        pixels = cv2.warpPerspective(
            pixels,
            cv2.getPerspectiveTransform(source, destination),
            (width, height),
            borderValue=background,
        )
    quality = rng.randint(82, 96)
    ok, encoded = cv2.imencode(
        ".jpg",
        np.clip(pixels, 0, 255).astype(np.uint8),
        [cv2.IMWRITE_JPEG_QUALITY, quality],
    )
    if not ok:
        raise ValueError("Could not encode a synthetic OCR line")
    return encoded.tobytes(), {
        "width": width,
        "height": height,
        "font_size": size,
        "rotation_degrees": angle,
        "blur_radius": blur,
        "noise_std": noise,
        "shadow_fraction": shadow,
        "perspective_pixels": perspective,
        "jpeg_quality": quality,
        "severity": level,
    }


def ocr_rows(
    output: Path, answers: dict[str, list[dict]], count: int, seed: int
) -> dict[str, list[dict]]:
    if count < 30:
        raise ValueError("Generate at least 30 OCR images")
    fonts = load_fonts()
    # A font is a synthetic style surrogate, never called a real writer ID.
    assigned = {"train": fonts[:4], "validation": fonts[4:5], "test": fonts[5:]}
    if any(not assigned[split] for split in SPLITS):
        raise ValueError("At least six distinct font families are required")
    quotas = {"train": count * 70 // 100, "validation": count * 15 // 100}
    quotas["test"] = count - sum(quotas.values())
    rng, seen_text = random.Random(seed + 1), {}
    rows = {split: [] for split in SPLITS}
    for split in SPLITS:
        candidates = []
        for answer_row in answers[split]:
            # Wrap at spaces only. The label is exactly the rendered line.
            for line in textwrap.wrap(
                answer_row["student_answer"],
                width=74,
                break_long_words=False,
                break_on_hyphens=False,
            ):
                if len(line) >= 15:
                    candidates.append((answer_row, line))
        rng.shuffle(candidates)
        for answer_row, line in candidates:
            key = normalized(line)
            if key in seen_text:
                continue
            seen_text[key] = split
            index = len(rows[split])
            item = assigned[split][index % len(assigned[split])]
            image_seed = seed + index + SPLITS.index(split) * 1_000_000
            data, transforms = render_line(
                line, ROOT / "assets/fonts" / item["font"]["file"], rng, image_seed
            )
            relative = f"ocr/images/{split}/{index:06d}.jpg"
            path = output / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            rows[split].append(
                {
                    "id": f"ocr-{split}-{index:06d}",
                    "split": split,
                    "image": relative,
                    "text": line,
                    "source_answer_id": answer_row["id"],
                    "question_family": answer_row["question_family"],
                    "font_family": item["family"],
                    "font_sha256": item["font"]["sha256"],
                    "image_sha256": sha(data),
                    "augmentation": transforms,
                    "origin": "synthetic_font_rendering",
                    "human_handwriting": False,
                }
            )
            if len(rows[split]) == quotas[split]:
                break
        if len(rows[split]) != quotas[split]:
            raise ValueError(
                f"Not enough distinct {split} lines; "
                "increase --per-topic or reduce --ocr-images"
            )
    return rows


def generate(
    output: Path, *, per_topic: int = 200, ocr_images: int = 3000, seed: int = 2027
) -> dict:
    if output.exists() and any(output.iterdir()):
        raise ValueError(
            "Output must be empty; choose a fresh directory to preserve earlier data"
        )
    output.mkdir(parents=True, exist_ok=True)
    answers, groups = grading_rows(per_topic, seed)
    fonts = load_fonts()
    write_json(
        output / "rubrics.json",
        {
            "origin": ORIGIN,
            "human_reviewed": False,
            "questions": [
                {**asdict(topic), "split": groups[topic.id], "max_points": 3}
                for topic in CATALOG
            ],
        },
    )
    (output / "grading").mkdir()
    (output / "ocr").mkdir()
    for split in SPLITS:
        write_jsonl(output / f"grading/{split}.jsonl", answers[split])
    images = ocr_rows(output, answers, ocr_images, seed)
    for split in SPLITS:
        write_jsonl(output / f"ocr/{split}.jsonl", images[split])
    # Review sheet intentionally leaves human validation blank.
    with (output / "teacher-review.csv").open(
        "w", newline="", encoding="utf-8-sig"
    ) as handle:
        fields = [
            "id",
            "split",
            "question",
            "reference_answer",
            "student_answer",
            "proposed_points",
            "max_points",
            "teacher_points",
            "reviewer",
            "reason",
        ]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for split in SPLITS:
            for row in answers[split]:
                writer.writerow(
                    {
                        **{k: row[k] for k in fields if k in row},
                        "proposed_points": row["awarded_points"],
                    }
                )
    manifest = {
        "schema_version": 1,
        "dataset_id": "stem-synthetic-v1",
        "seed": seed,
        "origin": ORIGIN,
        "human_reviewed_examples": 0,
        "eligible_for_real_accuracy_claim": False,
        "purpose": "training bootstrap and synthetic diagnostics only",
        "grading": {
            split: {
                "examples": len(answers[split]),
                "families": sorted({r["question_family"] for r in answers[split]}),
                "categories": dict(Counter(r["category"] for r in answers[split])),
            }
            for split in SPLITS
        },
        "ocr": {
            split: {
                "examples": len(images[split]),
                "font_families": sorted({r["font_family"] for r in images[split]}),
            }
            for split in SPLITS
        },
        "score_definition": (
            "sum of demonstrated one-point criteria / three; "
            "missing, negated, misconception criteria earn zero"
        ),
        "source_hashes": {
            p.name: sha(p.read_bytes())
            for p in (Path(__file__), Path(__file__).with_name("catalog.py"))
        },
        "font_sources": fonts,
        "files": {
            str(path.relative_to(output)): sha(path.read_bytes())
            for path in sorted(output.rglob("*"))
            if path.is_file()
        },
    }
    write_json(output / "manifest.json", manifest)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=ROOT / "output/stem-synthetic-v1"
    )
    parser.add_argument("--per-topic", type=int, default=200)
    parser.add_argument("--ocr-images", type=int, default=3000)
    parser.add_argument("--seed", type=int, default=2027)
    args = parser.parse_args()
    manifest = generate(
        args.output,
        per_topic=args.per_topic,
        ocr_images=args.ocr_images,
        seed=args.seed,
    )
    print(
        json.dumps(
            {
                k: manifest[k]
                for k in (
                    "dataset_id",
                    "grading",
                    "ocr",
                    "eligible_for_real_accuracy_claim",
                )
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
