"""Audit and package the generated dataset with its reproducible Colab project."""

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from cap_training.audit import audit
from cap_training.generate import ROOT, SPLITS, read_jsonl, write_json


def preview(dataset: Path, target: Path) -> None:
    sheet = Image.new("RGB", (2400, 990), "white")
    draw = ImageDraw.Draw(sheet)
    label_font = ImageFont.load_default(size=21)
    small = ImageFont.load_default(size=15)
    draw.text(
        (20, 12),
        "SYNTHETIC OCR - handwriting fonts, NOT human handwriting",
        font=label_font,
        fill="black",
    )
    for column, split in enumerate(SPLITS):
        draw.text((column * 800 + 20, 52), split.upper(), font=label_font, fill="black")
        rows = read_jsonl(dataset / f"ocr/{split}.jsonl")
        for index in range(6):
            selected = (
                index
                if split == "train" and index < 4
                else index * max(1, len(rows) // 6)
            )
            row = rows[min(selected, len(rows) - 1)]
            x, y = column * 800 + 15, 90 + index * 145
            draw.text(
                (x, y),
                f"{row['font_family']} / {row['augmentation']['severity']}",
                font=small,
                fill="black",
            )
            with Image.open(dataset / row["image"]) as image:
                image = image.convert("RGB").resize((770, 82), Image.Resampling.LANCZOS)
                sheet.paste(image, (x, y + 23))
            draw.text((x, y + 108), row["text"], font=small, fill="black")
    sheet.save(target)


def add_file(archive: zipfile.ZipFile, source: Path, name: str) -> None:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    archive.writestr(info, source.read_bytes())


def package(dataset: Path, output: Path) -> dict:
    result = audit(dataset)
    write_json(dataset / "audit.json", result)
    output.mkdir(parents=True, exist_ok=True)
    preview(dataset, output / "ocr-preview.png")
    artifacts = []
    for bundle in (False, True):
        path = output / (
            "colab-training-bundle.zip" if bundle else "stem-synthetic-v1.zip"
        )
        with zipfile.ZipFile(
            path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
        ) as archive:
            for source in sorted(dataset.rglob("*")):
                if source.is_file():
                    prefix = "data/stem-synthetic-v1" if bundle else "stem-synthetic-v1"
                    add_file(archive, source, f"{prefix}/{source.relative_to(dataset)}")
            if bundle:
                sources = [
                    ROOT / "pyproject.toml",
                    ROOT / "uv.lock",
                    ROOT / "README.md",
                ]
                sources += sorted((ROOT / "cap_training").glob("*.py"))
                sources += sorted((ROOT / "tests").glob("*.py"))
                sources += sorted((ROOT / "assets/fonts").glob("*"))
                for source in sources:
                    add_file(archive, source, f"training/{source.relative_to(ROOT)}")
                for name in (
                    "03_trocr_handwriting_finetune.ipynb",
                    "04_essay_scoring_deberta.ipynb",
                ):
                    add_file(archive, ROOT / name, name)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        path.with_suffix(path.suffix + ".sha256").write_text(f"{digest}  {path.name}\n")
        artifacts.append(
            {"file": path.name, "bytes": path.stat().st_size, "sha256": digest}
        )
    summary = {"audit": result, "artifacts": artifacts}
    write_json(output / "package-report.json", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset", type=Path, default=ROOT / "output/stem-synthetic-v1"
    )
    parser.add_argument("--output", type=Path, default=ROOT / "output")
    args = parser.parse_args()
    print(json.dumps(package(args.dataset, args.output), indent=2))


if __name__ == "__main__":
    main()
