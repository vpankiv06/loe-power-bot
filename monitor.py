import hashlib
import os
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import requests
from PIL import Image
from pydantic import BaseModel, Field
from playwright.sync_api import sync_playwright

from simple_card import render_combined_group_card, render_simple_group_card

try:
    from simple_card import render_all_groups_card
except ImportError:
    render_all_groups_card = None

LOE_URL = "https://poweron.loe.lviv.ua/"
TELEGRAM_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
WORKER_URL = os.environ["WORKER_URL"].rstrip("/")
SYNC_SECRET = os.environ["SYNC_SECRET"]
GPV_UPLOAD_CHAT_ID = os.environ.get("GPV_UPLOAD_CHAT_ID", "").strip()
DEFAULT_UPLOAD_CHAT_ID = "855689413"
KYIV_TZ = ZoneInfo("Europe/Kyiv")
MAX_LOG_ENTRIES = 100

UPLOAD_SLEEP_SEC = 2.2
UPLOAD_MAX_RETRIES_429 = 2

ALL_GROUPS_ORDER = [
    "1.1", "1.2",
    "2.1", "2.2",
    "3.1", "3.2",
    "4.1", "4.2",
    "5.1", "5.2",
    "6.1", "6.2",
]

HEADER_RE = re.compile(
    r"графік\s+погодинних\s+відключень\s+на\s+(\d{2}\.\d{2}\.\d{4})",
    re.IGNORECASE,
)
GROUP_LINE_RE = re.compile(r"^\s*група\s+([1-6]\.[12])\b\.?\s*(.*)$", re.IGNORECASE)
INTERVAL_RE = re.compile(
    r"(?:з\s*)?(\d{1,2}:\d{2})\s*(?:[–\-—]|до)\s*(\d{1,2}:\d{2})",
    re.IGNORECASE,
)
UPDATED_AT_RE = re.compile(r"інформація\s+станом\s+на\s+(\d{1,2}:\d{2})", re.IGNORECASE)


class LogEntry(BaseModel):
    ts: str
    scope: str  # "system" | "user"
    level: str  # "INFO" | "WARN" | "ERROR"
    event: str
    user_id: str | None = None
    details: str = ""


class DayOutages(BaseModel):
    date: str = Field(description="Дата графіка у форматі ДД.ММ.РРРР, наприклад '21.12.2026'")
    updated_at: str = Field(default="", description="Час оновлення на сайті для цього графіка")
    outages: list[str] = Field(default_factory=list, description="Інтервали у форматі '11:00 – 15:30'")


class GroupSchedule(BaseModel):
    group: str
    days: list[DayOutages] = Field(default_factory=list)


class FullScheduleAnalysis(BaseModel):
    has_data: bool
    groups: list[GroupSchedule] = Field(default_factory=list)


def add_log(
    logs: list[dict],
    event: str,
    scope: str = "system",
    level: str = "INFO",
    user_id: str | None = None,
    details: str = "",
) -> None:
    ts = datetime.now(KYIV_TZ).strftime("%d.%m.%Y %H:%M:%S")
    entry = LogEntry(
        ts=ts,
        scope=scope,
        level=level,
        event=event,
        user_id=str(user_id) if user_id is not None else None,
        details=details[:240],
    )
    logs.append(entry.model_dump())
    if len(logs) > MAX_LOG_ENTRIES:
        del logs[:-MAX_LOG_ENTRIES]


def _is_telegram_blocked_response(resp: requests.Response, body: dict | None = None) -> bool:
    if resp.status_code == 403:
        return True
    if isinstance(body, dict):
        if body.get("error_code") == 403:
            return True
        desc = str(body.get("description", "")).lower()
        if "bot was blocked by the user" in desc or "user is deactivated" in desc or "forbidden" in desc:
            return True
    text_low = (resp.text or "").lower()
    return "bot was blocked by the user" in text_low or "user is deactivated" in text_low


def _extract_retry_after(resp: requests.Response, body: dict | None = None) -> int:
    if isinstance(body, dict):
        params = body.get("parameters")
        if isinstance(params, dict) and params.get("retry_after") is not None:
            try:
                return max(1, int(params["retry_after"]))
            except Exception:
                pass
    hdr = resp.headers.get("Retry-After")
    if hdr:
        try:
            return max(1, int(float(hdr)))
        except Exception:
            pass
    m = re.search(r"retry after\s+(\d+)", (resp.text or "").lower())
    return max(1, int(m.group(1))) if m else 60


def _safe_json(resp: requests.Response) -> dict:
    try:
        data = resp.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _normalize_hhmm(raw: str) -> str:
    h, m = map(int, raw.strip().split(":"))
    return f"{h:02d}:{m:02d}"


def parse_interval_bounds(iv: str) -> tuple[int, int, str, str] | None:
    m = INTERVAL_RE.match(iv.strip())
    if not m:
        return None
    sh, sm = map(int, m.group(1).split(":"))
    eh, em = map(int, m.group(2).split(":"))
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


def calc_day_minutes(outages: list[str]) -> int:
    total_mins = 0
    for iv in outages or []:
        bounds = parse_interval_bounds(iv)
        if bounds and bounds[1] > bounds[0]:
            total_mins += bounds[1] - bounds[0]
    return total_mins


def calc_total_outage_duration(outages: list[str]) -> str:
    total_mins = calc_day_minutes(outages)
    if total_mins <= 0:
        return ""
    h, mins = divmod(total_mins, 60)
    if h > 0 and mins > 0:
        return f"{h} год {mins} хв"
    if h > 0:
        return f"{h} год"
    return f"{mins} хв"


def update_outage_stats(
    raw_stats: dict | None,
    state_map: dict[str, dict[str, list[str]]],
    today_date,
) -> dict:
    stats = dict(raw_stats) if isinstance(raw_stats, dict) else {}

    for group, days_map in (state_map or {}).items():
        if not isinstance(days_map, dict):
            continue
        for date_str, intervals in days_map.items():
            try:
                d_obj = datetime.strptime(date_str, "%d.%m.%Y").date()
            except ValueError:
                continue
            if d_obj < today_date:
                continue

            month_key = d_obj.strftime("%Y-%m")
            month_bucket = stats.get(month_key)
            if not isinstance(month_bucket, dict):
                month_bucket = {}
            days_bucket = month_bucket.get("days")
            if not isinstance(days_bucket, dict):
                days_bucket = {}
            day_groups = days_bucket.get(date_str)
            if not isinstance(day_groups, dict):
                day_groups = {}

            day_groups[group] = calc_day_minutes(intervals if isinstance(intervals, list) else [])
            days_bucket[date_str] = day_groups
            month_bucket["days"] = days_bucket
            stats[month_key] = month_bucket

    return stats


def format_intervals_inline(outages: list[str]) -> str:
    if not outages:
        return "вимкнень не заплановано"
    return ", ".join(x.strip() for x in outages)


def format_day_block(day: DayOutages, label: str = "", synced_stamp: str = "") -> str:
    prefix = f" ({label})" if label else ""
    stamp = (synced_stamp or "").strip()
    suffix = f" : станом на {stamp}" if stamp else ""
    lines = [f"📅 {day.date}{prefix}{suffix}"]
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
    synced_stamp: str = "",
) -> str:
    sorted_days = sorted(days, key=lambda d: datetime.strptime(d.date, "%d.%m.%Y"))
    day_blocks = []
    for d in sorted_days:
        label = ""
        if d.date == today_str:
            label = "сьогодні"
        elif d.date == tomorrow_str:
            label = "завтра"
        day_blocks.append(format_day_block(d, label, synced_stamp=synced_stamp))

    joined_days = "\n\n".join(day_blocks)
    return f"💡 Графік відключень: група {group}\n\n{joined_days}"


def _build_schedules_hash(page_text: str) -> str:
    """Рахує хеш лише по секціях графіків, щоб ігнорувати динамічні мітки часу поза графіками."""
    headers = list(HEADER_RE.finditer(page_text or ""))
    if not headers:
        return hashlib.sha256((page_text or "").encode("utf-8")).hexdigest()

    parts = []
    for i, h in enumerate(headers):
        date_str = h.group(1)
        start = h.end()
        end = headers[i + 1].start() if i + 1 < len(headers) else len(page_text)
        section = page_text[start:end]
        sec_lines = [f"HEADER:{date_str}"]
        for raw_ln in section.splitlines():
            ln = raw_ln.strip()
            if not ln or ln.lower().startswith("інформація станом на"):
                continue
            gm = GROUP_LINE_RE.match(ln)
            if gm:
                grp = gm.group(1)
                rest = gm.group(2).strip()
                ivs = [
                    f"{_normalize_hhmm(m.group(1))} – {_normalize_hhmm(m.group(2))}"
                    for m in INTERVAL_RE.finditer(rest)
                ]
                sec_lines.append(f"{grp}:{','.join(ivs) if ivs else rest.lower()}")
        parts.append("\n".join(sec_lines))

    normalized = "\n---\n".join(parts)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _scrape_once() -> tuple[str, list[Image.Image], str]:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1440, "height": 1800},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        )
        page = context.new_page()
        page.goto(LOE_URL, wait_until="domcontentloaded", timeout=35000)
        page.wait_for_timeout(1500)

        page_text = page.inner_text("body").strip()
        page_hash = _build_schedules_hash(page_text)

        browser.close()
        return page_text, [], page_hash


def scrape_loe_page(retries: int = 2) -> tuple[str, list[Image.Image], str]:
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            return _scrape_once()
        except Exception as e:
            last_err = e
            print(f"Помилка завантаження сторінки (спроба {attempt}/{retries}): {str(e)[:160]}")
            if attempt < retries:
                time.sleep(2)
    raise RuntimeError(f"Не вдалося завантажити {LOE_URL}: {last_err}")


def analyze_all_groups(text: str, images: list | None = None) -> FullScheduleAnalysis:
    raw_text = text or ""
    headers = list(HEADER_RE.finditer(raw_text))
    if not headers:
        return FullScheduleAnalysis(has_data=False, groups=[])

    parsed_by_group: dict[str, dict[str, DayOutages]] = {g: {} for g in ALL_GROUPS_ORDER}
    found_any = False

    for i, h in enumerate(headers):
        date_str = h.group(1)
        start = h.end()
        end = headers[i + 1].start() if i + 1 < len(headers) else len(raw_text)
        section_text = raw_text[start:end]

        updated_match = UPDATED_AT_RE.search(section_text)
        updated_at = updated_match.group(1) if updated_match else ""

        for raw_ln in section_text.splitlines():
            ln = raw_ln.strip()
            if not ln or ln.lower().startswith("інформація станом на"):
                continue

            gm = GROUP_LINE_RE.match(ln)
            if not gm:
                continue

            grp = gm.group(1)
            if grp not in parsed_by_group:
                continue

            rest = gm.group(2).strip()
            rest_low = rest.lower()

            intervals: list[str] = []
            for iv_m in INTERVAL_RE.finditer(rest):
                iv_norm = f"{_normalize_hhmm(iv_m.group(1))} – {_normalize_hhmm(iv_m.group(2))}"
                if iv_norm not in intervals:
                    intervals.append(iv_norm)

            if intervals or (
                "електроенергії немає" not in rest_low
                and any(
                    tok in rest_low
                    for tok in ("електроенергія є", "відключень немає", "без відключень")
                )
            ):
                parsed_by_group[grp][date_str] = DayOutages(
                    date=date_str,
                    updated_at=updated_at,
                    outages=sorted(intervals),
                )
                found_any = True

    if not found_any:
        return FullScheduleAnalysis(has_data=False, groups=[])

    groups_out = [
        GroupSchedule(
            group=g,
            days=sorted(
                parsed_by_group[g].values(),
                key=lambda d: datetime.strptime(d.date, "%d.%m.%Y"),
            ),
        )
        for g in ALL_GROUPS_ORDER
    ]
    return FullScheduleAnalysis(has_data=True, groups=groups_out)


def upload_card_and_get_file_id(
    chat_id: str,
    image_bytes: bytes,
    filename: str,
    caption: str = "",
    delete_after: bool = True,
    rate_limit_state: dict | None = None,
    max_retries_429: int = UPLOAD_MAX_RETRIES_429,
) -> str | None:
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"

    for attempt in range(max_retries_429 + 1):
        now_ts = time.time()
        if rate_limit_state is not None:
            retry_until = float(rate_limit_state.get("retry_until", 0) or 0)
            if now_ts < retry_until:
                wait_sec = retry_until - now_ts
                if wait_sec <= 45 and attempt < max_retries_429:
                    print(f"Очікування FloodWait {wait_sec:.1f} с перед заливкою {filename}...")
                    time.sleep(wait_sec + 0.5)
                else:
                    return "RATE_LIMITED"

        try:
            data = {"chat_id": str(chat_id), "disable_notification": "true"}
            if caption:
                data["caption"] = caption[:1024]
            resp = requests.post(
                url,
                data=data,
                files={"photo": (filename, image_bytes, "image/png")},
                timeout=30,
            )
            body = _safe_json(resp)
            if _is_telegram_blocked_response(resp, body):
                print(f"Чат {chat_id} заблокував бота (403) — пропускаємо upload без повторів.")
                return None

            err_code = body.get("error_code", resp.status_code)
            if resp.status_code == 429 or err_code == 429:
                retry_after = _extract_retry_after(resp, body)
                if rate_limit_state is not None:
                    rate_limit_state["retry_until"] = time.time() + retry_after
                    rate_limit_state["last_retry_after"] = retry_after

                if attempt < max_retries_429 and retry_after <= 45:
                    sleep_sec = retry_after + 1.5
                    print(
                        f"HTTP 429 при заливці {filename} у {chat_id}: "
                        f"пауза {sleep_sec:.1f} с (спроба {attempt + 1}/{max_retries_429})..."
                    )
                    time.sleep(sleep_sec)
                    continue

                print(f"Не вдалося завантажити картку для file_id у {chat_id} (HTTP 429): retry after {retry_after}s")
                return "RATE_LIMITED"

            if not resp.ok or not body.get("ok"):
                desc = body.get("description", resp.text[:160])
                print(f"Не вдалося завантажити картку для file_id у {chat_id} (HTTP {err_code}): {desc}")
                return None

            result = body.get("result", {})
            photos = result.get("photo", [])
            file_id = photos[-1].get("file_id") if photos else None
            msg_id = result.get("message_id")

            if delete_after and msg_id:
                try:
                    requests.post(
                        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/deleteMessage",
                        json={"chat_id": str(chat_id), "message_id": msg_id},
                        timeout=10,
                    )
                except Exception:
                    pass

            if rate_limit_state is not None:
                rate_limit_state["retry_until"] = 0.0

            if file_id:
                time.sleep(UPLOAD_SLEEP_SEC)
            return file_id
        except Exception as e:
            print(f"Виняток при отриманні file_id для картки: {str(e)[:160]}")
            if attempt < max_retries_429:
                time.sleep(2.0)
                continue
            return None

    return "RATE_LIMITED"


def _render_simple_card_safe(
    group: str,
    date_str: str,
    intervals: list[str],
    updated_at: str = "",
    is_tomorrow: bool = False,
    changed_intervals: list[str] | set[str] | None = None,
) -> bytes:
    try:
        return render_simple_group_card(
            group=group,
            date_str=date_str,
            intervals=intervals,
            updated_at=updated_at,
            is_tomorrow=is_tomorrow,
            changed_intervals=changed_intervals,
        )
    except TypeError:
        return render_simple_group_card(
            group=group,
            date_str=date_str,
            intervals=intervals,
            updated_at=updated_at,
            is_tomorrow=is_tomorrow,
        )


def _render_combined_card_safe(group: str, days_entries: list[dict]) -> bytes:
    try:
        return render_combined_group_card(group=group, days_entries=days_entries)
    except TypeError:
        stripped = [
            {k: v for k, v in entry.items() if k != "changed_intervals"}
            for entry in days_entries
        ]
        return render_combined_group_card(group=group, days_entries=stripped)


def _render_all_groups_card_safe(
    groups_data: list[dict],
    date_str: str,
    updated_at: str,
    now_kyiv: datetime,
) -> bytes:
    assert render_all_groups_card is not None
    try:
        return render_all_groups_card(
            groups_data=groups_data,
            date_str=date_str,
            updated_at=updated_at,
            now_kyiv=now_kyiv,
        )
    except TypeError:
        return render_all_groups_card(
            groups_data=groups_data,
            date_str=date_str,
            updated_at=updated_at,
        )


def send_simple_group_card(
    chat_id: str,
    group: str,
    date_str: str,
    intervals: list[str],
    updated_at: str = "",
    is_tomorrow: bool = False,
    changed_intervals: list[str] | set[str] | None = None,
    caption: str = "",
    cached_file_id: str | None = None,
) -> tuple[str | None, bool]:
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
    try:
        if cached_file_id:
            payload = {"chat_id": str(chat_id), "photo": cached_file_id}
            if caption:
                payload["caption"] = caption[:1024]
                payload["parse_mode"] = "HTML"
            resp = requests.post(url, data=payload, timeout=20)
            body = _safe_json(resp)
            if _is_telegram_blocked_response(resp, body):
                return None, True
            if resp.ok and body.get("ok"):
                return cached_file_id, False

        card_png = _render_simple_card_safe(
            group=group,
            date_str=date_str,
            intervals=intervals,
            updated_at=updated_at,
            is_tomorrow=is_tomorrow,
            changed_intervals=changed_intervals,
        )
        data = {"chat_id": str(chat_id)}
        if caption:
            data["caption"] = caption[:1024]
            data["parse_mode"] = "HTML"

        resp = requests.post(
            url,
            data=data,
            files={"photo": (f"card_{group.replace('.', '_')}.png", card_png, "image/png")},
            timeout=30,
        )
        body = _safe_json(resp)
        if _is_telegram_blocked_response(resp, body):
            return None, True
        if not resp.ok:
            print(f"Помилка sendPhoto для {chat_id} (група {group}): HTTP {resp.status_code} {resp.text[:160]}")
            return None, False

        if not body.get("ok"):
            print(f"Telegram API відхилив фото для {chat_id}: {body}")
            return None, False

        photos = body.get("result", {}).get("photo", [])
        file_id = photos[-1].get("file_id") if photos else None
        return file_id, False
    except Exception as e:
        print(f"Виняток при надсиланні спрощеної картки для {chat_id} (група {group}): {str(e)[:160]}")
        return None, False


def _upload_all_groups_cards(
    upload_chat_id: str,
    state_map: dict[str, dict[str, list[str]]],
    changed_intervals_by_group_date: dict[tuple[str, str], list[str]],
    card_file_ids: dict[str, str],
    today_str: str,
    tomorrow_str: str,
    now_kyiv: datetime,
    force_dates: set[str] | None = None,
    event_logs: list[dict] | None = None,
    rate_limit_state: dict | None = None,
) -> int:
    if render_all_groups_card is None or not upload_chat_id or not state_map:
        if event_logs is not None:
            add_log(
                event_logs,
                "all_card_skip",
                scope="system",
                level="WARN",
                details=f"renderer={render_all_groups_card is not None}, chat={bool(upload_chat_id)}, state={bool(state_map)}",
            )
        return 0

    ordered_groups = [g for g in ALL_GROUPS_ORDER if g in state_map] + sorted(
        g for g in state_map.keys() if g not in ALL_GROUPS_ORDER
    )

    dates_for_all = [today_str]
    if any(tomorrow_str in (state_map.get(g) or {}) for g in ordered_groups):
        dates_for_all.append(tomorrow_str)

    for k in list(card_file_ids.keys()):
        if k.startswith("all|"):
            d_key = k.split("|", 1)[1]
            if d_key not in dates_for_all:
                del card_file_ids[k]

    time_stamp = now_kyiv.strftime("%H:%M")
    uploaded = 0

    for d_str in dates_for_all:
        if force_dates is not None and d_str not in force_dates:
            continue

        all_groups_payload = []
        for g in ordered_groups:
            g_days = state_map.get(g) or {}
            intervals = g_days.get(d_str, []) if isinstance(g_days.get(d_str), list) else []
            all_groups_payload.append(
                {
                    "group": g,
                    "intervals": intervals,
                    "changed_intervals": changed_intervals_by_group_date.get((g, d_str), []),
                }
            )

        if not all_groups_payload:
            continue

        try:
            all_png = _render_all_groups_card_safe(
                groups_data=all_groups_payload,
                date_str=d_str,
                updated_at=time_stamp,
                now_kyiv=now_kyiv,
            )
            all_fid = upload_card_and_get_file_id(
                chat_id=upload_chat_id,
                image_bytes=all_png,
                filename=f"card_all_{d_str.replace('.', '_')}.png",
                caption=f"Card ALL {d_str}",
                delete_after=True,
                rate_limit_state=rate_limit_state,
            )
            if all_fid == "RATE_LIMITED":
                if event_logs is not None:
                    add_log(event_logs, "all_card_rate_limited", scope="system", level="WARN", details=f"date={d_str}")
                break
            if all_fid:
                card_file_ids[f"all|{d_str}"] = all_fid
                uploaded += 1
                print(f"Завантажено загальну картку all|{d_str}")
            elif event_logs is not None:
                add_log(event_logs, "all_card_upload_fail", scope="system", level="ERROR", details=f"date={d_str}")
        except Exception as e:
            err = str(e)[:120]
            print(f"Не вдалося згенерувати/завантажити загальну картку ({d_str}): {err}")
            if event_logs is not None:
                add_log(event_logs, "all_card_render_fail", scope="system", level="ERROR", details=f"date={d_str}, err={err}")

    return uploaded


def main():
    t0 = time.time()
    print("1. Швидка перевірка сторінки Львівобленерго...")

    headers = {"Authorization": f"Bearer {SYNC_SECRET}"}
    sync_resp = requests.get(f"{WORKER_URL}/sync", headers=headers, timeout=15)
    sync_resp.raise_for_status()
    sync_data = sync_resp.json()

    event_logs: list[dict] = list(sync_data.get("logs") or [])
    if len(event_logs) > MAX_LOG_ENTRIES:
        event_logs = event_logs[-MAX_LOG_ENTRIES:]

    now_kyiv = datetime.now(KYIV_TZ)
    today_date = now_kyiv.date()
    today_str = today_date.strftime("%d.%m.%Y")
    tomorrow_str = (today_date + timedelta(days=1)).strftime("%d.%m.%Y")
    synced_stamp = now_kyiv.strftime("%d.%m.%Y %H:%M")

    force_render = bool(sync_data.get("force_render"))
    raw_last_state = sync_data.get("last_state", {})
    raw_outage_stats = sync_data.get("outage_stats", {})
    raw_card_file_ids = sync_data.get("card_file_ids", {})
    rate_limit_state = {
        "retry_until": float(sync_data.get("upload_retry_until", 0) or 0),
        "last_retry_after": 0,
    }

    users = sync_data.get("users", {})
    upload_chat_id = GPV_UPLOAD_CHAT_ID or DEFAULT_UPLOAD_CHAT_ID

    state_for_stats: dict[str, dict[str, list[str]]] = {}
    if isinstance(raw_last_state, dict):
        for g, val in raw_last_state.items():
            if isinstance(val, dict):
                state_for_stats[g] = {
                    d_str: ivs for d_str, ivs in val.items() if isinstance(ivs, list)
                }

    outage_stats = update_outage_stats(raw_outage_stats, state_for_stats, today_date)

    try:
        text, images, page_hash = scrape_loe_page()
    except Exception as e:
        add_log(event_logs, "scrape_error", scope="system", level="ERROR", details=str(e))
        requests.post(
            f"{WORKER_URL}/sync",
            headers=headers,
            json={
                "last_synced_at": synced_stamp,
                "logs": event_logs,
                "outage_stats": outage_stats,
            },
            timeout=15,
        ).raise_for_status()
        raise

    prev_hash = sync_data.get("page_hash", "")
    hash_matches = bool(prev_hash and prev_hash == page_hash)

    if hash_matches and not force_render:
        card_file_ids_check = raw_card_file_ids if isinstance(raw_card_file_ids, dict) else {}
        expected_dates = {today_str}
        if any(
            isinstance(v, dict) and tomorrow_str in v
            for v in state_for_stats.values()
        ):
            expected_dates.add(tomorrow_str)

        missing_all_dates = {
            d_str for d_str in expected_dates
            if not (isinstance(card_file_ids_check.get(f"all|{d_str}"), str) and card_file_ids_check.get(f"all|{d_str}").strip())
        }

        if missing_all_dates and upload_chat_id and state_for_stats:
            if time.time() < float(rate_limit_state.get("retry_until", 0) or 0):
                rem = int(rate_limit_state["retry_until"] - time.time())
                print(f"Активний FloodWait на upload_chat_id ({rem} с) — пропускаємо догенерацію карток.")
            else:
                print(f"Хеш не змінився, але відсутні загальні картки для: {', '.join(sorted(missing_all_dates))}. Догенеровуємо...")
                updated_card_ids = {
                    k: v.strip() for k, v in card_file_ids_check.items()
                    if isinstance(k, str) and isinstance(v, str) and v.strip()
                }
                _upload_all_groups_cards(
                    upload_chat_id=upload_chat_id,
                    state_map=state_for_stats,
                    changed_intervals_by_group_date={},
                    card_file_ids=updated_card_ids,
                    today_str=today_str,
                    tomorrow_str=tomorrow_str,
                    now_kyiv=now_kyiv,
                    force_dates=missing_all_dates,
                    event_logs=event_logs,
                    rate_limit_state=rate_limit_state,
                )
                add_log(event_logs, "backfill_all_cards", scope="system", level="INFO", details=f"dates={','.join(sorted(missing_all_dates))}")
                post_payload = {
                    "gpv_file_ids": {},
                    "card_file_ids": updated_card_ids,
                    "last_synced_at": synced_stamp,
                    "logs": event_logs,
                    "outage_stats": outage_stats,
                }
                if rate_limit_state["retry_until"] > time.time():
                    post_payload["upload_retry_until"] = rate_limit_state["retry_until"]
                requests.post(
                    f"{WORKER_URL}/sync",
                    headers=headers,
                    json=post_payload,
                    timeout=15,
                ).raise_for_status()
                print(f"Догенерацію загальних карток завершено за {time.time() - t0:.1f} с.")
                return

        add_log(event_logs, "no_change", scope="system", level="INFO", details=f"hash={page_hash[:10]}")
        requests.post(
            f"{WORKER_URL}/sync",
            headers=headers,
            json={
                "last_synced_at": synced_stamp,
                "logs": event_logs,
                "outage_stats": outage_stats,
            },
            timeout=15,
        ).raise_for_status()
        print(f"Сторінка не змінилася (хеш збігається). Завершено за {time.time() - t0:.1f} с.")
        return

    if force_render:
        print("2. Увімкнено force_render — перегенеровуємо картки...")
        add_log(event_logs, "force_render_start", scope="system", level="INFO", details=f"hash={page_hash[:10]}")
    else:
        print("2. Виявлено зміни на сторінці! Розпізнаємо графіки...")

    try:
        analysis = analyze_all_groups(text, images)
    except Exception as e:
        add_log(event_logs, "ai_parse_error", scope="system", level="ERROR", details=str(e))
        requests.post(
            f"{WORKER_URL}/sync",
            headers=headers,
            json={
                "last_synced_at": synced_stamp,
                "logs": event_logs,
                "outage_stats": outage_stats,
            },
            timeout=15,
        ).raise_for_status()
        raise

    if not analysis.has_data or not analysis.groups:
        add_log(event_logs, "empty_analysis", scope="system", level="WARN", details="has_data=False або порожній список груп")
        requests.post(
            f"{WORKER_URL}/sync",
            headers=headers,
            json={
                "last_synced_at": synced_stamp,
                "logs": event_logs,
                "outage_stats": outage_stats,
            },
            timeout=15,
        ).raise_for_status()
        print("Не вдалося отримати дані графіків зі сторінки.")
        return

    last_state: dict[str, dict[str, list[str]]] = {}
    for g, val in raw_last_state.items():
        if isinstance(val, dict):
            cleaned = {}
            for d_str, intervals in val.items():
                try:
                    if datetime.strptime(d_str, "%d.%m.%Y").date() >= today_date:
                        cleaned[d_str] = intervals
                except ValueError:
                    pass
            last_state[g] = cleaned
        else:
            last_state[g] = {}

    schedules_for_kv: dict[str, str] = {}
    new_state: dict[str, dict[str, list[str]]] = {}
    notifications_by_group: dict[str, list[str]] = {}
    card_date_by_group: dict[str, str] = {}
    changed_intervals_by_group_date: dict[tuple[str, str], list[str]] = {}
    groups_with_real_changes: set[str] = set()

    for item in analysis.groups:
        g = item.group
        valid_days = []
        for d in item.days:
            try:
                if datetime.strptime(d.date, "%d.%m.%Y").date() >= today_date:
                    valid_days.append(d)
            except ValueError:
                continue

        if not valid_days:
            continue

        sorted_valid_days = sorted(valid_days, key=lambda x: datetime.strptime(x.date, "%d.%m.%Y"))
        card_date_by_group[g] = sorted_valid_days[-1].date

        prev_group_days = last_state.get(g, {})
        curr_group_days = dict(prev_group_days)
        group_events = []

        for d in sorted_valid_days:
            curr_intervals = [x.strip() for x in d.outages]
            curr_group_days[d.date] = curr_intervals

            day_tag = ""
            if d.date == today_str:
                day_tag = " (сьогодні)"
            elif d.date == tomorrow_str:
                day_tag = " (завтра)"

            if d.date not in prev_group_days:
                changed_intervals_by_group_date[(g, d.date)] = []
                if not force_render:
                    groups_with_real_changes.add(g)
                title = (
                    f"📅 З'явився графік на завтра ({d.date}) — група {g}"
                    if d.date == tomorrow_str
                    else f"📅 Опубліковано графік на {d.date}{day_tag} — група {g}"
                )
                group_events.append(
                    f"{title} : станом на {synced_stamp}\n⚡ Вимкнення: {format_intervals_inline(curr_intervals)}"
                )
            elif prev_group_days[d.date] != curr_intervals:
                old_intervals = prev_group_days[d.date]
                changed_intervals_by_group_date[(g, d.date)] = sorted(
                    set(curr_intervals) - set(old_intervals)
                )
                groups_with_real_changes.add(g)
                group_events.append(
                    f"🔄 Зміна графіка вимкнень у групі {g} на {d.date}{day_tag} : станом на {synced_stamp}\n"
                    f"❌ Було: {format_intervals_inline(old_intervals)}\n"
                    f"✅ Стало: {format_intervals_inline(curr_intervals)}"
                )
            else:
                changed_intervals_by_group_date[(g, d.date)] = []

        new_state[g] = curr_group_days
        schedules_for_kv[g] = format_full_group_message(
            g,
            valid_days,
            today_str,
            tomorrow_str,
            synced_stamp=synced_stamp,
        )

        if group_events and not force_render:
            live_line = format_live_status(g, curr_group_days, now_kyiv)
            joined_events = "\n\n━━━━━━━━━━━━━━\n\n".join(group_events)
            notifications_by_group[g] = [f"{joined_events}\n\n━━━━━━━━━━━━━━\n\n{live_line}"]

    outage_stats = update_outage_stats(outage_stats, new_state, today_date)

    card_file_ids: dict[str, str] = {}
    if isinstance(raw_card_file_ids, dict):
        for k, v in raw_card_file_ids.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                card_file_ids[k] = v.strip()

    uploaded_cards = 0
    upload_rate_limited = time.time() < float(rate_limit_state.get("retry_until", 0) or 0)
    if upload_chat_id and upload_rate_limited:
        rem = int(rate_limit_state["retry_until"] - time.time())
        if rem <= 45:
            print(f"Короткий FloodWait ({rem} с) — чекаємо і продовжуємо заливку.")
            time.sleep(rem + 0.5)
            rate_limit_state["retry_until"] = 0.0
            upload_rate_limited = False
        else:
            print(f"Активний FloodWait на upload_chat_id ({rem} с) — пропускаємо заливку карток.")

    if upload_chat_id and not upload_rate_limited:
        subscribed_groups = set()
        if isinstance(users, dict):
            for u_info in users.values():
                if isinstance(u_info, dict) and isinstance(u_info.get("groups"), list):
                    subscribed_groups.update(str(x) for x in u_info["groups"])

        ordered_groups_for_upload = sorted(
            new_state.keys(),
            key=lambda grp: (0 if grp in subscribed_groups else 1, grp),
        )

        for g in ordered_groups_for_upload:
            if upload_rate_limited:
                break
            g_days = new_state.get(g, {})
            if not isinstance(g_days, dict) or not g_days:
                continue

            sorted_d_strs = sorted(
                g_days.keys(),
                key=lambda s: datetime.strptime(s, "%d.%m.%Y"),
            )
            combined_entries: list[dict] = []
            group_changed_any = force_render or (g in groups_with_real_changes)

            for d_str in sorted_d_strs:
                is_tmr = d_str == tomorrow_str
                d_intervals = g_days.get(d_str, [])
                d_changed = changed_intervals_by_group_date.get((g, d_str), [])
                combined_entries.append(
                    {
                        "date_str": d_str,
                        "intervals": d_intervals,
                        "updated_at": synced_stamp,
                        "is_tomorrow": is_tmr,
                        "changed_intervals": d_changed,
                    }
                )
                day_key = f"{g}|{d_str}"
                if not group_changed_any and card_file_ids.get(day_key):
                    continue
                try:
                    card_png = _render_simple_card_safe(
                        group=g,
                        date_str=d_str,
                        intervals=d_intervals,
                        updated_at=synced_stamp,
                        is_tomorrow=is_tmr,
                        changed_intervals=d_changed,
                    )
                    fid = upload_card_and_get_file_id(
                        chat_id=upload_chat_id,
                        image_bytes=card_png,
                        filename=f"card_{g.replace('.', '_')}_{d_str.replace('.', '_')}.png",
                        caption=f"Card {g} {d_str}",
                        delete_after=True,
                        rate_limit_state=rate_limit_state,
                    )
                    if fid == "RATE_LIMITED":
                        upload_rate_limited = True
                        add_log(
                            event_logs,
                            "upload_rate_limited",
                            scope="system",
                            level="WARN",
                            details=f"group={g}, date={d_str}, uploaded={uploaded_cards}",
                        )
                        break
                    if fid:
                        card_file_ids[day_key] = fid
                        card_file_ids[g] = fid
                        uploaded_cards += 1
                except Exception as e:
                    print(f"Не вдалося згенерувати/завантажити картку для групи {g} ({d_str}): {str(e)[:120]}")

            if upload_rate_limited:
                break

            both_key = f"{g}|both"
            if combined_entries and (group_changed_any or not card_file_ids.get(both_key)):
                try:
                    combined_png = _render_combined_card_safe(group=g, days_entries=combined_entries)
                    comb_fid = upload_card_and_get_file_id(
                        chat_id=upload_chat_id,
                        image_bytes=combined_png,
                        filename=f"card_{g.replace('.', '_')}_both.png",
                        caption=f"Card {g} combined",
                        delete_after=True,
                        rate_limit_state=rate_limit_state,
                    )
                    if comb_fid == "RATE_LIMITED":
                        upload_rate_limited = True
                        add_log(
                            event_logs,
                            "upload_rate_limited",
                            scope="system",
                            level="WARN",
                            details=f"group={g}, both, uploaded={uploaded_cards}",
                        )
                        break
                    if comb_fid:
                        card_file_ids[both_key] = comb_fid
                        uploaded_cards += 1
                except Exception as e:
                    print(f"Не вдалося згенерувати/завантажити об'єднану картку для групи {g}: {str(e)[:120]}")

        if not upload_rate_limited:
            force_all_dates = (
                None
                if (force_render or groups_with_real_changes)
                else {
                    d_str for d_str in ({today_str} | ({tomorrow_str} if any(tomorrow_str in v for v in new_state.values()) else set()))
                    if not card_file_ids.get(f"all|{d_str}")
                }
            )
            if force_all_dates is None or force_all_dates:
                uploaded_cards += _upload_all_groups_cards(
                    upload_chat_id=upload_chat_id,
                    state_map=new_state,
                    changed_intervals_by_group_date=changed_intervals_by_group_date,
                    card_file_ids=card_file_ids,
                    today_str=today_str,
                    tomorrow_str=tomorrow_str,
                    now_kyiv=now_kyiv,
                    force_dates=force_all_dates,
                    event_logs=event_logs,
                    rate_limit_state=rate_limit_state,
                )

    session_file_ids: dict[str, str] = {}
    blocked_chats: set[str] = set()
    sent_cards = 0

    if notifications_by_group:
        print(f"Є події для груп: {', '.join(notifications_by_group.keys())}")
        add_log(
            event_logs,
            "schedule_changed",
            scope="system",
            level="INFO",
            details=f"групи={','.join(sorted(notifications_by_group.keys()))}",
        )
        for chat_id, u_info in users.items():
            chat_id_str = str(chat_id)
            if chat_id_str in blocked_chats:
                continue
            if isinstance(u_info, dict) and u_info.get("blocked") is True:
                blocked_chats.add(chat_id_str)
                continue

            subscribed = u_info.get("groups", []) if isinstance(u_info, dict) else []
            changed_groups_for_user = [g for g in subscribed if g in notifications_by_group]

            if changed_groups_for_user:
                for g in changed_groups_for_user:
                    if chat_id_str in blocked_chats:
                        break
                    group_date = card_date_by_group.get(g, today_str)
                    is_tmr = group_date == tomorrow_str
                    group_intervals = new_state.get(g, {}).get(group_date, [])
                    group_changed = changed_intervals_by_group_date.get((g, group_date), [])
                    chg_hash = hashlib.sha256(",".join(sorted(group_changed)).encode("utf-8")).hexdigest()[:8]
                    cache_key = f"{g}:{'tmr' if is_tmr else 'tdy'}:{group_date}:{chg_hash}"
                    pre_fid = (
                        session_file_ids.get(cache_key)
                        if group_changed
                        else (
                            card_file_ids.get(f"{g}|{group_date}")
                            or card_file_ids.get(g)
                            or session_file_ids.get(cache_key)
                        )
                    )
                    fid, is_blocked = send_simple_group_card(
                        chat_id=chat_id_str,
                        group=g,
                        date_str=group_date,
                        intervals=group_intervals,
                        updated_at=synced_stamp,
                        is_tomorrow=is_tmr,
                        changed_intervals=group_changed,
                        caption=f"🖼️ Група {g} · дата {group_date} · станом на {synced_stamp}",
                        cached_file_id=pre_fid,
                    )
                    if is_blocked:
                        blocked_chats.add(chat_id_str)
                        add_log(
                            event_logs,
                            "user_blocked",
                            scope="user",
                            level="WARN",
                            user_id=chat_id_str,
                            details=f"403 при відправці групи={g}",
                        )
                        print(f"Користувач {chat_id_str} заблокував бота (403) — пропускаємо без повторів.")
                        break

                    if fid:
                        session_file_ids[cache_key] = fid
                        if not group_changed:
                            card_file_ids[f"{g}|{group_date}"] = fid
                            card_file_ids[g] = fid
                        sent_cards += 1
                        add_log(
                            event_logs,
                            "notify_sent",
                            scope="user",
                            level="INFO",
                            user_id=chat_id_str,
                            details=f"група={g}, дата={group_date}",
                        )
    else:
        if force_render:
            add_log(event_logs, "force_render_done", scope="system", level="INFO", details=f"cards={len(card_file_ids)}")
            print("Перерендер карток завершено (без пуш-розсилки).")
        else:
            add_log(event_logs, "hash_changed_no_group_diff", scope="system", level="INFO")
            print("Нових графіків або змін немає.")

    payload = {
        "schedules": schedules_for_kv,
        "last_state": new_state,
        "gpv_file_ids": {},
        "card_file_ids": card_file_ids,
        "page_hash": page_hash,
        "last_synced_at": synced_stamp,
        "logs": event_logs,
        "outage_stats": outage_stats,
        "force_schedules": bool(force_render),
    }
    if rate_limit_state["retry_until"] > time.time():
        payload["upload_retry_until"] = rate_limit_state["retry_until"]
    if blocked_chats:
        payload["blocked_users"] = sorted(blocked_chats)

    requests.post(
        f"{WORKER_URL}/sync",
        headers=headers,
        json=payload,
        timeout=15,
    ).raise_for_status()
    print(
        f"Дані успішно синхронізовано за {time.time() - t0:.1f} с. "
        f"(карток завантажено: {uploaded_cards}, пушів надіслано: {sent_cards})"
    )


if __name__ == "__main__":
    main()
