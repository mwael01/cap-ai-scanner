"""Render the versioned A4 sheet; PDF tooling is development-only, never runtime.

Run from edge/: uv run python ../templates/generate_exam.py
"""

import argparse
import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "edge"))
from edge_node.layout import load_template, resolve_key  # noqa: E402
from edge_node.student_models import StudentCreate  # noqa: E402

ROOT = Path(__file__).resolve().parent
from edge_node.sheets import camera_frame, render_sheet  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "output")
    parser.add_argument("--student-ref", help="Existing student's 32-character UUID")
    parser.add_argument("--student-name", default="Demo Student")
    parser.add_argument("--student-code", default="DEMO-001")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    student = None
    if args.student_ref:
        validated = StudentCreate(
            student_code=args.student_code, name=args.student_name
        )
        student = {"id": args.student_ref, **validated.model_dump()}
    template = load_template("a4-student-v1" if student else "a4-v1")
    stem = template.id
    image = render_sheet(template, student=student)
    cv2.imwrite(str(args.output / f"{stem}.png"), image)
    # Import only in the generator: reportlab never becomes a Pi service dependency.
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas

    pdf = Canvas(str(args.output / f"{stem}.pdf"), pagesize=A4, invariant=1)
    pdf.setTitle(f"STEM Science Check - {stem.upper()}")
    pdf.drawImage(
        ImageReader(str(args.output / f"{stem}.png")), 0, 0, width=A4[0], height=A4[1]
    )
    if student:
        # The HTTP print view supports all Unicode names using browser fonts.
        # CLI artifacts are deterministic Latin-text engineering fixtures.
        if not (student["name"] + student["student_code"]).isascii():
            parser.error("For Unicode names use the local student's /sheet print view")
        from reportlab.lib.units import mm

        for value, x, y, width in (
            (student["name"], 37, 26, 130),
            (student["student_code"], 60, 33.5, 108),
        ):
            size = 12
            while pdf.stringWidth(value, "Helvetica", size) > width * mm:
                size -= 0.5
            pdf.setFillColorRGB(1, 1, 1)
            pdf.rect(x * mm, A4[1] - (y + 5) * mm, width * mm, 6 * mm, fill=1, stroke=0)
            pdf.setFillColorRGB(0.1, 0.1, 0.1)
            pdf.setFont("Helvetica", size)
            pdf.drawString(x * mm, A4[1] - (y + 3) * mm, value)
    pdf.showPage()
    pdf.save()
    key = resolve_key(template, None)
    for name, marks, skewed in (
        ("a4-perfect", {q: [a] for q, a in key.items()}, False),
        ("a4-skewed", {q: [a] for q, a in key.items()}, True),
        ("a4-blank", {}, False),
    ):
        frame = camera_frame(render_sheet(template, marks, student), skewed=skewed)
        cv2.imwrite(
            str(args.output / f"{name}.jpg"), frame, [cv2.IMWRITE_JPEG_QUALITY, 95]
        )
    print(f"Wrote printable A4 PDF/PNG and synthetic 5MP fixtures to {args.output}")


if __name__ == "__main__":
    main()
