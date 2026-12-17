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
    fill: int = 20,
) -> None:
    """Fit complete text; refuse overflow instead of truncating exam content."""
    if not value:
        return
    if any("\u0600" <= c <= "\u06ff" for c in value) and not features.check_feature(
        "raqm"
    ):
        raise StudentError("Arabic printing requires a Pillow build with RAQM support")
    for current_size in range(size, 13, -1):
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
            line_step = current_size + 7
            for index, line in enumerate(wrapped):
                draw.text(
                    (x, y + index * line_step),
                    line,
                    fill=fill,
                    font=current_font,
                    anchor="lt",
                )
            return
    raise StudentError("Printed text is too long for its field; shorten it")


def _draw_pill(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    text: str,
    *,
    fill: int,
    text_fill: int,
    size: int = 20,
    outline: int | None = None,
) -> None:
    draw.rounded_rectangle(
        box, radius=8, fill=fill, outline=outline, width=1 if outline is not None else 0
    )
    cx = (box[0] + box[2]) // 2
    cy = (box[1] + box[3]) // 2
    draw.text((cx, cy), text, fill=text_fill, font=font(size), anchor="mm")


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
    page_questions = [q for q in template.questions if q.page == page]
    page_crops = [c for c in template.crops if c.page == page]
    first_card_top = min((q.bbox.y for q in page_questions), default=634)
    section_y = min(588, first_card_top - 46)

    # Top academic header band (safely centered between top ArUco markers 0 and 1).
    total_points = sum(q.points for q in [*template.questions, *template.crops])
    draw.rectangle((232, 76, 1422, 84), fill=25)
    draw_text(
        draw,
        f"CAP-AI SCANNER  ·  OFFICIAL ASSESSMENT SHEET  ·  {total_points:g} POINTS",
        232,
        92,
        1190,
        size=18,
        fill=95,
    )
    draw_text(draw, template.title, 232, 118, 1190, size=36, lines=2, fill=15)
    draw.line((232, 208, 1422, 208), fill=45, width=2)

    # Student and metadata card (40 px white quiet zone to the left of QR zone).
    draw.rounded_rectangle(
        (180, 230, 1130, min(550, section_y - 12)),
        radius=14,
        fill=248,
        outline=140,
        width=2,
    )
    draw_text(draw, "STUDENT NAME", 204, 243, 620, size=15, fill=100)
    draw_text(draw, student["name"], 204, 264, 640, size=30, fill=15)
    draw.line((864, 246, 864, 314), fill=210, width=1)
    draw_text(draw, "SCHOOL ID", 884, 243, 226, size=15, fill=100)
    draw_text(draw, student["student_code"], 884, 266, 226, size=27, fill=15)

    draw.line((198, 326, 1112, 326), fill=210, width=1)
    metadata = template.print_metadata
    columns = (
        ("SUBJECT", metadata.get("subject", "").strip() or "—", 204, 290),
        ("CLASS", metadata.get("class_name", "").strip() or "—", 522, 310),
        ("DATE", metadata.get("date", "").strip() or "—", 864, 246),
    )
    for col_label, col_value, cx, cw in columns:
        draw_text(draw, col_label, cx, 338, cw, size=15, fill=100)
        draw_text(draw, col_value, cx, 360, cw, size=25, fill=20)
    draw.line((506, 340, 506, 404), fill=215, width=1)
    draw.line((848, 340, 848, 404), fill=215, width=1)

    draw.line((198, 418, 1112, 418), fill=210, width=1)
    draw_text(draw, "INSTRUCTIONS", 204, 429, 906, size=15, fill=100)
    draw_text(
        draw,
        metadata.get("instructions", "").strip()
        or "Fill one bubble completely for each question. Erase changes cleanly.",
        204,
        451,
        906,
        size=22,
        lines=2,
        fill=45,
    )

    # Subtle QR caption positioned cleanly below the QR quiet zone.
    draw.text(
        (zone.x + zone.width // 2, zone.y + zone.height + 16),
        "PAPER QR · DO NOT MARK",
        fill=105,
        font=font(15),
        anchor="mm",
    )

    # Section banner above question cards.
    section_title = (
        "SECTION A  ·  OBJECTIVE QUESTIONS (FILL ONE BUBBLE COMPLETELY)"
        if page_questions
        else "SECTION B  ·  WRITTEN RESPONSES (WRITE CLEARLY IN DARK PEN)"
    )
    draw.rectangle((180, section_y, 190, section_y + 28), fill=25)
    draw_text(draw, section_title, 204, section_y, 926, size=21, fill=25)
    divider_end = 1130 if section_y + 34 <= zone.y + zone.height + 24 else 1460
    draw.line((180, section_y + 34, divider_end, section_y + 34), fill=165, width=1)

    # Objective question cards (preserve pure white bubble interiors for OMR).
    for q in page_questions:
        bx, by, bw, bh = q.bbox.x, q.bbox.y, q.bbox.width, q.bbox.height
        draw.rounded_rectangle(
            (bx, by, bx + bw, by + bh), radius=12, fill=255, outline=175, width=2
        )
        draw.rounded_rectangle(
            (bx + 2, by + 2, bx + bw - 2, by + 124), radius=10, fill=248
        )
        draw.rectangle((bx + 2, by + 114, bx + bw - 2, by + 124), fill=248)
        draw.line((bx + 10, by + 124, bx + bw - 10, by + 124), fill=215, width=1)

        _draw_pill(
            draw,
            (bx + 18, by + 18, bx + 94, by + 56),
            q.id.upper(),
            fill=30,
            text_fill=255,
            size=22,
        )
        pts_text = f"{q.points:g} pt" if q.points == 1 else f"{q.points:g} pts"
        _draw_pill(
            draw,
            (bx + bw - 118, by + 18, bx + bw - 18, by + 54),
            pts_text,
            fill=232,
            text_fill=35,
            size=19,
        )
        draw_text(
            draw, q.prompt, bx + 112, by + 16, bw - 246, size=27, lines=3, fill=15
        )

        for option in q.options:
            b = option.outline
            draw.ellipse((b.x, b.y, b.x + 42, b.y + 42), fill=255, outline=25, width=3)
            if option.label in (marks or {}).get(q.id, []):
                draw.ellipse((b.x + 7, b.y + 7, b.x + 35, b.y + 35), fill=20)
            draw_text(
                draw,
                f"{option.label}. {option.text}",
                b.x + 58,
                b.y + 3,
                535,
                size=25,
                lines=2,
                fill=20,
            )

    # Written response cards (crop.bbox strictly wraps the pure white writing area).
    for crop in page_crops:
        cb = crop.bbox
        card_top = cb.y - 116
        card_bottom = cb.y + cb.height + 12
        draw.rounded_rectangle(
            (180, card_top, 1460, card_bottom),
            radius=12,
            fill=255,
            outline=175,
            width=2,
        )
        draw.rounded_rectangle(
            (182, card_top + 2, 1458, cb.y - 10), radius=10, fill=248
        )
        draw.rectangle((182, cb.y - 20, 1458, cb.y - 10), fill=248)
        _draw_pill(
            draw,
            (198, card_top + 16, 276, card_top + 54),
            crop.id.upper(),
            fill=30,
            text_fill=255,
            size=22,
        )
        pts_text = f"{crop.points:g} pt" if crop.points == 1 else f"{crop.points:g} pts"
        _draw_pill(
            draw,
            (1342, card_top + 16, 1442, card_top + 52),
            pts_text,
            fill=232,
            text_fill=35,
            size=19,
        )
        draw_text(
            draw, crop.prompt, 294, card_top + 14, 1030, size=25, lines=3, fill=15
        )
        # Border sits 4 px outside crop.bbox so sliced crops stay border-free.
        draw.rectangle(
            (cb.x - 4, cb.y - 4, cb.x + cb.width + 4, cb.y + cb.height + 4),
            fill=255,
            outline=115,
            width=2,
        )
        for line_y in range(cb.y + 64, cb.y + cb.height - 14, 64):
            draw.line(
                (cb.x + 12, line_y, cb.x + cb.width - 12, line_y), fill=218, width=1
            )

    # Footer bar (cleanly centered between bottom ArUco markers 3 and 2).
    draw.line((232, 2092, 1422, 2092), fill=145, width=2)
    draw_text(
        draw,
        f"Exam {exam_id[:12]}  ·  Copy {attempt_id[:12]}",
        232,
        2114,
        980,
        size=22,
        fill=65,
    )
    _draw_pill(
        draw,
        (1254, 2106, 1422, 2146),
        f"Page {page} / {template.page_count}",
        fill=238,
        text_fill=25,
        size=20,
        outline=155,
    )
    draw_text(
        draw,
        "Print A4 at 100% (Actual Size)  ·  "
        "Keep all four corner markers and QR unobstructed.",
        232,
        2178,
        1190,
        size=20,
        fill=85,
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
