import io
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw, ImageFont

KYIV_TZ = ZoneInfo("Europe/Kyiv")


def _load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
            "C:\\Windows\\Fonts\\arialbd.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
            "C:\\Windows\\Fonts\\arial.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _parse_bounds(iv: str) -> tuple[int, int, str, str] | None:
    m = re.match(r"^(\d{1,2}):(\d{2})\s*[–\-—]\s*(\d{1,2}):(\d{2})", (iv or "").strip())
    if not m:
        return None
    sh, sm, eh, em = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    if end_min == 0 and start_min > 0:
        end_min = 1440
    return start_min, end_min, f"{sh:02d}:{sm:02d}", f"{eh:02d}:{em:02d}"


def _format_interval_label(iv: str) -> str:
    b = _parse_bounds(iv)
    if not b:
        return (iv or "").strip()
    return f"з {b[2]} по {b[3]}"


def _calc_total_duration_text(intervals: list[str]) -> str:
    total_mins = 0
    for iv in intervals or []:
        b = _parse_bounds(iv)
        if b and b[1] > b[0]:
            total_mins += b[1] - b[0]
    if total_mins <= 0:
        return "0 год"
    h, m = divmod(total_mins, 60)
    if h > 0 and m > 0:
        return f"{h} год {m} хв"
    if h > 0:
        return f"{h} год"
    return f"{m} хв"


def _draw_rounded_box(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int, int, int],
    radius: int,
    fill: tuple[int, int, int],
    outline: tuple[int, int, int] | None = None,
    width: int = 1,
) -> None:
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)


def _draw_day_section(
    draw: ImageDraw.ImageDraw,
    *,
    width: int,
    pad_x: int,
    top_y: int,
    group: str,
    date_str: str,
    intervals: list[str],
    updated_at: str,
    is_tomorrow: bool,
    show_header: bool,
    fonts: dict[str, ImageFont.ImageFont],
    palette: dict[str, tuple[int, int, int]],
) -> int:
    clean_intervals = [x.strip() for x in (intervals or []) if _format_interval_label(x)]
    row_h = 58
    row_gap = 12
    items_count = max(1, len(clean_intervals))
    intervals_box_h = items_count * row_h + (items_count - 1) * row_gap + 28

    section_h = (
        (46 if show_header else 0)
        + 52
        + 12
        + 32
        + 22
        + 68
        + intervals_box_h
        + 22
        + 54
        + 24
    )

    y = top_y
    if show_header:
        draw.text((pad_x, y), "ГРАФІК ПОГОДИННИХ ВІДКЛЮЧЕНЬ", font=fonts["title"], fill=palette["title"])
        y += 46

    date_label = date_str or "—"
    date_bbox = draw.textbbox((0, 0), date_label, font=fonts["date"])
    date_w = (date_bbox[2] - date_bbox[0]) + 32
    pill_h = 46
    _draw_rounded_box(draw, (pad_x, y, pad_x + date_w, y + pill_h), radius=12, fill=palette["date_pill_bg"])
    draw.text(
        (pad_x + 16, y + (pill_h - (date_bbox[3] - date_bbox[1])) // 2 - 1),
        date_label,
        font=fonts["date"],
        fill=(255, 255, 255),
    )

    if is_tomorrow:
        badge_txt = "НА ЗАВТРА"
        b_bbox = draw.textbbox((0, 0), badge_txt, font=fonts["badge"])
        b_w = (b_bbox[2] - b_bbox[0]) + 26
        b_x = pad_x + date_w + 14
        _draw_rounded_box(draw, (b_x, y + 4, b_x + b_w, y + pill_h - 4), radius=10, fill=palette["tomorrow_pill_bg"])
        draw.text(
            (b_x + 13, y + (pill_h - (b_bbox[3] - b_bbox[1])) // 2 - 1),
            badge_txt,
            font=fonts["badge"],
            fill=(255, 255, 255),
        )

    y += pill_h + 12

    upd_clean = (updated_at or "").strip()
    meta_text = f"Інформація станом на {upd_clean}" if upd_clean else "Інформація за актуальним графіком"
    draw.text((pad_x, y), meta_text, font=fonts["meta"], fill=palette["muted"])
    y += 32

    card_top = y
    card_bottom = top_y + section_h - 14
    _draw_rounded_box(
        draw,
        (pad_x, card_top, width - pad_x, card_bottom),
        radius=18,
        fill=palette["card_bg"],
        outline=palette["border"],
        width=2,
    )

    inner_x = pad_x + 24
    inner_right = width - pad_x - 24
    cy = card_top + 22

    group_title = f"Група {group}"
    draw.text((inner_x, cy), group_title, font=fonts["group"], fill=palette["title"])
    g_bbox = draw.textbbox((inner_x, cy), group_title, font=fonts["group"])
    draw.text(
        (g_bbox[2] + 16, cy + 16),
        "Погодинні інтервали відключень",
        font=fonts["group_sub"],
        fill=palette["muted"],
    )
    cy += 68

    if clean_intervals:
        for iv in clean_intervals:
            label = _format_interval_label(iv)
            _draw_rounded_box(
                draw,
                (inner_x, cy, inner_right, cy + row_h),
                radius=12,
                fill=palette["row_bg"],
                outline=palette["row_border"],
                width=1,
            )
            dot_r = 7
            dot_cx = inner_x + 22
            dot_cy = cy + row_h // 2
            draw.ellipse((dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r), fill=palette["accent_dot"])

            t_bbox = draw.textbbox((0, 0), label, font=fonts["iv"])
            t_y = cy + (row_h - (t_bbox[3] - t_bbox[1])) // 2 - 1
            draw.text((inner_x + 42, t_y), label, font=fonts["iv"], fill=palette["title"])
            cy += row_h + row_gap
    else:
        _draw_rounded_box(
            draw,
            (inner_x, cy, inner_right, cy + row_h + 10),
            radius=12,
            fill=(240, 253, 244),
            outline=(187, 247, 208),
            width=1,
        )
        draw.text(
            (inner_x + 20, cy + 18),
            "Відключень не заплановано",
            font=fonts["empty"],
            fill=(22, 101, 52),
        )
        cy += row_h + 24

    total_dur = _calc_total_duration_text(clean_intervals)
    total_line = f"Загальна тривалість відключень: {total_dur}"
    _draw_rounded_box(
        draw,
        (inner_x, cy, inner_right, cy + 54),
        radius=12,
        fill=palette["total_bg"],
        outline=palette["total_border"],
        width=1,
    )
    tot_bbox = draw.textbbox((0, 0), total_line, font=fonts["total"])
    tot_y = cy + (54 - (tot_bbox[3] - tot_bbox[1])) // 2 - 1
    draw.text((inner_x + 18, tot_y), total_line, font=fonts["total"], fill=palette["total_text"])

    return top_y + section_h


def _build_fonts_and_palette():
    fonts = {
        "title": _load_font(28, bold=True),
        "date": _load_font(24, bold=True),
        "badge": _load_font(18, bold=True),
        "meta": _load_font(19, bold=False),
        "group": _load_font(44, bold=True),
        "group_sub": _load_font(20, bold=False),
        "iv": _load_font(26, bold=True),
        "empty": _load_font(23, bold=False),
        "total": _load_font(23, bold=True),
    }
    palette = {
        "bg": (244, 246, 250),
        "card_bg": (255, 255, 255),
        "border": (214, 221, 232),
        "title": (24, 34, 54),
        "muted": (95, 108, 132),
        "date_pill_bg": (30, 64, 175),
        "tomorrow_pill_bg": (180, 83, 9),
        "row_bg": (248, 250, 252),
        "row_border": (226, 232, 240),
        "accent_dot": (220, 38, 38),
        "total_bg": (239, 246, 255),
        "total_border": (191, 219, 254),
        "total_text": (30, 58, 138),
    }
    return fonts, palette


def render_simple_group_card(
    group: str,
    date_str: str,
    intervals: list[str],
    updated_at: str = "",
    is_tomorrow: bool | None = None,
) -> bytes:
    """
    Малює спрощену картку для однієї черги та однієї дати.
    """
    clean_intervals = [x.strip() for x in (intervals or []) if _format_interval_label(x)]

    if is_tomorrow is None:
        try:
            d_obj = datetime.strptime(date_str, "%d.%m.%Y").date()
            tmr_obj = datetime.now(KYIV_TZ).date() + timedelta(days=1)
            is_tomorrow = d_obj == tmr_obj
        except Exception:
            is_tomorrow = False

    width = 860
    pad_x = 36
    pad_y = 32
    row_h = 58
    row_gap = 12
    items_count = max(1, len(clean_intervals))
    intervals_box_h = items_count * row_h + (items_count - 1) * row_gap + 28

    total_h = (
        pad_y
        + 44
        + 18
        + 52
        + 12
        + 28
        + 22
        + 76
        + 14
        + intervals_box_h
        + 22
        + 62
        + pad_y
    )

    fonts, palette = _build_fonts_and_palette()
    img = Image.new("RGB", (width, total_h), palette["bg"])
    draw = ImageDraw.Draw(img)

    _draw_day_section(
        draw,
        width=width,
        pad_x=pad_x,
        top_y=pad_y,
        group=group,
        date_str=date_str,
        intervals=intervals,
        updated_at=updated_at,
        is_tomorrow=is_tomorrow,
        show_header=True,
        fonts=fonts,
        palette=palette,
    )

    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_combined_group_card(
    group: str,
    days_entries: list[dict],
) -> bytes:
    """
    Малює один файл-картку з одним або двома днями (наприклад, сьогодні і завтра).
    days_entries: список словників виду:
      {"date_str": ..., "intervals": [...], "updated_at": ..., "is_tomorrow": bool}
    """
    entries = [e for e in (days_entries or []) if isinstance(e, dict) and e.get("date_str")]
    if not entries:
        return render_simple_group_card(group=group, date_str="—", intervals=[], updated_at="", is_tomorrow=False)

    width = 860
    pad_x = 36
    pad_y = 32
    fonts, palette = _build_fonts_and_palette()

    est_h = pad_y + 20
    for idx, entry in enumerate(entries):
        ivs = [x.strip() for x in (entry.get("intervals") or []) if _format_interval_label(x)]
        cnt = max(1, len(ivs))
        iv_h = cnt * 58 + (cnt - 1) * 12 + 28
        est_h += (46 if idx == 0 else 0) + 52 + 12 + 32 + 22 + 68 + iv_h + 22 + 54 + 24

    img = Image.new("RGB", (width, est_h), palette["bg"])
    draw = ImageDraw.Draw(img)

    cur_y = pad_y
    for idx, entry in enumerate(entries):
        cur_y = _draw_day_section(
            draw,
            width=width,
            pad_x=pad_x,
            top_y=cur_y,
            group=group,
            date_str=entry.get("date_str", "—"),
            intervals=entry.get("intervals") or [],
            updated_at=entry.get("updated_at", ""),
            is_tomorrow=bool(entry.get("is_tomorrow", False)),
            show_header=(idx == 0),
            fonts=fonts,
            palette=palette,
        )

    cropped = img.crop((0, 0, width, min(est_h, cur_y + pad_y - 10)))
    out = io.BytesIO()
    cropped.save(out, format="PNG", optimize=True)
    return out.getvalue()
