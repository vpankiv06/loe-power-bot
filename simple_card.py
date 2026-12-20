import io
import math
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw, ImageFilter, ImageFont

KYIV_TZ = ZoneInfo("Europe/Kyiv")

ALL_GROUPS_ORDER = [
    "1.1", "1.2", "2.1", "2.2", "3.1", "3.2",
    "4.1", "4.2", "5.1", "5.2", "6.1", "6.2",
]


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
        return ""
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
    g_draw.ellipse((-30, -35, int(gw * 0.65), int(gh * 0.45)), fill=(34, 72, 138, 95))
    g_draw.ellipse((int(gw * 0.45), int(gh * 0.08), gw + 40, int(gh * 0.62)), fill=(24, 54, 108, 75))
    g_draw.ellipse((30, int(gh * 0.55), gw - 30, gh + 30), fill=(22, 46, 86, 85))
    glow_small = glow_small.filter(ImageFilter.GaussianBlur(radius=18))
    glow = glow_small.resize((width, height), Image.Resampling.BICUBIC)
    base = Image.alpha_composite(base, glow)

    deco = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    d_draw = ImageDraw.Draw(deco)

    snowflakes = [
        (66, 68, 22, (110, 156, 214, 110), 2),
        (width // 2, 30, 15, (124, 174, 232, 95), 2),
        (width - 68, 84, 26, (110, 156, 214, 115), 2),
        (56, 220, 28, (96, 140, 198, 95), 2),
        (width - 56, 340, 20, (110, 156, 214, 95), 2),
        (62, height - 230, 22, (110, 156, 214, 95), 2),
        (width - 64, height - 210, 24, (110, 156, 214, 100), 2),
    ]
    for sx, sy, sr, scol, sw in snowflakes:
        if 0 < sy < height - 40:
            _draw_detailed_snowflake(d_draw, sx, sy, sr, scol, width=sw)

    hill_top = height - 74
    d_draw.ellipse((-120, hill_top - 24, width // 2 + 160, height + 140), fill=(17, 29, 50, 225))
    d_draw.ellipse((width // 2 - 140, hill_top - 10, width + 140, height + 150), fill=(21, 35, 59, 230))
    d_draw.line((-20, hill_top + 12, width + 20, hill_top + 12), fill=(120, 165, 220, 60), width=2)

    tree_xs = [54, 108, int(width * 0.43), width - 112, width - 56]
    tree_specs = [
        (76, 52, (24, 40, 66, 240)),
        (96, 64, (29, 48, 77, 248)),
        (54, 38, (22, 37, 60, 225)),
        (92, 62, (29, 48, 77, 248)),
        (72, 48, (24, 40, 66, 240)),
    ]
    for tx, (th, tw, tcol) in zip(tree_xs, tree_specs):
        _draw_pine_tree(d_draw, tx, height - 12, th, tw, tcol)

    return Image.alpha_composite(base, deco)


def _build_fonts_and_palette():
    fonts = {
        "title": _load_font(28, bold=True),
        "date": _load_font(21, bold=True),
        "badge": _load_font(15, bold=True),
        "meta": _load_font(19, bold=False),
        "meta_pill": _load_font(18, bold=True),
        "group": _load_font(34, bold=True),
        "grid_group": _load_font(22, bold=True),
        "grid_iv": _load_font(17, bold=True),
        "iv": _load_font(24, bold=True),
        "iv_dur": _load_font(18, bold=True),
        "empty": _load_font(20, bold=True),
        "total_lbl": _load_font(20, bold=False),
        "total_val": _load_font(24, bold=True),
    }
    palette = {
        "bg": (10, 16, 28, 255),
        "header_bg": (19, 31, 53, 238),
        "card_bg": (18, 28, 48, 236),
        "border": (82, 118, 174, 210),
        "divider": (62, 92, 138, 165),
        "title": (244, 247, 252, 255),
        "text": (232, 239, 250, 255),
        "muted": (166, 184, 212, 255),
        "group_bg": (32, 62, 114, 242),
        "group_border": (106, 168, 255, 240),
        "group_text": (248, 250, 252, 255),
        "accent_bg": (30, 66, 142, 242),
        "accent_border": (92, 160, 255, 235),
        "accent_text": (170, 214, 255, 255),
        "tomorrow_bg": (84, 46, 14, 242),
        "tomorrow_border": (236, 136, 22, 242),
        "tomorrow_text": (255, 202, 136, 255),
        "row_bg": (26, 40, 66, 235),
        "row_border": (78, 114, 168, 205),
        "past_bg": (20, 30, 48, 200),
        "past_border": (56, 80, 118, 155),
        "past_text": (132, 150, 178, 255),
        "active_bg": (108, 28, 40, 245),
        "active_border": (248, 86, 110, 250),
        "pill_bg": (36, 56, 90, 240),
        "row_dot": (124, 190, 255, 255),
        "changed_bg": (84, 46, 14, 242),
        "changed_border": (236, 136, 22, 242),
        "changed_text": (255, 202, 136, 255),
        "ok_bg": (20, 58, 45, 240),
        "ok_border": (46, 172, 108, 235),
        "ok_text": (106, 238, 156, 255),
        "total_bg": (26, 44, 76, 240),
        "total_border": (92, 156, 248, 225),
    }
    return fonts, palette


def _draw_title_box(
    draw: ImageDraw.ImageDraw,
    *,
    width: int,
    pad_x: int,
    top_y: int,
    title_txt: str,
    left_meta: str | None = None,
    right_meta: str | None = None,
    fonts: dict[str, ImageFont.ImageFont],
    palette: dict[str, tuple[int, int, int, int]],
) -> int:
    box_h = 70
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

    left_pill_right = pad_x + 22
    if left_meta:
        lw, lh = _text_size(draw, left_meta, fonts["meta_pill"])
        lp_w = lw + 26
        lp_h = 42
        lp_x1 = pad_x + 22
        lp_y1 = top_y + (box_h - lp_h) // 2
        _draw_rounded_box(
            draw,
            (lp_x1, lp_y1, lp_x1 + lp_w, lp_y1 + lp_h),
            radius=11,
            fill=palette["pill_bg"],
            outline=palette["border"],
            width=1,
        )
        draw.text(
            (lp_x1 + 13, lp_y1 + (lp_h - lh) // 2 - 1),
            left_meta,
            font=fonts["meta_pill"],
            fill=palette["text"],
        )
        left_pill_right = lp_x1 + lp_w + 16

    right_pill_left = width - pad_x - 22
    if right_meta:
        mw, mh = _text_size(draw, right_meta, fonts["date"])
        pill_w = mw + 28
        pill_h = 42
        px1 = width - pad_x - 22 - pill_w
        py1 = top_y + (box_h - pill_h) // 2
        _draw_rounded_box(
            draw,
            (px1, py1, px1 + pill_w, py1 + pill_h),
            radius=11,
            fill=palette["accent_bg"],
            outline=palette["accent_border"],
            width=1,
        )
        draw.text((px1 + 14, py1 + (pill_h - mh) // 2 - 1), right_meta, font=fonts["date"], fill=palette["title"])
        right_pill_left = px1 - 16

    total_title_w = tw + snow_gap + snow_r * 2
    if left_meta or right_meta:
        avail_w = max(120, right_pill_left - left_pill_right)
        start_x = left_pill_right + max(0, (avail_w - total_title_w) // 2)
    else:
        start_x = pad_x + max(20, ((width - pad_x * 2) - total_title_w) // 2)

    draw.text((start_x, text_y), title_txt, font=fonts["title"], fill=palette["title"])
    _draw_detailed_snowflake(
        draw,
        start_x + tw + snow_gap + snow_r,
        top_y + box_h / 2.0,
        snow_r,
        (145, 222, 255, 250),
        width=2,
    )

    return box_bottom + 24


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
    total_val = _calc_total_duration_text(clean_intervals)
    show_total = bool(clean_intervals and total_val)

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
    total_box_h = 56 if show_total else 0
    total_gap = 16 if show_total else 0
    card_h = card_pad_y + header_block_h + 16 + intervals_h + total_gap + total_box_h + card_pad_y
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
            draw.ellipse(
                (inner_x + 13, iy + row_h // 2 - 5, inner_x + 23, iy + row_h // 2 + 5),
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
        empty_txt = "✓  Електроенергія є"
        _, eh = _text_size(draw, empty_txt, fonts["empty"])
        draw.text((inner_x + 18, iy + (row_h - eh) // 2 - 1), empty_txt, font=fonts["empty"], fill=palette["ok_text"])

    if show_total:
        ty = card_bottom - card_pad_y - total_box_h
        _draw_rounded_box(
            draw,
            (inner_x, ty, inner_right, ty + total_box_h),
            radius=13,
            fill=palette["total_bg"],
            outline=palette["total_border"],
            width=1,
        )

        total_lbl = "Всього без світла"
        _, tlh = _text_size(draw, total_lbl, fonts["total_lbl"])
        draw.text((inner_x + 16, ty + (total_box_h - tlh) // 2 - 1), total_lbl, font=fonts["total_lbl"], fill=palette["text"])

        tvw, tvh = _text_size(draw, total_val, fonts["total_val"])
        badge_w = tvw + 24
        badge_h = 38
        bx1 = inner_right - 12 - badge_w
        by1 = ty + (total_box_h - badge_h) // 2
        _draw_rounded_box(
            draw,
            (bx1, by1, bx1 + badge_w, by1 + badge_h),
            radius=11,
            fill=palette["group_bg"],
            outline=palette["group_border"],
            width=1,
        )
        draw.text((bx1 + 12, by1 + (badge_h - tvh) // 2 - 1), total_val, font=fonts["total_val"], fill=palette["accent_text"])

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
    show_total = bool(clean_intervals and _calc_total_duration_text(clean_intervals))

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
    total_part = (16 + 56) if show_total else 0
    card_h = 20 + 64 + 16 + intervals_h + total_part + 20
    total_h = pad_y + 88 + card_h + 28 + pad_y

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

    est_h = pad_y + 104
    for entry in entries:
        ivs = [x.strip() for x in (entry.get("intervals") or []) if _format_interval_label(x)]
        show_total = bool(ivs and _calc_total_duration_text(ivs))
        cnt = max(1, len(ivs))
        iv_h = cnt * 56 + (cnt - 1) * 10
        total_part = (16 + 56) if show_total else 0
        est_h += (20 + 64 + 16 + iv_h + total_part + 20) + 24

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


def _extract_hhmm(updated_at: str, now_kyiv: datetime) -> str:
    s = (updated_at or "").strip()
    m = re.search(r"(\d{1,2}:\d{2})", s)
    if m:
        parts = m.group(1).split(":")
        return f"{int(parts[0]):02d}:{parts[1]}"
    return now_kyiv.strftime("%H:%M")


def render_all_groups_card(
    groups_data: list[dict],
    date_str: str,
    updated_at: str = "",
    now_kyiv: datetime | None = None,
    cols: int = 6,
) -> bytes:
    items = [g for g in (groups_data or []) if isinstance(g, dict) and g.get("group")]
    if not items:
        raise ValueError("groups_data is empty")

    order_map = {g: i for i, g in enumerate(ALL_GROUPS_ORDER)}
    items.sort(
        key=lambda g: (
            order_map.get(str(g["group"]).strip(), 999),
            tuple(int(p) for p in str(g["group"]).split(".") if p.isdigit()),
        )
    )

    now_dt = now_kyiv or datetime.now(KYIV_TZ)
    now_mins = now_dt.hour * 60 + now_dt.minute
    today_str = now_dt.strftime("%d.%m.%Y")
    is_today = (date_str or "").strip() == today_str
    is_past_day = False
    try:
        d_obj = datetime.strptime(date_str, "%d.%m.%Y").date()
        is_past_day = d_obj < now_dt.date()
    except Exception:
        pass

    cols = max(1, min(6, cols))
    rows_count = max(1, math.ceil(len(items) / cols))

    width = 1600
    pad_x = 34
    pad_y = 30
    gap_x = 18
    gap_y = 20
    col_w = (width - pad_x * 2 - gap_x * (cols - 1)) // cols

    fonts, palette = _build_fonts_and_palette()

    row_heights = []
    for r in range(rows_count):
        max_h = 136
        for c in range(cols):
            idx = c * rows_count + r
            if idx >= len(items):
                continue
            ivs = [x.strip() for x in (items[idx].get("intervals") or []) if _format_interval_label(x)]
            cnt = max(1, len(ivs))
            cell_h = 72 + cnt * 44 + max(0, cnt - 1) * 8 + 20
            max_h = max(max_h, cell_h)
        row_heights.append(max_h)

    hhmm = _extract_hhmm(updated_at, now_dt)
    total_h = pad_y + 94 + sum(row_heights) + gap_y * max(0, rows_count - 1) + pad_y
    canvas = _build_winter_canvas(width, total_h)
    overlay = Image.new("RGBA", (width, total_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    cur_y = _draw_title_box(
        draw,
        width=width,
        pad_x=pad_x,
        top_y=pad_y,
        title_txt="Графік погодинних відключень · Усі групи",
        left_meta=f"Дані станом на: {hhmm}",
        right_meta=(date_str or "").strip() or "—",
        fonts=fonts,
        palette=palette,
    )

    for r, rh in enumerate(row_heights):
        for c in range(cols):
            idx = c * rows_count + r
            if idx >= len(items):
                continue
            entry = items[idx]
            x0 = pad_x + c * (col_w + gap_x)
            x1 = x0 + col_w
            y0 = cur_y
            y1 = y0 + rh

            clean_ivs = [x.strip() for x in (entry.get("intervals") or []) if _format_interval_label(x)]
            changed_set = {_format_interval_label(x) for x in (entry.get("changed_intervals") or [])}
            has_changed_tile = any(_format_interval_label(iv) in changed_set for iv in clean_ivs)

            _draw_rounded_box(
                draw,
                (x0, y0, x1, y1),
                radius=18,
                fill=palette["card_bg"],
                outline=palette["changed_border"] if has_changed_tile else palette["border"],
                width=2 if has_changed_tile else 1,
            )

            grp_lbl = f"Група {entry['group']}"
            gw, gh = _text_size(draw, grp_lbl, fonts["grid_group"])
            grp_w = min(col_w - 28, gw + 24)
            _draw_rounded_box(
                draw,
                (x0 + 14, y0 + 16, x0 + 14 + grp_w, y0 + 16 + gh + 10),
                radius=10,
                fill=palette["group_bg"],
                outline=palette["group_border"],
                width=1,
            )
            draw.text((x0 + 26, y0 + 20), grp_lbl, font=fonts["grid_group"], fill=palette["group_text"])

            iy = y0 + 72
            if clean_ivs:
                for iv in clean_ivs:
                    lbl = _format_interval_label(iv)
                    b = _parse_bounds(iv)
                    is_chg = lbl in changed_set
                    is_active = bool(is_today and b and b[0] <= now_mins < b[1])
                    is_past = bool(is_past_day or (is_today and b and b[1] <= now_mins))

                    if is_active:
                        r_fill, r_border, dot_col, txt_col = (
                            palette["active_bg"],
                            palette["active_border"],
                            (255, 130, 148, 255),
                            (255, 240, 243, 255),
                        )
                    elif is_chg:
                        r_fill, r_border, dot_col, txt_col = (
                            palette["changed_bg"],
                            palette["changed_border"],
                            palette["changed_border"],
                            palette["changed_text"],
                        )
                    elif is_past:
                        r_fill, r_border, dot_col, txt_col = (
                            palette["past_bg"],
                            palette["past_border"],
                            (104, 128, 164, 210),
                            palette["past_text"],
                        )
                    else:
                        r_fill, r_border, dot_col, txt_col = (
                            palette["row_bg"],
                            palette["row_border"],
                            palette["row_dot"],
                            palette["text"],
                        )

                    _draw_rounded_box(
                        draw,
                        (x0 + 14, iy, x1 - 14, iy + 44),
                        radius=10,
                        fill=r_fill,
                        outline=r_border,
                        width=1,
                    )
                    draw.ellipse((x0 + 24, iy + 17, x0 + 32, iy + 25), fill=dot_col)
                    _, ih = _text_size(draw, lbl, fonts["grid_iv"])
                    draw.text((x0 + 40, iy + (44 - ih) // 2 - 1), lbl, font=fonts["grid_iv"], fill=txt_col)

                    iy += 52
            else:
                _draw_rounded_box(
                    draw,
                    (x0 + 14, iy, x1 - 14, iy + 44),
                    radius=10,
                    fill=palette["ok_bg"],
                    outline=palette["ok_border"],
                    width=1,
                )
                e_txt = "✓ Електроенергія є"
                ew, eh = _text_size(draw, e_txt, fonts["grid_iv"])
                ex = x0 + 14 + max(10, ((col_w - 28) - ew) // 2)
                draw.text((ex, iy + (44 - eh) // 2 - 1), e_txt, font=fonts["grid_iv"], fill=palette["ok_text"])

        cur_y += rh + gap_y

    final_img = Image.alpha_composite(canvas, overlay).convert("RGB")
    out = io.BytesIO()
    final_img.save(out, format="PNG", optimize=True)
    return out.getvalue()
