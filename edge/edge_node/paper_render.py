"""Offline A4 raster/PDF rendering, with lossless QR/OMR geometry."""

import io
import zlib
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, features

from edge_node.layout import Template
from edge_node.student_identity import PAPER_PREFIX, encode_qr
from edge_node.student_models import StudentError

FONT_PATH = Path(__file__).parent / "assets" / "Cairo.ttf"


@lru_cache(maxsize=64)
def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_PATH), size)


def draw_text(
    draw: ImageDraw.ImageDraw,
    value: str,
    x: int,
    y: int,
    width: int,
    *,
    size: int = 28,
    lines: int = 1,
) -> None:
    """Fit complete text; refuse overflow instead of truncating exam content."""
    if any("\u0600" <= c <= "\u06ff" for c in value) and not features.check_feature(
        "raqm"
    ):
        raise StudentError("Arabic printing requires a Pillow build with RAQM support")
    for current_size in range(size, 17, -1):
        current_font = font(current_size)
        wrapped: list[str] = []
        line = ""
        for word in value.split():
            candidate = f"{line} {word}".strip()
            if draw.textlength(candidate, font=current_font) <= width:
                line = candidate
            else:
                if line:
                    wrapped.append(line)
                line = word
        if line:
            wrapped.append(line)
        if len(wrapped) <= lines and all(
            draw.textlength(line, font=current_font) <= width for line in wrapped
        ):
            for index, line in enumerate(wrapped):
                draw.text(
                    (x, y + index * (size + 8)),
                    line,
                    fill=20,
                    font=current_font,
                    anchor="lt",
                )
            return
    raise StudentError("Printed text is too long for its field; shorten it")


def render_paper(
    template: Template,
    exam_id: str,
    student: dict,
    attempt_id: str,
    page: int,
    marks: dict[str, list[str]] | None = None,
) -> np.ndarray:
    if not template.packet or not 1 <= page <= template.page_count:
        raise StudentError("Select a valid page of a printable exam")
    pixels = np.full((template.height, template.width), 255, np.uint8)
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    for marker_id, box in template.markers.items():
        pixels[box.slices()] = cv2.aruco.generateImageMarker(
            dictionary, int(marker_id), box.width
        )
    zone = template.qr_zone
    payload = (
        f"{PAPER_PREFIX}{exam_id}:{student['id']}:{attempt_id}:"
        f"{page}:{template.page_count}"
    )
    # Uppercase IDs let the encoder use the denser QR alphanumeric mode.
    pixels[zone.slices()] = encode_qr(payload.upper(), zone.width, integer_modules=True)
    image = Image.fromarray(pixels)
    draw = ImageDraw.Draw(image)
    draw_text(draw, template.title, 250, 85, 1150, size=42, lines=2)
    draw_text(draw, f"Name: {student['name']}", 180, 245, 950, size=32)
    draw_text(draw, f"Student ID: {student['student_code']}", 180, 300, 950)
    metadata = template.print_metadata
    for label, value, y in (
        ("Subject", metadata.get("subject", ""), 350),
        ("Class", metadata.get("class_name", ""), 395),
        ("Date", metadata.get("date", ""), 440),
    ):
        draw_text(draw, f"{label}: {value}", 180, y, 950)
    draw_text(draw, metadata.get("instructions", ""), 180, 505, 940, size=24, lines=2)
    for q in template.questions:
        if q.page != page:
            continue
        draw_text(
            draw,
            f"{q.id[1:]}. {q.prompt} ({q.points:g} pt)",
            190,
            q.bbox.y + 10,
            1250,
            size=30,
            lines=3,
        )
        for option in q.options:
            b = option.outline
            draw.ellipse((b.x, b.y, b.x + 42, b.y + 42), outline=20, width=2)
            if option.label in (marks or {}).get(q.id, []):
                draw.ellipse((b.x + 6, b.y + 6, b.x + 36, b.y + 36), fill=20)
            draw_text(
                draw,
                f"{option.label}. {option.text}",
                b.x + 60,
                b.y,
                540,
                size=26,
                lines=2,
            )
    draw.line((180, 2085, 1474, 2085), fill=170, width=1)
    draw_text(
        draw,
        f"Page {page} of {template.page_count} | Exam {exam_id[:12]} "
        f"| Copy {attempt_id[:12]}",
        250,
        2130,
        1150,
        size=23,
    )
    draw_text(
        draw,
        "A4 - print at 100%. Keep all four corner markers visible.",
        250,
        2190,
        1150,
        size=23,
    )
    return np.asarray(image).copy()


def paper_pdf(pages: Iterable[np.ndarray]) -> bytes:
    """Small lossless grayscale PDF writer; only one uncompressed page in memory.

    Fixed A4 MediaBox and Flate streams preserve the exact shared pixel geometry.
    No PDF engine, network fonts, JPEG recompression, or answer key in the file.
    """
    output = io.BytesIO()
    output.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = {1: 0, 2: 0}
    page_ids = []

    def obj(number: int, body: bytes) -> None:
        offsets[number] = output.tell()
        output.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")

    def stream(dictionary: str, body: bytes) -> bytes:
        return (
            f"<<{dictionary} /Length {len(body)}>>\nstream\n".encode()
            + body
            + b"\nendstream"
        )

    for index, pixels in enumerate(pages):
        page_id = 3 + index * 3
        page_ids.append(page_id)
        height, width = pixels.shape
        obj(
            page_id,
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595.275591 841.889764] "
                f"/Resources << /XObject << /Im {page_id + 1} 0 R >> >> "
                f"/Contents {page_id + 2} 0 R >>"
            ).encode(),
        )
        obj(
            page_id + 1,
            stream(
                f"/Type /XObject /Subtype /Image /Width {width} /Height {height} "
                "/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode",
                zlib.compress(pixels.tobytes()),
            ),
        )
        obj(
            page_id + 2,
            stream("", b"q 595.275591 0 0 841.889764 0 0 cm /Im Do Q"),
        )
    obj(1, b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{i} 0 R" for i in page_ids)
    obj(2, f"<< /Type /Pages /Count {len(page_ids)} /Kids [{kids}] >>".encode())
    start = output.tell()
    count = len(offsets) + 1
    output.write(f"xref\n0 {count}\n0000000000 65535 f \n".encode())
    for number in range(1, count):
        output.write(f"{offsets[number]:010d} 00000 n \n".encode())
    output.write(
        (
            f"trailer\n<< /Size {count} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n"
        ).encode()
    )
    return output.getvalue()
