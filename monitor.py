import hashlib
import io
import os
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import requests
from PIL import Image
from pydantic import BaseModel, Field
from playwright.sync_api import sync_playwright
from google import genai
from google.genai import types

from crop_loe import crop_group_card

LOE_URL = "https://poweron.loe.lviv.ua/"
TELEGRAM_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
WORKER_URL = os.environ["WORKER_URL"].rstrip("/")
SYNC_SECRET = os.environ["SYNC_SECRET"]
KYIV_TZ = ZoneInfo("Europe/Kyiv")


class DayOutages(BaseModel):
    date: str = Field(description="Дата графіка у форматі ДД.ММ.РРРР, наприклад '28.11.2026'")
    updated_at: str = Field(description="Час оновлення на сайті для цього графіка, наприклад '19:03' або 'станом на 19:03', або порожній рядок")
    outages: list[str] = Field(description="Список інтервалів відключень у форматі '11:00 – 15:30'. Якщо відключень немає — []")


class GroupSchedule(BaseModel):
    group: str = Field(description="Номер черги: 1.1, 1.2, 2.1, 2.2, 3.1, 3.2, 4.1, 4.2, 5.1, 5.2, 6.1, 6.2")
    days: list[DayOutages] = Field(description="Усі дні на сторінці для цієї черги (сьогодні та, якщо вже опубліковано, завтра)")


class FullScheduleAnalysis(BaseModel):
    has_data: bool = Field(description="True, якщо вдалося знайти графіки відключень на сторінці")
    groups: list[GroupSchedule] = Field(description="Список усіх 12 підгруп від 1.1 до 6.2")


def parse_interval_bounds(iv: str) -> tuple[int, int, str, str] | None:
    m = re.match(r"^(\d{1,2}):(\d{2})\s*[–\-—]\s*(\d{1,2}):(\d{2})", iv.strip())
    if not m:
        return None
    sh, sm, eh, em = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    if end_min == 0 and start_min > 0:
        end_min = 1440
    return start_min, end_min, f"{sh:02d}:{sm:02d}", f"{eh:02d}:{em:02d}"


def format_diff_hm(diff_mins: int) -> str:
    if diff_mins <= 0:
        return "менше 1 хв"
    h, m = divmod(diff_mins, 60)
    if h > 0 and m > 0:
        return f"{h} год {m} хв"
    if h > 0:
        return f"{h} год"
    return f"{m} хв"


def calc_total_outage_duration(outages: list[str]) -> str:
    total_mins = 0
    for iv in outages:
        bounds = parse_interval_bounds(iv)
        if bounds and bounds[1] > bounds[0]:
            total_mins += bounds[1] - bounds[0]
    if total_mins <= 0:
        return ""
    h, mins = divmod(total_mins, 60)
    if h > 0 and mins > 0:
        return f"{h} год {mins} хв"
    if h > 0:
        return f"{h} год"
    return f"{mins} хв"


def format_intervals_inline(outages: list[str]) -> str:
    if not outages:
        return "вимкнень не заплановано"
    return ", ".join(x.strip() for x in outages)


def extract_time_only(raw_updated: str) -> str:
    cleaned = raw_updated.strip()
    if not cleaned:
        return ""
    m = re.search(r"(\d{1,2}:\d{2})", cleaned)
    if m:
        return m.group(1)
    return re.sub(r"^(?:останнє оновлення графіку\s+)?станом на\s+", "", cleaned, flags=re.I).strip()


def format_day_block(day: DayOutages, label: str = "") -> str:
    prefix = f" ({label})" if label else ""
    t_only = extract_time_only(day.updated_at)
    upd = f" · оновлено о {t_only}" if t_only else ""
    lines = [f"📅 {day.date}{prefix}{upd}"]
    if day.outages:
        for interval in day.outages:
            lines.append(f"  • {interval.strip()}")
        total_str = calc_total_outage_duration(day.outages)
        if total_str:
            lines.append(f"  ⏱️ Всього без світла: {total_str}")
    else:
        lines.append("  ✅ Вимкнень не заплановано")
    return "\n".join(lines)


def format_live_status(group: str, days_map: dict[str, list[str]], now_kyiv: datetime) -> str:
    today_str = now_kyiv.strftime("%d.%m.%Y")
    tomorrow_str = (now_kyiv.date() + timedelta(days=1)).strftime("%d.%m.%Y")
    now_mins = now_kyiv.hour * 60 + now_kyiv.minute
    time_str = now_kyiv.strftime("%H:%M")

    today_ivs = days_map.get(today_str, [])
    has_tomorrow = tomorrow_str in days_map
    tomorrow_ivs = days_map.get(tomorrow_str, [])

    active = None
    next_today = None
    for iv in today_ivs:
        b = parse_interval_bounds(iv)
        if not b:
            continue
        if b[0] <= now_mins < b[1]:
            active = b
        elif b[0] > now_mins and next_today is None:
            next_today = b

    next_tomorrow = None
    if has_tomorrow:
        for iv in tomorrow_ivs:
            b = parse_interval_bounds(iv)
            if b:
                next_tomorrow = b
                break

    if active:
        rem_str = format_diff_hm(active[1] - now_mins)
        return (
            f"🔴 Зараз у групі {group} триває вимкнення: {active[2]} – {active[3]} (станом на {time_str})\n"
            f"💡 Орієнтовне увімкнення о {active[3]} (через {rem_str})"
        )

    lines = [f"🟢 Зараз у групі {group} вимкнень немає (станом на {time_str})"]
    if next_today:
        diff_str = format_diff_hm(next_today[0] - now_mins)
        lines.append(f"⏭️ Наступне вимкнення: сьогодні {next_today[2]} – {next_today[3]} (через {diff_str})")
    elif has_tomorrow and next_tomorrow:
        diff = (1440 - now_mins) + next_tomorrow[0]
        lines.append(f"⏭️ Наступне вимкнення: завтра {next_tomorrow[2]} – {next_tomorrow[3]} (через {format_diff_hm(diff)})")
    elif has_tomorrow:
        lines.append("✅ Сьогодні та завтра вимкнень більше не заплановано")
    else:
        lines.append("✅ Сьогодні вимкнень більше не заплановано (графік на завтра ще не опубліковано)")

    return "\n".join(lines)


def format_full_group_message(
    group: str,
    days: list[DayOutages],
    today_str: str,
    tomorrow_str: str,
) -> str:
    sorted_days = sorted(days, key=lambda d: datetime.strptime(d.date, "%d.%m.%Y"))
    day_blocks = []
    for d in sorted_
