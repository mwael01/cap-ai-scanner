"""Render the versioned A4 sheet; PDF tooling is development-only, never runtime.

Run from edge/: uv run python ../templates/generate_exam.py
"""

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "edge"))
from edge_node.layout import Template, load_template, resolve_key  # noqa: E402

ROOT = Path(__file__).resolve().parent
FONT = cv2.FONT_HERSHEY_SIMPLEX


def label(image: np.ndarray, value: str, x: int, y: int, size: float = 0.65) -> None:
    cv2.putText(image, value, (x, y), FONT, size, 25, 1, cv2.LINE_AA)


def render_sheet(
    template: Template, marks: dict[str, list[str]] | None = None
) -> np.ndarray:
    """Coordinates come from the same validated JSON consumed by the edge grader."""
    if template.synthetic_legacy:
        raise ValueError("demo-v1 describes old fixtures; print a4-v1 for new sheets")
    marks = marks or {}
    image = np.full((template.height, template.width), 255, dtype=np.uint8)
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    for marker_id, box in template.markers.items():
        image[box.slices()] = cv2.aruco.generateImageMarker(
            dictionary, int(marker_id), box.width
        )
    label(image, "STEM SCIENCE CHECK", 350, 130, 1.3)
    label(image, "A4-V1 | English | Print A4 at 100% (actual size)", 350, 175)
    label(image, "Name: _______________________   Class: __________", 200, 240)
    label(image, "Student ID:", 200, 290)
    cv2.rectangle(image, (450, 245), (1350, 310), 120, 1)
    label(image, "A. MULTIPLE CHOICE - Fill one bubble completely", 180, 345, 0.8)
    option_text = [
        ["Respiration", "Photosynthesis", "Fermentation", "Digestion"],
        ["Watt", "Joule", "Newton", "Volt"],
        ["H2O", "CO2", "O2", "NaCl"],
        ["Lung", "Liver", "Kidney", "Heart"],
        ["Nitrogen", "Oxygen", "Hydrogen", "Helium"],
    ]
    label(image, "B. TRUE / FALSE - Fill one box; do not cross out", 180, 1115, 0.8)
    for index, question in enumerate(template.questions):
        label(
            image,
            f"{index + 1}. {question.prompt}",
            question.bbox.x + 5,
            question.bbox.y + 32,
        )
        for j, option in enumerate(question.options):
            b = option.outline
            if question.kind == "mcq":
                center = (b.x + b.width // 2, b.y + b.height // 2)
                cv2.circle(image, center, b.width // 2, 25, 2, cv2.LINE_AA)
                label(
                    image,
                    f"{option.label} {option_text[index][j]}",
                    b.x + b.width + 10,
                    b.y + b.height - 5,
                    0.55,
                )
                if option.label in marks.get(question.id, []):
                    cv2.circle(image, center, 12, 25, -1, cv2.LINE_AA)
            else:
                cv2.rectangle(
                    image, (b.x, b.y), (b.x + b.width - 1, b.y + b.height - 1), 25, 2
                )
                label(image, option.label, b.x + b.width + 8, b.y + b.height - 2)
                if option.label in marks.get(question.id, []):
                    cv2.rectangle(
                        image,
                        (b.x + 5, b.y + 5),
                        (b.x + b.width - 6, b.y + b.height - 6),
                        25,
                        -1,
                    )
    label(image, "C. SHORT ANSWERS - English, one line per answer", 180, 1505, 0.8)
    for index, crop in enumerate(
        [c for c in template.crops if c.kind == "short_answer"]
    ):
        b = crop.bbox
        label(image, f"{index + 11}. {crop.prompt}", b.x, b.y - 20, 0.6)
        cv2.rectangle(
            image, (b.x - 8, b.y - 8), (b.x + b.width + 8, b.y + b.height + 8), 120, 1
        )
    essay = next(c for c in template.crops if c.kind == "essay")
    b = essay.bbox
    label(image, "D. EXPLANATION - Three to four lines", 180, 1800, 0.8)
    label(image, f"13. {essay.prompt}", b.x, b.y - 20, 0.6)
    cv2.rectangle(
        image, (b.x - 8, b.y - 8), (b.x + b.width + 8, b.y + b.height + 8), 120, 1
    )
    for y in range(b.y + 55, b.y + b.height, 55):
        cv2.line(image, (b.x + 10, y), (b.x + b.width - 10, y), 220, 1)
    label(
        image,
        "Objective sections: 10 points. Written sections require a teacher rubric.",
        230,
        2195,
        0.6,
    )
    label(
        image,
        "Keep all four markers visible. Erasures / unclear marks need teacher review.",
        230,
        2230,
        0.55,
    )
    return image


def camera_frame(sheet: np.ndarray, *, skewed: bool = False) -> np.ndarray:
    """Synthetic 5MP projective fixture; never model accuracy evidence."""
    h, w = sheet.shape
    source = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    destination = np.float32(
        [[700, 80], [1940, 135], [1840, 1855], [640, 1780]]
        if skewed
        else [[660, 72], [1931, 72], [1931, 1871], [660, 1871]]
    )
    matrix = cv2.getPerspectiveTransform(source, destination)
    return cv2.warpPerspective(sheet, matrix, (2592, 1944), borderValue=45)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "output")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    template = load_template("a4-v1")
    image = render_sheet(template)
    cv2.imwrite(str(args.output / "a4-v1.png"), image)
    # Import only in the generator: reportlab never becomes a Pi service dependency.
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas

    pdf = Canvas(str(args.output / "a4-v1.pdf"), pagesize=A4, invariant=1)
    pdf.setTitle("STEM Science Check - A4-V1")
    pdf.drawImage(
        ImageReader(str(args.output / "a4-v1.png")), 0, 0, width=A4[0], height=A4[1]
    )
    pdf.showPage()
    pdf.save()
    key = resolve_key(template, None)
    for name, marks, skewed in (
        ("a4-perfect", {q: [a] for q, a in key.items()}, False),
        ("a4-skewed", {q: [a] for q, a in key.items()}, True),
        ("a4-blank", {}, False),
    ):
        frame = camera_frame(render_sheet(template, marks), skewed=skewed)
        cv2.imwrite(
            str(args.output / f"{name}.jpg"), frame, [cv2.IMWRITE_JPEG_QUALITY, 95]
        )
    print(f"Wrote printable A4 PDF/PNG and synthetic 5MP fixtures to {args.output}")


if __name__ == "__main__":
    main()
