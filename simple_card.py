import io
import math
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw, ImageFilter, ImageFont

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
    return f"{b[2]} – {b[3]}"


def _format_minutes_text(total_mins: int) -> str:
    if total_mins <= 0:
        return "0 год"
    h, m = divmod(total_mins, 60)
    if h > 0 and m > 0:
        return f"{h} год {m} хв"
    if h > 0:
        return f"{h} год"
    return f"{m} хв"


def _format_interval_duration(iv: str) -> str:
    b = _parse_bounds(iv)
    if not b or b[1] <= b[0]:
        return ""
    return _format_minutes_text(b[1] - b[0])


def _calc_total_duration_text(intervals: list[str]) -> str:
    total_mins = 0
    for iv in intervals or []:
        b = _parse_bounds(iv)
        if b and b[1] > b[0]:
            total_mins += b[1] - b[0]
    return _format_minutes_text(total_mins)


def _text_size(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]


def _draw_rounded_box(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int, int, int],
    radius: int,
    fill: tuple[int, int, int, int],
    outline: tuple[int, int, int, int] | None = None,
    width: int = 1,
) -> None:
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)


def _draw_detailed_snowflake(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    radius: float,
    color: tuple[int, int, int, int],
    width: int = 2,
) -> None:
    for deg in range(0, 360, 60):
        rad = math.radians(deg)
        x2 = cx + math.cos(rad) * radius
        y2 = cy + math.sin(rad) * radius
        draw.line((cx, cy, x2, y2), fill=color, width=width)

        for frac, branch_len in ((0.45, radius * 0.34), (0.72, radius * 0.24)):
            bx = cx + math.cos(rad) * (radius * frac)
            by = cy + math.sin(rad) * (radius * frac)
            for b_deg in (deg - 42, deg + 42):
                b_rad = math.radians(b_deg)
                draw.line(
                    (
                        bx,
                        by,
                        bx + math.cos(b_rad) * branch_len,
                        by + math.sin(b_rad) * branch_len,
                    ),
                    fill=color,
                    width=max(1, width - 1),
                )

    r_dot = max(2, int(radius * 0.12))
    draw.ellipse((cx - r_dot, cy - r_dot, cx + r_dot, cy + r_dot), fill=color)


def _draw_pine_tree(
    draw: ImageDraw.ImageDraw,
    cx: float,
    base_y: float,
    height: float,
    width_base: float,
    fill: tuple[int, int, int, int],
) -> None:
    trunk_w = max(4, width_base * 0.14)
    trunk_h = height * 0.14
    draw.rectangle(
        (cx - trunk_w / 2, base_y - trunk_h, cx + trunk_w / 2, base_y),
        fill=fill,
    )
    tiers = 4
    crown_h = height - trunk_h
    for i in range(tiers):
        t0 = i / tiers
        t1 = (i + 1.35) / tiers
        y_top = base_y - trunk_h - crown_h * min(1.0, t1)
        y_bot = base_y - trunk_h - crown_h * (t0 * 0.78)
        half_w = (width_base * 0.5) * (1.0 - i * 0.18)
        draw.polygon(
            [(cx, y_top), (cx - half_w, y_bot), (cx + half_w, y_bot)],
            fill=fill,
        )


def _build_winter_canvas(width: int, height: int) -> Image.Image:
    base = Image.new("RGBA", (width, height), (9, 15, 28, 255))

    gw = max(64, width // 4)
    gh = max(64, height // 4)
    glow_small = Image.new("RGBA", (gw, gh), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(glow_small)
    g_draw.ellipse((-30, -35, int(gw * 0.65), int(gh * 0.45)), fill=(26, 56, 112, 85))
    g_draw.ellipse((int(gw * 0.45), int(gh * 0.08), gw + 40, int(gh * 0.62)), fill=(20, 44, 88, 65))
    g_draw.ellipse((30, int(gh * 0.55), gw - 30, gh + 30), fill=(18, 36, 68, 75))
    glow_small = glow_small.filter(ImageFilter.GaussianBlur(radius=18))
    glow = glow_small.resize((width, height), Image.Resampling.BICUBIC)
    base = Image.alpha_composite(base, glow)

    deco = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    d_draw = ImageDraw.Draw(deco)

    snowflakes = [
        (66, 68, 22, (74, 108, 156, 95), 2),
        (width // 2, 32, 16, (88, 130, 184, 80), 2),
        (width - 68, 84, 26, (74, 108, 156, 100), 2),
        (56, 220, 28, (64, 96, 140, 85), 2),
        (width - 56, 340, 20, (74, 108, 156, 80), 2),
        (62, height - 230, 22, (74, 108, 156, 85), 2),
        (width - 64, height - 210, 24, (74, 108, 156, 90), 2),
    ]
    for sx, sy, sr, scol, sw in snowflakes:
        if 0 < sy < height - 40:
            _draw_detailed_snowflake(d_draw, sx, sy, sr, scol, width=sw)

    hill_top = height - 78
    d_draw.ellipse((-120, hill_top - 24, width // 2 + 160, height + 140), fill=(15, 25, 43, 220))
    d_draw.ellipse((width // 2 - 140, hill_top - 10, width + 140, height + 150), fill=(18, 29, 49, 225))
    d_draw.line((-20, hill_top + 12, width + 20, hill_top + 12), fill=(95, 130, 175, 45), width=2)

    tree_xs = [54, 108, int(width * 0.43), width - 112, width - 56]
    tree_specs = [
        (76, 52, (20, 33, 54, 235)),
        (96, 64, (24, 39, 63, 245)),
        (54, 38, (18, 30, 49, 215)),
        (92, 62, (24, 39, 63, 245)),
        (72, 48, (20, 33, 54, 235)),
    ]
    for tx, (th, tw, tcol) in zip(tree_xs, tree_specs):
        _draw_pine_tree(d_draw, tx, height - 12, th, tw, tcol)

    return Image.alpha_composite(base, deco)


def _build_fonts_and_palette():
    fonts = {
        "title": _load_font(26, bold=True),
        "date": _load_font(21, bold=True),
        "badge": _load_font(16, bold=True),
        "meta": _load_font(18, bold=False),
        "group": _load_font(34, bold=True),
        "grid_group": _load_font(24, bold=True),
        "grid_total": _load_font(20, bold=True),
        "grid_iv": _load_font(19, bold=True),
        "iv": _load_font(24, bold=True),
        "iv_dur": _load_font(18, bold=True),
        "empty": _load_font(21, bold=True),
        "total_lbl": _load_font(20, bold=False),
        "total_val": _load_font(24, bold=True),
    }
    palette = {
        "bg": (10, 16, 28, 255),
        "header_bg": (17, 26, 44, 228),
        "card_bg": (16, 24, 41, 222),
        "border": (56, 82, 126, 175),
        "divider": (45, 66, 102, 140),
        "title": (244, 247, 252, 255),
        "text": (228, 235, 246, 255),
        "muted": (154, 171, 198, 255),
        "group_bg": (28, 52, 96, 235),
        "group_border": (88, 152, 245, 230),
        "group_text": (248, 250, 252, 255),
        "accent_bg": (26, 56, 124, 235),
        "accent_border": (74, 144, 248, 220),
        "accent_text": (156, 204, 255, 255),
        "tomorrow_bg": (74, 41, 12, 235),
        "tomorrow_border": (224, 124, 14, 235),
        "tomorrow_text": (254, 194, 124, 255),
        "row_bg": (23, 34, 56, 220),
        "row_border": (58, 84, 128, 165),
        "pill_bg": (32, 48, 76, 230),
        "row_dot": (110, 178, 255, 255),
        "changed_bg": (74, 41, 12, 235),
        "changed_border": (224, 124, 14, 235),
        "changed_text": (254, 194, 124, 255),
        "ok_bg": (16, 46, 36, 230),
        "ok_border": (34, 139, 86, 220),
        "ok_text": (88, 228, 142, 255),
        "total_bg": (22, 36, 62, 230),
        "total_border": (76, 142, 240, 210),
    }
    return fonts, palette


def _draw_title_box(
    draw: ImageDraw.ImageDraw,
    *,
    width: int,
    pad_x: int,
    top_y: int,
    title_txt: str,
    right_meta: str | None,
    fonts: dict[str, ImageFont.ImageFont],
    palette: dict[str, tuple[int, int, int, int]],
) -> int:
    box_h = 64
    box_bottom = top_y + box_h
    _draw_rounded_box(
        draw,
        (pad_x, top_y, width - pad_x, box_bottom),
        radius=18,
        fill=palette["header_bg"],
        outline=palette["border"],
        width=1,
    )

    tw, th = _text_size(draw, title_txt, fonts["title"])
    snow_r = 11.0
    snow_gap = 14.0
    text_y = top_y + (box_h - th) // 2 - 1

    if right_meta:
        start_x = pad_x + 24
        draw.text((start_x, text_y), title_txt, font=fonts["title"], fill=palette["title"])
        _draw_detailed_snowflake(
            draw,
            start_x + tw + snow_gap + snow_r,
            top_y + box_h / 2.0,
            snow_r,
            (135, 216, 255, 245),
            width=2,
        )
        mw, mh = _text_size(draw, right_meta, fonts["meta"])
        pill_w = mw + 24
        pill_h = 38
        px1 = width - pad_x - 20 - pill_w
        py1 = top_y + (box_h - pill_h) // 2
        _draw_rounded_box(
            draw,
            (px1, py1, px1 + pill_w, py1 + pill_h),
            radius=10,
            fill=palette["accent_bg"],
            outline=palette["accent_border"],
            width=1,
        )
        draw.text((px1 + 12, py1 + (pill_h - mh) // 2 - 1), right_meta, font=fonts["meta"], fill=palette["title"])
    else:
        total_content_w = tw + snow_gap + snow_r * 2
        start_x = pad_x + max(20, ((width - pad_x * 2) - total_content_w) // 2)
        draw.text((start_x, text_y), title_txt, font=fonts["title"], fill=palette["title"])
        _draw_detailed_snowflake(
            draw,
            start_x + tw + snow_gap + snow_r,
            top_y + box_h / 2.0,
            snow_r,
            (135, 216, 255, 245),
            width=2,
        )

    return box_bottom + 18


def _draw_day_section(
    draw: ImageDraw.ImageDraw,
    *,
    width: int,
    pad_x: int,
    top_y: int,
    group: str,
    date_str: str,
    intervals: list[str],
    changed_intervals: set[str] | None,
    updated_at: str,
    is_tomorrow: bool,
    fonts: dict[str, ImageFont.ImageFont],
    palette: dict[str, tuple[int, int, int, int]],
) -> int:
    clean_intervals = [x.strip() for x in (intervals or []) if _format_interval_label(x)]
    changed_set = {_format_interval_label(x) for x in (changed_intervals or set())}
    row_h = 56
    row_gap = 10
    items_count = max(1, len(clean_intervals))
    intervals_h = items_count * row_h + (items_count - 1) * row_gap

    card_top = top_y
    card_pad_x = 22
    card_pad_y = 20
    inner_x = pad_x + card_pad_x
    inner_right = width - pad_x - card_pad_x

    header_block_h = 64
    total_box_h = 56
    card_h = card_pad_y + header_block_h + 16 + intervals_h + 16 + total_box_h + card_pad_y
    card_bottom = card_top + card_h

    _draw_rounded_box(
        draw,
        (pad_x, card_top, width - pad_x, card_bottom),
        radius=20,
        fill=palette["card_bg"],
        outline=palette["tomorrow_border"] if is_tomorrow else palette["border"],
        width=1,
    )

    hy = card_top + card_pad_y

    grp_text = f"Група {group}"
    gw, gh = _text_size(draw, grp_text, fonts["group"])
    grp_box_w = gw + 28
    grp_box_h = gh + 14
    _draw_rounded_box(
        draw,
        (inner_x, hy, inner_x + grp_box_w, hy + grp_box_h),
        radius=13,
        fill=palette["group_bg"],
        outline=palette["group_border"],
        width=2,
    )
    draw.text((inner_x + 14, hy + (grp_box_h - gh) // 2 - 1), grp_text, font=fonts["group"], fill=palette["group_text"])

    date_label = (date_str or "").strip() or "—"
    dw, dh = _text_size(draw, date_label, fonts["date"])
    date_pill_w = dw + 24
    date_pill_h = 38
    date_pill_x = inner_right - date_pill_w
    date_pill_y = hy + (grp_box_h - date_pill_h) // 2

    _draw_rounded_box(
        draw,
        (date_pill_x, date_pill_y, inner_right, date_pill_y + date_pill_h),
        radius=11,
        fill=palette["tomorrow_bg"] if is_tomorrow else palette["accent_bg"],
        outline=palette["tomorrow_border"] if is_tomorrow else palette["accent_border"],
        width=1,
    )
    draw.text(
        (date_pill_x + 12, date_pill_y + (date_pill_h - dh) // 2 - 1),
        date_label,
        font=fonts["date"],
        fill=palette["tomorrow_text"] if is_tomorrow else palette["title"],
    )

    if is_tomorrow:
        badge_txt = "ЗАВТРА"
        bw, bh = _text_size(draw, badge_txt, fonts["badge"])
        badge_w = bw + 18
        badge_h = 28
        bx = date_pill_x - badge_w - 10
        by = date_pill_y + (date_pill_h - badge_h) // 2
        _draw_rounded_box(
            draw,
            (bx, by, bx + badge_w, by + badge_h),
            radius=9,
            fill=palette["tomorrow_bg"],
            outline=palette["tomorrow_border"],
            width=1,
        )
        draw.text((bx + 9, by + (badge_h - bh) // 2 - 1), badge_txt, font=fonts["badge"], fill=palette["tomorrow_text"])

    upd_clean = (updated_at or "").strip()
    meta_txt = f"Інформація станом на: {upd_clean}" if upd_clean else "Інформація станом на"
    draw.text((inner_x, hy + grp_box_h + 6), meta_txt, font=fonts["meta"], fill=palette["muted"])

    line_y = card_top + card_pad_y + header_block_h + 6
    draw.line((inner_x, line_y, inner_right, line_y), fill=palette["divider"], width=1)

    iy = line_y + 10
    if clean_intervals:
        for iv in clean_intervals:
            label = _format_interval_label(iv)
            is_changed = label in changed_set
            dur_txt = _format_interval_duration(iv)

            _draw_rounded_box(
                draw,
                (inner_x, iy, inner_right, iy + row_h),
                radius=13,
                fill=palette["changed_bg"] if is_changed else palette["row_bg"],
                outline=palette["changed_border"] if is_changed else palette["row_border"],
                width=1,
            )

            dot_r = 5
            dot_cx = inner_x + 18
            dot_cy = iy + row_h // 2
            draw.ellipse(
                (dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r),
                fill=palette["changed_border"] if is_changed else palette["row_dot"],
            )

            iw, ih = _text_size(draw, label, fonts["iv"])
            draw.text((inner_x + 36, iy + (row_h - ih) // 2 - 1), label, font=fonts["iv"], fill=palette["text"])

            right_cursor = inner_right - 12
            if dur_txt:
                dur_w, dur_h = _text_size(draw, dur_txt, fonts["iv_dur"])
                pill_w = dur_w + 20
                pill_h = 32
                px1 = right_cursor - pill_w
                py1 = iy + (row_h - pill_h) // 2
                _draw_rounded_box(
                    draw,
                    (px1, py1, px1 + pill_w, py1 + pill_h),
                    radius=9,
                    fill=palette["changed_bg"] if is_changed else palette["pill_bg"],
                    outline=palette["changed_border"] if is_changed else palette["row_border"],
                    width=1,
                )
                draw.text(
                    (px1 + 10, py1 + (pill_h - dur_h) // 2 - 1),
                    dur_txt,
                    font=fonts["iv_dur"],
                    fill=palette["changed_text"] if is_changed else palette["muted"],
                )
                right_cursor = px1 - 10

            if is_changed:
                ch_txt = "Змінено"
                chw, chh = _text_size(draw, ch_txt, fonts["badge"])
                ch_w = chw + 18
                ch_h = 28
                cx1 = right_cursor - ch_w
                cy1 = iy + (row_h - ch_h) // 2
                _draw_rounded_box(draw, (cx1, cy1, cx1 + ch_w, cy1 + ch_h), radius=9, fill=palette["changed_border"])
                draw.text((cx1 + 9, cy1 + (ch_h - chh) // 2 - 1), ch_txt, font=fonts["badge"], fill=(12, 18, 30, 255))

            iy += row_h + row_gap
    else:
        _draw_rounded_box(
            draw,
            (inner_x, iy, inner_right, iy + row_h),
            radius=13,
            fill=palette["ok_bg"],
            outline=palette["ok_border"],
            width=1,
        )
        empty_txt = "✓  Відключень не заплановано"
        ew, eh = _text_size(draw, empty_txt, fonts["empty"])
        draw.text((inner_x + 18, iy + (row_h - eh) // 2 - 1), empty_txt, font=fonts["empty"], fill=palette["ok_text"])
        iy += row_h + row_gap

    ty = card_bottom - card_pad_y - total_box_h
    total_val = _calc_total_duration_text(clean_intervals)
    val_color = palette["accent_text"] if clean_intervals else palette["ok_text"]
    val_fill = (28, 52, 96, 235) if clean_intervals else palette["ok_bg"]
    val_outline = palette["group_border"] if clean_intervals else palette["ok_border"]

    _draw_rounded_box(
        draw,
        (inner_x, ty, inner_right, ty + total_box_h),
        radius=13,
        fill=palette["total_bg"],
        outline=palette["total_border"],
        width=1,
    )

    total_lbl = "Всього без світла"
    tlw, tlh = _text_size(draw, total_lbl, fonts["total_lbl"])
    draw.text((inner_x + 16, ty + (total_box_h - tlh) // 2 - 1), total_lbl, font=fonts["total_lbl"], fill=palette["text"])

    tvw, tvh = _text_size(draw, total_val, fonts["total_val"])
    badge_w = tvw + 24
    badge_h = 38
    bx1 = inner_right - 12 - badge_w
    by1 = ty + (total_box_h - badge_h) // 2
    _draw_rounded_box(draw, (bx1, by1, bx1 + badge_w, by1 + badge_h), radius=11, fill=val_fill, outline=val_outline, width=1)
    draw.text((bx1 + 12, by1 + (badge_h - tvh) // 2 - 1), total_val, font=fonts["total_val"], fill=val_color)

    return card_bottom + 20


def render_simple_group_card(
    group: str,
    date_str: str,
    intervals: list[str],
    updated_at: str = "",
    is_tomorrow: bool | None = None,
    changed_intervals: set[str] | list[str] | None = None,
) -> bytes:
    clean_intervals = [x.strip() for x in (intervals or []) if _format_interval_label(x)]

    if is_tomorrow is None:
        try:
            d_obj = datetime.strptime(date_str, "%d.%m.%Y").date()
            tmr_obj = datetime.now(KYIV_TZ).date() + timedelta(days=1)
            is_tomorrow = d_obj == tmr_obj
        except Exception:
            is_tomorrow = False

    width = 860
    pad_x = 32
    pad_y = 28
    items_count = max(1, len(clean_intervals))
    intervals_h = items_count * 56 + (items_count - 1) * 10
    card_h = 20 + 64 + 16 + intervals_h + 16 + 56 + 20
    total_h = pad_y + 82 + card_h + 28 + pad_y

    fonts, palette = _build_fonts_and_palette()
    canvas = _build_winter_canvas(width, total_h)
    overlay = Image.new("RGBA", (width, total_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    next_y = _draw_title_box(
        draw,
        width=width,
        pad_x=pad_x,
        top_y=pad_y,
        title_txt="Графік погодинних відключень",
        right_meta=None,
        fonts=fonts,
        palette=palette,
    )
    _draw_day_section(
        draw,
        width=width,
        pad_x=pad_x,
        top_y=next_y,
        group=group,
        date_str=date_str,
        intervals=intervals,
        changed_intervals=set(changed_intervals or []),
        updated_at=updated_at,
        is_tomorrow=is_tomorrow,
        fonts=fonts,
        palette=palette,
    )

    final_img = Image.alpha_composite(canvas, overlay).convert("RGB")
    out = io.BytesIO()
    final_img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_combined_group_card(group: str, days_entries: list[dict]) -> bytes:
    entries = [e for e in (days_entries or []) if isinstance(e, dict) and e.get("date_str")]
    if not entries:
        return render_simple_group_card(group=group, date_str="—", intervals=[], updated_at="", is_tomorrow=False)

    width = 860
    pad_x = 32
    pad_y = 28
    fonts, palette = _build_fonts_and_palette()

    est_h = pad_y + 96
    for entry in entries:
        ivs = [x.strip() for x in (entry.get("intervals") or []) if _format_interval_label(x)]
        cnt = max(1, len(ivs))
        iv_h = cnt * 56 + (cnt - 1) * 10
        est_h += (20 + 64 + 16 + iv_h + 16 + 56 + 20) + 24

    overlay = Image.new("RGBA", (width, est_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    cur_y = _draw_title_box(
        draw,
        width=width,
        pad_x=pad_x,
        top_y=pad_y,
        title_txt="Графік погодинних відключень",
        right_meta=None,
        fonts=fonts,
        palette=palette,
    )
    for entry in entries:
        cur_y = _draw_day_section(
            draw,
            width=width,
            pad_x=pad_x,
            top_y=cur_y,
            group=group,
            date_str=entry.get("date_str", "—"),
            intervals=entry.get("intervals") or [],
            changed_intervals=set(entry.get("changed_intervals") or []),
            updated_at=entry.get("updated_at", ""),
            is_tomorrow=bool(entry.get("is_tomorrow", False)),
            fonts=fonts,
            palette=palette,
        )

    final_h = min(est_h, cur_y + 28 + pad_y)
    canvas = _build_winter_canvas(width, final_h)
    final_img = Image.alpha_composite(canvas, overlay.crop((0, 0, width, final_h))).convert("RGB")

    out = io.BytesIO()
    final_img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_all_groups_card(
    groups_data: list[dict],
    date_str: str,
    updated_at: str = "",
    cols: int = 3,
) -> bytes:
    items = [g for g in (groups_data or []) if isinstance(g, dict) and g.get("group")]
    if not items:
        raise ValueError("groups_data is empty")

    items.sort(key=lambda g: tuple(int(p) for p in str(g["group"]).split(".") if p.isdigit()))

    cols = max(1, min(3, cols))
    rows_count = max(1, math.ceil(len(items) / cols))

    width = 1480
    pad_x = 32
    pad_y = 28
    gap = 20
    col_w = (width - pad_x * 2 - gap * (cols - 1)) // cols

    fonts, palette = _build_fonts_and_palette()

    row_heights = []
    for r in range(rows_count):
        max_h = 150
        for c in range(cols):
            idx = r * cols + c
            if idx >= len(items):
                continue
            ivs = [x.strip() for x in (items[idx].get("intervals") or []) if _format_interval_label(x)]
            cnt = max(1, len(ivs))
            cell_h = 20 + 46 + 14 + cnt * 42 + (cnt - 1) * 8 + 36
            max_h = max(max_h, cell_h)
        row_heights.append(max_h)

    upd_clean = (updated_at or "").strip()
    meta_h = 44
    total_h = pad_y + 82 + meta_h + sum(row_heights) + gap * max(0, rows_count - 1) + 46 + pad_y
    canvas = _build_winter_canvas(width, total_h)
    overlay = Image.new("RGBA", (width, total_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    meta_right = (date_str or "").strip() or "—"
    cur_y = _draw_title_box(
        draw,
        width=width,
        pad_x=pad_x,
        top_y=pad_y,
        title_txt="Графік погодинних відключень · Усі групи",
        right_meta=meta_right,
        fonts=fonts,
        palette=palette,
    )

    meta_txt = f"Дані станом на: {upd_clean}" if upd_clean else "Дані станом на"
    mw, mh = _text_size(draw, meta_txt, fonts["meta"])
    draw.text((pad_x + 8, cur_y - 10 + (32 - mh) // 2), meta_txt, font=fonts["meta"], fill=palette["muted"])
    cur_y += meta_h

    for r, rh in enumerate(row_heights):
        for c in range(cols):
            idx = r * cols + c
            if idx >= len(items):
                continue
            entry = items[idx]
            x0 = pad_x + c * (col_w + gap)
            x1 = x0 + col_w
            y0 = cur_y
            y1 = y0 + rh

            _draw_rounded_box(draw, (x0, y0, x1, y1), radius=18, fill=palette["card_bg"], outline=palette["border"], width=1)

            grp_lbl = f"Група {entry['group']}"
            gw, gh = _text_size(draw, grp_lbl, fonts["grid_group"])
            _draw_rounded_box(
                draw,
                (x0 + 18, y0 + 16, x0 + 18 + gw + 22, y0 + 16 + gh + 10),
                radius=10,
                fill=palette["group_bg"],
                outline=palette["group_border"],
                width=1,
            )
            draw.text((x0 + 29, y0 + 20), grp_lbl, font=fonts["grid_group"], fill=palette["group_text"])

            clean_ivs = [x.strip() for x in (entry.get("intervals") or []) if _format_interval_label(x)]
            changed_set = {_format_interval_label(x) for x in (entry.get("changed_intervals") or [])}
            total_txt = _calc_total_duration_text(clean_ivs)
            tw, _ = _text_size(draw, total_txt, fonts["grid_total"])
            draw.text((x1 - 20 - tw, y0 + 23), total_txt, font=fonts["grid_total"], fill=palette["accent_text"])

            iy = y0 + 72
            if clean_ivs:
                for iv in clean_ivs:
                    lbl = _format_interval_label(iv)
                    is_chg = lbl in changed_set
                    _draw_rounded_box(
                        draw,
                        (x0 + 18, iy, x1 - 18, iy + 42),
                        radius=10,
                        fill=palette["changed_bg"] if is_chg else palette["row_bg"],
                        outline=palette["changed_border"] if is_chg else palette["row_border"],
                        width=1,
                    )
                    draw.ellipse((x0 + 30, iy + 16, x0 + 40, iy + 26), fill=palette["changed_border"] if is_chg else palette["row_dot"])
                    iw, ih = _text_size(draw, lbl, fonts["grid_iv"])
                    draw.text((x0 + 50, iy + (42 - ih) // 2 - 1), lbl, font=fonts["grid_iv"], fill=palette["text"])

                    if is_chg:
                        b_txt = "Змінено"
                        bw, _ = _text_size(draw, b_txt, fonts["badge"])
                        bx0 = max(x0 + 50 + iw + 10, x1 - 28 - bw - 14)
                        _draw_rounded_box(draw, (bx0, iy + 8, bx0 + bw + 14, iy + 34), radius=7, fill=palette["changed_border"])
                        draw.text((bx0 + 7, iy + 12), b_txt, font=fonts["badge"], fill=(12, 18, 30, 255))

                    iy += 50
            else:
                _draw_rounded_box(draw, (x0 + 18, iy, x1 - 18, iy + 42), radius=10, fill=palette["ok_bg"], outline=palette["ok_border"], width=1)
                e_txt = "✓  Відключень не заплановано"
                _, eh = _text_size(draw, e_txt, fonts["grid_iv"])
                draw.text((x0 + 30, iy + (42 - eh) // 2 - 1), e_txt, font=fonts["grid_iv"], fill=palette["ok_text"])

        cur_y += rh + gap

    final_img = Image.alpha_composite(canvas, overlay).convert("RGB")
    out = io.BytesIO()
    final_img.save(out, format="PNG", optimize=True)
    return out.getvalue()
