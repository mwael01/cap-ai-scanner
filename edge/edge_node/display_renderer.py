"""UI rendering engine for the 240x240 ST7789 display using Pillow."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PIL import Image, ImageDraw, ImageFont

if TYPE_CHECKING:
    pass

WIDTH = 240
HEIGHT = 240

# Palette
BG_DARK = (15, 23, 42)  # #0F172A
BG_HEADER = (30, 41, 59)  # #1E293B
BG_CARD = (30, 41, 59)  # #1E293B
BORDER_COLOR = (51, 65, 85)  # #334155
TEXT_WHITE = (248, 250, 252)  # #F8FAFC
TEXT_MUTED = (148, 163, 184)  # #94A3B8
COLOR_CYAN = (56, 189, 248)  # #38BDF8
COLOR_GREEN = (16, 185, 129)  # #10B981
COLOR_AMBER = (245, 158, 11)  # #F59E0B
COLOR_RED = (239, 68, 68)  # #EF4444
COLOR_PURPLE = (139, 92, 246)  # #8B5CF6


def _load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    """Load standard system TTF or fallback to default bitmap font."""
    font_candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf"
        if bold
        else "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf",
        "/usr/share/fonts/adwaita-sans-fonts/AdwaitaSans-Regular.ttf",
        "/usr/share/fonts/google-carlito-fonts/Carlito-Bold.ttf"
        if bold
        else "/usr/share/fonts/google-carlito-fonts/Carlito-Regular.ttf",
    ]
    for path in font_candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def render_standby(
    ip: str, port: int, mode_name: str = "AUTO-CAPTURE", is_online: bool = True
) -> Image.Image:
    """Screen 1: Standby & Alignment mode with IP banner and placement guide."""
    img = Image.new("RGB", (WIDTH, HEIGHT), BG_DARK)
    draw = ImageDraw.Draw(img)

    f_title = _load_font(13, bold=True)
    f_bold = _load_font(11, bold=True)
    f_small = _load_font(10, bold=False)

    # Top Header
    draw.rectangle([(0, 0), (WIDTH, 30)], fill=BG_HEADER)
    draw.text((10, 8), "CAP-AI SCANNER", fill=TEXT_WHITE, font=f_title)
    # Status Dot
    dot_color = COLOR_GREEN if is_online else COLOR_AMBER
    draw.ellipse([(216, 10), (226, 20)], fill=dot_color)

    # Network Pill
    draw.rounded_rectangle(
        [(10, 36), (230, 60)], radius=4, fill=BG_CARD, outline=BORDER_COLOR
    )
    ip_text = f"http://{ip}:{port}/"
    draw.text((18, 41), ip_text, fill=COLOR_CYAN, font=f_small)

    # Visual Alignment Guide (A4 Target Outline)
    box_x0, box_y0, box_x1, box_y1 = 36, 70, 204, 186
    draw.rounded_rectangle(
        [(box_x0, box_y0), (box_x1, box_y1)],
        radius=6,
        outline=(71, 85, 105),
        width=2,
    )

    # Simulated 4 ArUco Markers at corners
    marker_size = 14
    for mx, my, tag in [
        (box_x0 + 4, box_y0 + 4, "0"),
        (box_x1 - 4 - marker_size, box_y0 + 4, "1"),
        (box_x1 - 4 - marker_size, box_y1 - 4 - marker_size, "2"),
        (box_x0 + 4, box_y1 - 4 - marker_size, "3"),
    ]:
        draw.rectangle(
            [(mx, my), (mx + marker_size, my + marker_size)],
            fill=(15, 23, 42),
            outline=COLOR_CYAN,
        )
        draw.text((mx + 4, my + 1), tag, fill=COLOR_CYAN, font=f_small)

    # Center placement crosshair
    cx, cy = (box_x0 + box_x1) // 2, (box_y0 + box_y1) // 2
    draw.line([(cx - 16, cy), (cx + 16, cy)], fill=(100, 116, 139), width=1)
    draw.line([(cx, cy - 16), (cx, cy + 16)], fill=(100, 116, 139), width=1)
    draw.text((cx, cy - 8), "ALIGN A4", fill=TEXT_MUTED, font=f_small, anchor="mm")

    # Mode Tag
    draw.rounded_rectangle([(10, 192), (105, 210)], radius=3, fill=(30, 41, 59))
    draw.text((16, 195), mode_name, fill=TEXT_MUTED, font=f_small)

    # Footer Prompt
    draw.rectangle([(0, 216), (WIDTH, HEIGHT)], fill=(5, 150, 105))
    draw.text(
        (WIDTH // 2, 228),
        "PLACE EXAM SHEET",
        fill=TEXT_WHITE,
        font=f_bold,
        anchor="mm",
    )

    return img


def render_capturing(detail: str = "EXPOSURE ACTIVE") -> Image.Image:
    """Screen 2: Capturing frame notification with shutter indicator."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (11, 19, 43))
    draw = ImageDraw.Draw(img)

    f_title = _load_font(13, bold=True)
    f_hero = _load_font(16, bold=True)
    f_body = _load_font(11, bold=False)

    draw.rectangle([(0, 0), (WIDTH, 30)], fill=BG_HEADER)
    draw.text((10, 8), "CAP-AI SCANNER", fill=TEXT_WHITE, font=f_title)

    # Pulse / Camera Icon Graphic
    cx, cy = WIDTH // 2, 95
    draw.ellipse(
        [(cx - 36, cy - 36), (cx + 36, cy + 36)],
        outline=COLOR_AMBER,
        width=3,
    )
    draw.ellipse(
        [(cx - 20, cy - 20), (cx + 20, cy + 20)],
        fill=COLOR_AMBER,
    )

    draw.text(
        (WIDTH // 2, 155),
        "CAPTURING...",
        fill=TEXT_WHITE,
        font=f_hero,
        anchor="mm",
    )
    draw.text(
        (WIDTH // 2, 180),
        detail,
        fill=COLOR_AMBER,
        font=f_body,
        anchor="mm",
    )

    draw.rectangle([(0, 214), (WIDTH, HEIGHT)], fill=(30, 41, 59))
    draw.text(
        (WIDTH // 2, 227),
        "HOLD PAGE STEADY",
        fill=TEXT_MUTED,
        font=f_body,
        anchor="mm",
    )
    return img


def render_quality(
    sharpness: float,
    min_sharpness: float,
    aruco_count: int,
    cov: float,
    max_cov: float = 0.10,
    passed: bool = True,
) -> Image.Image:
    """Screen 3: Quality Telemetry screen."""
    img = Image.new("RGB", (WIDTH, HEIGHT), BG_DARK)
    draw = ImageDraw.Draw(img)

    f_title = _load_font(13, bold=True)
    f_bold = _load_font(12, bold=True)
    f_body = _load_font(11, bold=False)
    f_small = _load_font(10, bold=False)

    header_color = COLOR_GREEN if passed else COLOR_RED
    header_text = "QUALITY CHECK: OK" if passed else "QUALITY REJECTED"
    draw.rectangle([(0, 0), (WIDTH, 32)], fill=header_color)
    draw.text((WIDTH // 2, 16), header_text, fill=TEXT_WHITE, font=f_title, anchor="mm")

    # 3 Metric Cards
    # Card 1: Sharpness
    sharp_ok = sharpness >= min_sharpness
    c1_color = COLOR_GREEN if sharp_ok else COLOR_RED
    draw.rounded_rectangle(
        [(10, 42), (230, 90)], radius=4, fill=BG_CARD, outline=BORDER_COLOR
    )
    draw.text((18, 48), "FOCUS / SHARPNESS", fill=TEXT_MUTED, font=f_small)
    draw.text(
        (18, 65),
        f"{sharpness:.1f} Var",
        fill=c1_color,
        font=f_bold,
    )
    draw.text(
        (140, 67),
        f"(Min: {min_sharpness:.0f})",
        fill=TEXT_MUTED,
        font=f_small,
    )

    # Card 2: ArUco Markers
    aruco_ok = aruco_count == 4
    c2_color = COLOR_GREEN if aruco_ok else COLOR_RED
    draw.rounded_rectangle(
        [(10, 98), (230, 146)], radius=4, fill=BG_CARD, outline=BORDER_COLOR
    )
    draw.text((18, 104), "ARUCO CORNERS (0-3)", fill=TEXT_MUTED, font=f_small)
    draw.text(
        (18, 121),
        f"{aruco_count}/4 Detected",
        fill=c2_color,
        font=f_bold,
    )
    draw.text((140, 123), "[0, 1, 2, 3]", fill=TEXT_MUTED, font=f_small)

    # Card 3: Lighting CoV
    cov_ok = cov <= max_cov
    c3_color = COLOR_GREEN if cov_ok else COLOR_RED
    draw.rounded_rectangle(
        [(10, 154), (230, 202)], radius=4, fill=BG_CARD, outline=BORDER_COLOR
    )
    draw.text((18, 160), "LIGHTING UNIFORMITY", fill=TEXT_MUTED, font=f_small)
    draw.text((18, 177), f"CoV: {cov:.3f}", fill=c3_color, font=f_bold)
    draw.text(
        (140, 179),
        f"(Max: {max_cov:.2f})",
        fill=TEXT_MUTED,
        font=f_small,
    )

    # Bottom status
    draw.rectangle([(0, 214), (WIDTH, HEIGHT)], fill=BG_HEADER)
    status_msg = "ANALYZING BUBBLES..." if passed else "RETRY SCAN"
    draw.text(
        (WIDTH // 2, 227),
        status_msg,
        fill=TEXT_WHITE,
        font=f_body,
        anchor="mm",
    )
    return img


def render_accepted(
    student_name: str,
    student_id: str | None,
    score: float,
    max_score: float,
    breakdown: str = "",
    timing_ms: float = 0.0,
) -> Image.Image:
    """Screen 4A: Result Accepted with student info, score hero card, and latency."""
    img = Image.new("RGB", (WIDTH, HEIGHT), BG_DARK)
    draw = ImageDraw.Draw(img)

    f_title = _load_font(13, bold=True)
    f_hero = _load_font(22, bold=True)
    f_bold = _load_font(11, bold=True)
    f_small = _load_font(10, bold=False)

    # Header
    draw.rectangle([(0, 0), (WIDTH, 34)], fill=COLOR_GREEN)
    draw.text(
        (WIDTH // 2, 17),
        "✔ SCAN ACCEPTED",
        fill=TEXT_WHITE,
        font=f_title,
        anchor="mm",
    )

    # Student Badge
    id_str = f" (#{student_id})" if student_id else ""
    draw.rounded_rectangle(
        [(10, 42), (230, 72)], radius=4, fill=BG_CARD, outline=BORDER_COLOR
    )
    display_name = student_name if len(student_name) <= 22 else student_name[:20] + ".."
    draw.text(
        (16, 48), f"Student: {display_name}{id_str}", fill=TEXT_WHITE, font=f_bold
    )

    # Score Hero Card
    draw.rounded_rectangle(
        [(10, 78), (230, 160)], radius=6, fill=BG_CARD, outline=COLOR_GREEN, width=2
    )
    pct = (score / max_score * 100.0) if max_score > 0 else 0.0
    score_str = f"{score:.1f} / {max_score:.1f}".replace(".0", "")
    draw.text(
        (WIDTH // 2, 108),
        score_str,
        fill=TEXT_WHITE,
        font=f_hero,
        anchor="mm",
    )
    draw.text(
        (WIDTH // 2, 138),
        f"({pct:.1f}% Score)",
        fill=COLOR_GREEN,
        font=f_bold,
        anchor="mm",
    )

    # Breakdown Card
    if breakdown:
        draw.rounded_rectangle([(10, 166), (230, 196)], radius=4, fill=BG_CARD)
        draw.text(
            (WIDTH // 2, 181),
            breakdown,
            fill=TEXT_MUTED,
            font=f_small,
            anchor="mm",
        )

    # Footer with timing
    draw.rectangle([(0, 214), (WIDTH, HEIGHT)], fill=BG_HEADER)
    t_str = (
        f"⏱ {timing_ms:.0f} ms | SAVED OFFLINE" if timing_ms > 0 else "SAVED OFFLINE"
    )
    draw.text(
        (WIDTH // 2, 227),
        t_str,
        fill=TEXT_MUTED,
        font=f_small,
        anchor="mm",
    )
    return img


def render_rejected(
    reason: str, detail: str | None = None, advice: str = "HOLD SHEET FLAT & STILL"
) -> Image.Image:
    """Screen 4B: Result Rejected with reason badge and operator guidance."""
    img = Image.new("RGB", (WIDTH, HEIGHT), BG_DARK)
    draw = ImageDraw.Draw(img)

    f_title = _load_font(13, bold=True)
    f_body = _load_font(11, bold=False)
    f_bold = _load_font(11, bold=True)
    f_small = _load_font(10, bold=False)

    # Header
    draw.rectangle([(0, 0), (WIDTH, 34)], fill=COLOR_RED)
    draw.text(
        (WIDTH // 2, 17),
        "✖ SCAN REJECTED",
        fill=TEXT_WHITE,
        font=f_title,
        anchor="mm",
    )

    # Cause Card
    draw.rounded_rectangle(
        [(10, 46), (230, 120)], radius=5, fill=BG_CARD, outline=COLOR_RED, width=1
    )
    draw.text((16, 54), "REJECTION CAUSE:", fill=COLOR_RED, font=f_small)
    draw.text((16, 72), reason[:28], fill=TEXT_WHITE, font=f_bold)
    if detail:
        draw.text((16, 94), detail[:32], fill=TEXT_MUTED, font=f_small)

    # Guidance Card
    draw.rounded_rectangle(
        [(10, 130), (230, 198)], radius=5, fill=BG_CARD, outline=BORDER_COLOR
    )
    draw.text((16, 138), "WHAT TO DO:", fill=COLOR_AMBER, font=f_small)
    draw.text((16, 158), advice, fill=TEXT_WHITE, font=f_body)
    draw.text(
        (16, 178),
        "Check alignment with corner markers.",
        fill=TEXT_MUTED,
        font=f_small,
    )

    # Footer
    draw.rectangle([(0, 214), (WIDTH, HEIGHT)], fill=BG_HEADER)
    draw.text(
        (WIDTH // 2, 227),
        "RETRYING ON STABLE SHEET...",
        fill=TEXT_MUTED,
        font=f_small,
        anchor="mm",
    )
    return img


def render_gate(gate_state: str, message: str) -> Image.Image:
    """Screen 5: Auto-capture paper gate state notification."""
    img = Image.new("RGB", (WIDTH, HEIGHT), BG_DARK)
    draw = ImageDraw.Draw(img)

    f_title = _load_font(13, bold=True)
    f_body = _load_font(11, bold=False)
    f_hero = _load_font(15, bold=True)

    color_map = {
        "WAITING": COLOR_CYAN,
        "MOTION": COLOR_AMBER,
        "STABLE": COLOR_AMBER,
        "CONFIRMING": COLOR_CYAN,
        "REMOVE_SHEET": COLOR_PURPLE,
    }
    banner_color = color_map.get(gate_state, COLOR_CYAN)

    draw.rectangle([(0, 0), (WIDTH, 34)], fill=BG_HEADER)
    draw.text(
        (WIDTH // 2, 17),
        f"GATE: {gate_state}",
        fill=banner_color,
        font=f_title,
        anchor="mm",
    )

    # Center Message Box
    draw.rounded_rectangle(
        [(12, 60), (228, 170)], radius=6, fill=BG_CARD, outline=banner_color, width=2
    )
    draw.text(
        (WIDTH // 2, 105),
        message,
        fill=TEXT_WHITE,
        font=f_hero,
        anchor="mm",
    )

    draw.rectangle([(0, 214), (WIDTH, HEIGHT)], fill=BG_HEADER)
    draw.text(
        (WIDTH // 2, 227),
        "AUTO-CAPTURE ACTIVE",
        fill=TEXT_MUTED,
        font=f_body,
        anchor="mm",
    )
    return img


def render_spatial_pattern(region: str) -> Image.Image:
    """Draw one labeled half with the other half strictly black, or a grid."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = _load_font(12, bold=True)
    regions = {
        "left": ((0, 0, 119, 239), (180, 0, 0), "LEFT x=0..119", (60, 120)),
        "right": ((120, 0, 239, 239), (0, 0, 180), "RIGHT x=120..239", (180, 120)),
        "top": ((0, 0, 239, 119), (0, 140, 0), "TOP y=0..119", (120, 60)),
        "bottom": (
            (0, 120, 239, 239),
            (140, 0, 140),
            "BOTTOM y=120..239",
            (120, 180),
        ),
    }
    if region in regions:
        box, color, label, center = regions[region]
        draw.rectangle(box, fill=color)
        draw.text(center, label, fill=TEXT_WHITE, font=font, anchor="mm")
    elif region == "geometry":
        for x in range(0, WIDTH, 30):
            for y in range(0, HEIGHT, 30):
                draw.rectangle(
                    (x, y, x + 29, y + 29),
                    outline=(100, 100, 100),
                )
                draw.text((x + 2, y + 3), str(x), fill=TEXT_WHITE, font=font)
                draw.text((x + 2, y + 16), str(y), fill=COLOR_CYAN, font=font)
        draw.line((119, 0, 119, 239), fill=COLOR_RED, width=2)
        draw.line((0, 119, 239, 119), fill=COLOR_GREEN, width=2)
        draw.rectangle((0, 0, 239, 239), outline=TEXT_WHITE)
    else:
        raise ValueError("Unknown spatial test region")
    return img


def render_test_pattern(speed_hz: int = 8_000_000) -> Image.Image:
    """Diagnostic test pattern with color bars, geometry, and resolution labels."""
    img = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Seven color bars
    colors = [
        (255, 255, 255),
        (255, 255, 0),
        (0, 255, 255),
        (0, 255, 0),
        (255, 0, 255),
        (255, 0, 0),
        (0, 0, 255),
    ]
    bar_w = WIDTH // len(colors)
    for i, c in enumerate(colors):
        draw.rectangle([(i * bar_w, 0), ((i + 1) * bar_w, 140)], fill=c)

    # Lower geometry check
    draw.rectangle([(10, 150), (230, 230)], fill=BG_DARK, outline=(255, 255, 255))
    f = _load_font(11, bold=True)
    draw.text(
        (WIDTH // 2, 170), "ST7789 240x240 IPS", fill=TEXT_WHITE, font=f, anchor="mm"
    )
    draw.text(
        (WIDTH // 2, 195),
        f"{speed_hz / 1_000_000:g} MHz SPI0 | RGB565",
        fill=COLOR_CYAN,
        font=f,
        anchor="mm",
    )
    draw.text(
        (WIDTH // 2, 215),
        "CHECK COLORS & BORDER",
        fill=COLOR_GREEN,
        font=f,
        anchor="mm",
    )

    draw.rectangle((0, 0, WIDTH - 1, HEIGHT - 1), outline=TEXT_WHITE)
    for text, position, anchor in [
        ("TL", (3, 3), "lt"),
        ("TR", (WIDTH - 4, 3), "rt"),
        ("BL", (3, HEIGHT - 4), "lb"),
        ("BR", (WIDTH - 4, HEIGHT - 4), "rb"),
    ]:
        draw.text(
            position,
            text,
            fill=(0, 0, 0),
            stroke_fill=TEXT_WHITE,
            stroke_width=1,
            font=f,
            anchor=anchor,
        )

    return img
