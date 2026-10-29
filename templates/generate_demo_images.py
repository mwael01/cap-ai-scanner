"""Generate deterministic, clearly labeled synthetic exam JPEGs on the laptop.

Run with: cd edge && uv run python ../templates/generate_demo_images.py
These are integration fixtures, not handwriting samples or model accuracy evidence.
"""

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
FONT = cv2.FONT_HERSHEY_SIMPLEX
INK = (45, 39, 30)
BACKGROUND = (49, 37, 24)


def text(image: np.ndarray, value: str, x: int, y: int, scale: float = 0.7) -> None:
    cv2.putText(image, value, (x, y), FONT, scale, INK, 2, cv2.LINE_AA)


def sheet(*, partial: bool) -> np.ndarray:
    paper = np.full((1800, 1272, 3), 255, dtype=np.uint8)
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    for marker_id, (x, y) in enumerate(
        ((30, 30), (1182, 30), (1182, 1710), (30, 1710))
    ):
        marker = cv2.aruco.generateImageMarker(dictionary, marker_id, 60)
        paper[y : y + 60, x : x + 60] = cv2.cvtColor(marker, cv2.COLOR_GRAY2BGR)
    text(paper, "STEM SCIENCE CHECK", 220, 85, 1.25)
    text(paper, "DEMO / SYNTHETIC EXAM - NOT A STUDENT SUBMISSION", 190, 140, 0.65)
    text(paper, "Student ID: DEMO-002" if partial else "Student ID: DEMO-001", 120, 215)
    text(paper, "A. MULTIPLE CHOICE", 120, 275, 0.9)
    questions = (
        (
            "Which process uses sunlight to make food?",
            ("Respiration", "Photosynthesis", "Fermentation", "Digestion"),
        ),
        ("What is the SI unit of force?", ("Watt", "Joule", "Newton", "Volt")),
        ("What is the chemical formula of water?", ("H2O", "CO2", "O2", "NaCl")),
        ("Which organ pumps blood?", ("Lung", "Liver", "Kidney", "Heart")),
        (
            "Which gas is released in photosynthesis?",
            ("Nitrogen", "Oxygen", "Hydrogen", "Helium"),
        ),
    )
    marks = (
        ((0,), (2,), (0, 2), (), (1,)) if partial else ((1,), (2,), (0,), (3,), (1,))
    )
    for row, (question, options) in enumerate(questions):
        y = 335 + row * 135
        text(paper, f"{row + 1}. {question}", 120, y)
        for option, label in enumerate(options):
            x = 150 + option * 280
            cv2.circle(paper, (x, y + 45), 18, INK, 2, cv2.LINE_AA)
            if option in marks[row]:
                cv2.circle(paper, (x, y + 45), 12, INK, -1, cv2.LINE_AA)
            text(paper, f"{chr(65 + option)} {label}", x + 28, y + 51, 0.50)
    text(paper, "B. TRUE / FALSE", 120, 1040, 0.9)
    statements = (
        "Plants can release oxygen.",
        "Mass is measured in seconds.",
        "A closed circuit can carry current.",
        "Water contains hydrogen.",
        "The Sun is a planet.",
    )
    choices = (
        (False, False, True, None, True)
        if partial
        else (True, False, True, True, False)
    )
    for row, statement in enumerate(statements):
        y = 1105 + row * 55
        text(paper, f"{row + 6}. {statement}", 120, y)
        for value, label, x in ((True, "T", 940), (False, "F", 1070)):
            cv2.rectangle(paper, (x, y - 25), (x + 28, y + 3), INK, 2)
            text(paper, label, x + 40, y)
            if choices[row] is value:
                cv2.line(paper, (x + 4, y - 19), (x + 23, y - 1), INK, 3)
                cv2.line(paper, (x + 23, y - 19), (x + 4, y - 1), INK, 3)
    text(paper, "C. SHORT ANSWERS - TYPED PLACEHOLDERS", 120, 1430, 0.8)
    for row, answer in enumerate(
        ("respiration", "") if partial else ("photosynthesis", "oxygen")
    ):
        y = 1480 + row * 95
        cv2.rectangle(paper, (120, y), (1150, y + 70), (175, 170, 160), 2)
        text(paper, f"{row + 11}.", 140, y + 45)
        text(paper, answer, 215, y + 45, 0.9)
    text(
        paper,
        "DEMO IMAGE | No OCR, score, or AI confidence is claimed",
        190,
        1745,
        0.58,
    )
    frame = np.full((1944, 2592, 3), BACKGROUND, dtype=np.uint8)
    frame[72:1872, 660:1932] = paper
    cv2.putText(
        frame, "SYNTHETIC DEMO", (45, 80), FONT, 1.0, (225, 218, 200), 2, cv2.LINE_AA
    )
    return frame


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "edge" / "demo_images")
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    perfect = sheet(partial=False)
    partial = sheet(partial=True)
    transform = cv2.getRotationMatrix2D((1296, 972), 12, 0.88)
    skewed = cv2.warpAffine(perfect, transform, (2592, 1944), borderValue=BACKGROUND)
    skewed = cv2.convertScaleAbs(skewed, alpha=0.82)
    blurry = cv2.GaussianBlur(perfect, (41, 41), 10)
    missing = perfect.copy()
    missing[90:180, 1830:1920] = 255  # Cover upper-right marker ID 1.
    dark = cv2.convertScaleAbs(perfect, alpha=0.25)
    # Simulate a broad shadow without changing the page geometry.
    gradient = np.linspace(0.20, 1.0, perfect.shape[1], dtype=np.float32)
    uneven = np.clip(perfect * gradient[None, :, None], 0, 255).astype(np.uint8)
    catalog = []
    for sample_id, label, image in (
        ("demo-perfect", "Correct marked answers (synthetic)", perfect),
        ("demo-partial", "Wrong, blank, and multiple marks (synthetic)", partial),
        ("demo-skewed", "Rotated and dimmed sheet (synthetic)", skewed),
        ("demo-blurry", "Out-of-focus sheet (synthetic)", blurry),
        ("demo-missing-marker", "Covered corner marker (synthetic)", missing),
        ("demo-dark", "Insufficient light (synthetic)", dark),
        ("demo-uneven-light", "Broad lighting gradient (synthetic)", uneven),
    ):
        capture_name = f"{sample_id}.jpg"
        preview_name = f"{sample_id}-preview.jpg"
        preview = cv2.resize(image, (640, 480), interpolation=cv2.INTER_AREA)
        for filename, pixels in ((capture_name, image), (preview_name, preview)):
            ok, encoded = cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, 95])
            if not ok:
                raise RuntimeError(f"JPEG encoding failed: {filename}")
            (output / filename).write_bytes(encoded.tobytes())
        catalog.append(
            {
                "id": sample_id,
                "label": label,
                "capture": capture_name,
                "preview": preview_name,
            }
        )
    (output / "catalog.json").write_text(
        json.dumps({"synthetic": True, "samples": catalog}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Generated {len(catalog)} synthetic capture/preview pairs in {output}")


if __name__ == "__main__":
    main()
