"""Export real warped sheet crops into datasets/pi_samples/ for evaluation."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import cv2

DEFAULT_LAYOUT = (
    Path(__file__).resolve().parent.parent
    / "templates"
    / "layouts"
    / "a4-student-v1.json"
)


def export_crops(
    *,
    captures_dir: Path,
    out_dir: Path,
    layout_path: Path = DEFAULT_LAYOUT,
    limit: int = 20,
) -> int:
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    crops = [c for c in layout.get("crops", []) if c.get("kind") != "student_id"]
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, str]] = []

    warped_files = sorted(captures_dir.glob("**/warped.jpg"))[:limit]
    for idx, warped_path in enumerate(warped_files, start=1):
        img = cv2.imread(str(warped_path))
        if img is None:
            continue
        capture_id = warped_path.parent.name
        for crop in crops:
            bbox = crop["bbox"]
            x = int(bbox["x"])
            y = int(bbox["y"])
            w = int(bbox["width"])
            h = int(bbox["height"])
            patch = img[y : y + h, x : x + w]
            if patch.size == 0:
                continue
            rel_name = f"s{idx:02d}_{capture_id[:8]}_{crop['id']}.jpg"
            cv2.imwrite(str(out_dir / rel_name), patch)
            rows.append(
                {
                    "filename": rel_name,
                    "capture_id": capture_id,
                    "question_id": str(crop["id"]),
                    "kind": str(crop["kind"]),
                    "ground_truth_text": "",
                    "human_score": "",
                }
            )

    labels_path = out_dir / "labels.csv"
    with labels_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=[
                "filename",
                "capture_id",
                "question_id",
                "kind",
                "ground_truth_text",
                "human_score",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--captures-dir",
        type=Path,
        default=Path("edge/data/captures"),
        help="Directory containing per-capture folders with warped.jpg",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("datasets/pi_samples"),
        help="Destination directory for cropped question images and labels.csv",
    )
    parser.add_argument(
        "--layout",
        type=Path,
        default=DEFAULT_LAYOUT,
        help="Template layout JSON defining crop bounding boxes",
    )
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()

    count = export_crops(
        captures_dir=args.captures_dir,
        out_dir=args.out_dir,
        layout_path=args.layout,
        limit=args.limit,
    )
    print(f"Exported {count} crop(s) to {args.out_dir} (labels.csv created).")


if __name__ == "__main__":
    main()
