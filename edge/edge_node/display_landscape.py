"""Readable 240x120 status screens mapped onto the LCD's physical right half."""

from PIL import Image, ImageDraw

from edge_node import display_renderer as base

WIDTH, HEIGHT = 240, 120


def to_panel(image: Image.Image, clockwise: int = 90) -> Image.Image:
    """Rotate without resampling and leave physical columns 0..119 black."""
    if image.size != (WIDTH, HEIGHT) or clockwise not in (90, 270):
        raise ValueError("Expected 240x120 landscape content and rotation 90 or 270")
    method = (
        Image.Transpose.ROTATE_270 if clockwise == 90 else Image.Transpose.ROTATE_90
    )
    panel = Image.new("RGB", (240, 240), "black")
    panel.paste(image.transpose(method), (120, 0))
    return panel


def _text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    *,
    size: int = 12,
    color: tuple[int, int, int] = base.TEXT_WHITE,
    bold: bool = False,
    width: int = 224,
) -> None:
    text = " ".join(str(text).split())
    font = base._load_font(size, bold)
    if font.getlength(text) > width:
        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            if font.getlength(text[:middle] + "...") <= width:
                low = middle
            else:
                high = middle - 1
        text = text[:low] + "..."
    draw.text(xy, text, font=font, fill=color)


def _screen(
    title: str, color: tuple[int, int, int], footer: str
) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGB", (WIDTH, HEIGHT), base.BG_DARK)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 239, 21), fill=base.BG_HEADER)
    draw.rectangle((0, 0, 3, 21), fill=color)
    _text(draw, (8, 3), title, size=12, color=color, bold=True)
    draw.rectangle((0, 102, 239, 119), fill=base.BG_HEADER)
    _text(draw, (8, 104), footer, size=10, color=base.TEXT_MUTED)
    return image, draw


def render_standby(
    ip: str, port: int, mode_name: str = "AUTO-CAPTURE", is_online: bool = True
) -> Image.Image:
    image, draw = _screen("CAP-AI  |  READY", base.COLOR_CYAN, mode_name)
    _text(draw, (8, 29), f"{ip}:{port}", size=14, color=base.COLOR_CYAN)
    _text(draw, (8, 56), "Place exam sheet", size=19, bold=True)
    _text(draw, (8, 82), "Online" if is_online else "Offline - local grading", size=11)
    return image


def render_capturing(detail: str = "EXPOSURE ACTIVE") -> Image.Image:
    image, draw = _screen("SCANNING", base.COLOR_AMBER, "Hold page steady")
    _text(draw, (8, 29), "Capturing...", size=23, bold=True)
    _text(draw, (8, 69), detail, size=13, color=base.COLOR_AMBER)
    return image


def render_quality(
    sharpness: float,
    min_sharpness: float,
    aruco_count: int,
    cov: float,
    max_cov: float = 0.10,
    passed: bool = True,
) -> Image.Image:
    color = base.COLOR_GREEN if passed else base.COLOR_RED
    image, draw = _screen(
        "QUALITY OK" if passed else "CHECK PAPER",
        color,
        "Reading bubbles..." if passed else "Adjust paper and retry",
    )
    _text(draw, (8, 29), f"Focus {sharpness:.0f} / {min_sharpness:.0f}", size=14)
    _text(draw, (8, 53), f"Corner markers: {aruco_count} / 4", size=14)
    _text(draw, (8, 78), f"Lighting CoV {cov:.2f} / {max_cov:.2f}", size=12)
    return image


def render_accepted(
    student_name: str,
    student_id: str | None,
    score: float,
    max_score: float,
    breakdown: str = "",
    timing_ms: float = 0.0,
) -> Image.Image:
    footer = f"Saved locally | {timing_ms:.0f} ms" if timing_ms > 0 else "Saved locally"
    image, draw = _screen("SCAN ACCEPTED", base.COLOR_GREEN, footer)
    _text(draw, (8, 25), student_name or "Unassigned student", size=14, bold=True)
    if student_id:
        _text(draw, (8, 44), f"ID: {student_id}", size=10, color=base.TEXT_MUTED)
    score_text = f"{score:g} / {max_score:g}"
    size = 26
    while size > 10 and base._load_font(size, True).getlength(score_text) > 150:
        size -= 1
    _text(draw, (8, 58), score_text, size=size, bold=True, width=150)
    percentage = score / max_score * 100 if max_score > 0 else 0
    _text(
        draw, (166, 65), f"{percentage:.0f}%", size=17, color=base.COLOR_GREEN, width=66
    )
    _text(draw, (8, 89), breakdown, size=9, color=base.TEXT_MUTED)
    return image


def render_rejected(
    reason: str, detail: str | None = None, advice: str = "HOLD SHEET FLAT & STILL"
) -> Image.Image:
    image, draw = _screen("RETRY SCAN", base.COLOR_RED, advice)
    _text(draw, (8, 29), reason, size=15, bold=True)
    _text(draw, (8, 58), detail or "Check alignment, focus and lighting", size=12)
    _text(
        draw, (8, 82), "Adjust the sheet and try again", size=11, color=base.COLOR_AMBER
    )
    return image


def render_gate(gate_state: str, message: str) -> Image.Image:
    color = base.COLOR_PURPLE if gate_state == "REMOVE_SHEET" else base.COLOR_CYAN
    image, draw = _screen(gate_state.replace("_", " "), color, "Auto capture")
    _text(draw, (8, 41), message, size=16, bold=True)
    _text(draw, (8, 78), "CAP-AI SCANNER", size=11, color=base.TEXT_MUTED)
    return image


def render_test_pattern(speed_hz: int = 8_000_000) -> Image.Image:
    image, draw = _screen("LANDSCAPE 240 x 120", base.COLOR_CYAN, "Working right half")
    for index, color in enumerate(("red", "green", "blue", "white")):
        x = 8 + index * 58
        draw.rectangle((x, 29, x + 49, 62), fill=color)
    _text(draw, (8, 76), f"TOP ^   {speed_hz / 1_000_000:g} MHz SPI", size=12)
    draw.rectangle((0, 0, 239, 119), outline=base.TEXT_WHITE)
    return image


def render_spatial_pattern(region: str) -> Image.Image:
    if region not in ("left", "right", "top", "bottom", "geometry"):
        raise ValueError("Unknown spatial test region")
    # Covered-half mode keeps even legacy diagnostic requests in the usable area.
    return render_test_pattern()
