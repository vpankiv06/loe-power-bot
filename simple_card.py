import io
import math
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw, ImageFont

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


def _build_light_canvas(width: int, height: int) -> Image.Image:
    canvas = Image.new("RGBA", (width, height), (246, 247, 249, 255))
    draw = ImageDraw.Draw(canvas)
    # Легкі декоративні лінії по краях без затемнення контенту
    draw.line((0, 0, width, 0), fill=(226, 232, 240, 255), width=3)
    draw.line((0, height - 1, width, height - 1), fill=(226, 232, 240, 255), width=3)
    return canvas


def _build_fonts_and_palette():
    fonts = {
        "title": _load_font(28, bold=True),
        "brand": _load_font(15, bold=True),
        "date": _load_font(21, bold=True),
        "badge": _load_font(15, bold=True),
        "meta": _load_font(19, bold=False),
        "group": _load_font(32, bold=True),
        "grid_group": _load_font(22, bold=True),
        "grid_iv": _load_font(17, bold=True),
        "iv": _load_font(24, bold=True),
        "iv_dur": _load_font(18, bold=True),
        "empty": _load_font(21, bold=True),
        "total_lbl": _load_font(20, bold=False),
        "total_val": _load_font(23, bold=True),
        "footer": _load_font(20, bold=True),
    }
    palette = {
        "bg": (246, 247, 249, 255),
        "surface": (255, 255, 255, 255),
        "tile_bg": (238, 241, 245, 255),
        "border": (203, 213, 225, 255),
        "divider": (226, 232, 240, 255),
        "title": (15, 23, 42, 255),
        "text": (30, 41, 59, 255),
        "muted": (100, 116, 139, 255),
        "amber_bg": (245, 158, 11, 255),
        "amber_border": (217, 119, 6, 255),
        "amber_text": (15, 23, 42, 255),
        "tomorrow_bg": (255, 247, 237, 255),
        "tomorrow_border": (234, 88, 12, 255),
        "tomorrow_text": (154, 52, 18, 255),
        "row_bg": (248, 250, 252, 255),
        "row_border": (203, 213, 225, 255),
        "past_bg": (241, 245, 249, 255),
        "past_border": (226, 232, 240, 255),
        "past_text": (148, 163, 184, 255),
        "active_bg": (254, 226, 226, 255),
        "active_border": (220, 38, 38, 255),
        "active_text": (153, 27, 27, 255),
        "pill_bg": (226, 232, 240, 255),
        "row_dot": (37, 99, 235, 255),
        "changed_bg": (254, 243, 199, 255),
        "changed_border": (217, 119, 6, 255),
        "changed_text": (146, 64, 14, 255),
        "ok_bg": (220, 252, 231, 255),
        "ok_border": (22, 163, 74, 255),
        "ok_text": (21, 128, 61, 255),
        "total_bg": (241, 245, 249, 255),
        "total_border": (148, 163, 184, 255),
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
    box_h = 74
    box_bottom = top_y + box_h
    _draw_rounded_box(
        draw,
        (pad_x, top_y, width - pad_x, box_bottom),
        radius=16,
        fill=palette["surface"],
        outline=palette["border"],
        width=1,
    )

    tw, th = _text_size(draw, title_txt, fonts["title"])
    text_y = top_y + (box_h - th) // 2 - 1

    if left_meta:
        _, lh = _text_size(draw, left_meta, fonts["meta"])
        draw.text((pad_x + 24, top_y + (box_h - lh) // 2 - 1), left_meta, font=fonts["meta"], fill=palette["muted"])

    if right_meta:
        mw, mh = _text_size(draw, right_meta, fonts["date"])
        pill_w = mw + 28
        pill_h = 44
        px1 = width - pad_x - 20 - pill_w
        py1 = top_y + (box_h - pill_h) // 2
        _draw_rounded_box(
            draw,
            (px1, py1, px1 + pill_w, py1 + pill_h),
            radius=10,
            fill=palette["amber_bg"],
            outline=palette["amber_border"],
            width=1,
        )
        draw.text((px1 + 14, py1 + (pill_h - mh) // 2 - 1), right_meta, font=fonts["date"], fill=palette["amber_text"])

        start_x = (width - tw) // 2
        draw.text((start_x, text_y), title_txt, font=fonts["title"], fill=palette["title"])
    else:
        brand_txt = "LOE MONITOR"
        bw, bh = _text_size(draw, brand_txt, fonts["brand"])
        bx1 = width - pad_x - 20 - (bw + 22)
        by1 = top_y + (box_h - 34) // 2
        _draw_rounded_box(
            draw,
            (bx1, by1, bx1 + bw + 22, by1 + 34),
            radius=9,
            fill=palette["tile_bg"],
            outline=palette["border"],
            width=1,
        )
        draw.text((bx1 + 11, by1 + (34 - bh) // 2 - 1), brand_txt, font=fonts["brand"], fill=palette["muted"])
        draw.text((pad_x + 24, text_y), title_txt, font=fonts["title"], fill=palette["title"])

    return box_bottom + 20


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
        radius=18,
        fill=palette["surface"],
        outline=palette["tomorrow_border"] if is_tomorrow else palette["border"],
        width=2 if is_tomorrow else 1,
    )

    hy = card_top + card_pad_y

    grp_text = f"Група {group}"
    gw, gh = _text_size(draw, grp_text, fonts["group"])
    grp_box_w = gw + 28
    grp_box_h = gh + 12
    _draw_rounded_box(
        draw,
        (inner_x, hy, inner_x + grp_box_w, hy + grp_box_h),
        radius=12,
        fill=palette["amber_bg"],
        outline=palette["amber_border"],
        width=1,
    )
    draw.text((inner_x + 14, hy + (grp_box_h - gh) // 2 - 1), grp_text, font=fonts["group"], fill=palette["amber_text"])

    date_label = (date_str or "").strip() or "—"
    dw, dh = _text_size(draw, date_label, fonts["date"])
    date_pill_w = dw + 24
    date_pill_h = 38
    date_pill_x = inner_right - date_pill_w
    date_pill_y = hy + (grp_box_h - date_pill_h) // 2

    _draw_rounded_box(
        draw,
        (date_pill_x, date_pill_y, inner_right, date_pill_y + date_pill_h),
        radius=10,
        fill=palette["tomorrow_bg"] if is_tomorrow else palette["tile_bg"],
        outline=palette["tomorrow_border"] if is_tomorrow else palette["border"],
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
                radius=12,
                fill=palette["changed_bg"] if is_changed else palette["row_bg"],
                outline=palette["changed_border"] if is_changed else palette["row_border"],
                width=1,
            )
            draw.ellipse(
                (inner_x + 13, iy + row_h // 2 - 5, inner_x + 23, iy + row_h // 2 + 5),
                fill=palette["changed_border"] if is_changed else palette["row_dot"],
            )

            iw, ih = _text_size(draw, label, fonts["iv"])
            draw.text(
                (inner_x + 36, iy + (row_h - ih) // 2 - 1),
                label,
                font=fonts["iv"],
                fill=palette["changed_text"] if is_changed else palette["text"],
            )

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
                    radius=8,
                    fill=palette["surface"] if is_changed else palette["pill_bg"],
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
                _draw_rounded_box(draw, (cx1, cy1, cx1 + ch_w, cy1 + ch_h), radius=8, fill=palette["amber_bg"])
                draw.text((cx1 + 9, cy1 + (ch_h - chh) // 2 - 1), ch_txt, font=fonts["badge"], fill=palette["amber_text"])

            iy += row_h + row_gap
    else:
        _draw_rounded_box(
            draw,
            (inner_x, iy, inner_right, iy + row_h),
            radius=12,
            fill=palette["ok_bg"],
            outline=palette["ok_border"],
            width=1,
        )
        empty_txt = "✓  Електроенергія є"
        ew, eh = _text_size(draw, empty_txt, fonts["empty"])
        draw.text((inner_x + 18, iy + (row_h - eh) // 2 - 1), empty_txt, font=fonts["empty"], fill=palette["ok_text"])

    if show_total:
        ty = card_bottom - card_pad_y - total_box_h
        _draw_rounded_box(
            draw,
            (inner_x, ty, inner_right, ty + total_box_h),
            radius=12,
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
            radius=10,
            fill=palette["amber_bg"],
            outline=palette["amber_border"],
            width=1,
        )
        draw.text((bx1 + 12, by1 + (badge_h - tvh) // 2 - 1), total_val, font=fonts["total_val"], fill=palette["amber_text"])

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
    total_h = pad_y + 94 + card_h + pad_y

    fonts, palette = _build_fonts_and_palette()
    canvas = _build_light_canvas(width, total_h)
    draw = ImageDraw.Draw(canvas)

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

    out = io.BytesIO()
    canvas.convert("RGB").save(out, format="PNG", optimize=True)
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

    canvas = _build_light_canvas(width, est_h)
    draw = ImageDraw.Draw(canvas)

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

    final_h = min(est_h, cur_y + pad_y)
    out = io.BytesIO()
    canvas.crop((0, 0, width, final_h)).convert("RGB").save(out, format="PNG", optimize=True)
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
            idx = r * cols + c
            if idx >= len(items):
                continue
            ivs = [x.strip() for x in (items[idx].get("intervals") or []) if _format_interval_label(x)]
            cnt = max(1, len(ivs))
            cell_h = 16 + 44 + 16 + cnt * 44 + (cnt - 1) * 8 + 18
            max_h = max(max_h, cell_h)
        row_heights.append(max_h)

    hhmm = _extract_hhmm(updated_at, now_dt)
    footer_h = 44
    total_h = pad_y + 94 + sum(row_heights) + gap_y * max(0, rows_count - 1) + footer_h + pad_y
    canvas = _build_light_canvas(width, total_h)
    draw = ImageDraw.Draw(canvas)

    cur_y = _draw_title_box(
        draw,
        width=width,
        pad_x=pad_x,
        top_y=pad_y,
        title_txt="Графік погодинних відключень · Усі групи",
        left_meta=f"Дата: {(date_str or '').strip() or '—'}",
        right_meta=(date_str or "").strip() or "—",
        fonts=fonts,
        palette=palette,
    )

    for r, rh in enumerate(row_heights):
        for c in range(cols):
            idx = r * cols + c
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
                radius=16,
                fill=palette["tile_bg"],
                outline=palette["amber_border"] if has_changed_tile else palette["border"],
                width=2 if has_changed_tile else 1,
            )

            grp_lbl = str(entry["group"]).strip()
            gw, gh = _text_size(draw, grp_lbl, fonts["grid_group"])
            grp_w = gw + 24
            _draw_rounded_box(
                draw,
                (x0 + 14, y0 + 16, x0 + 14 + grp_w, y0 + 16 + gh + 10),
                radius=9,
                fill=palette["amber_bg"],
                outline=palette["amber_border"],
                width=1,
            )
            draw.text((x0 + 26, y0 + 20), grp_lbl, font=fonts["grid_group"], fill=palette["amber_text"])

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
                            palette["active_border"],
                            palette["active_text"],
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
                            palette["past_text"],
                            palette["past_text"],
                        )
                    else:
                        r_fill, r_border, dot_col, txt_col = (
                            palette["surface"],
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

    footer_txt = f"Інформація станом на {hhmm} {(date_str or '').strip()}"
    draw.text((pad_x, cur_y + 6), footer_txt, font=fonts["footer"], fill=palette["title"])

    out = io.BytesIO()
    canvas.convert("RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()
