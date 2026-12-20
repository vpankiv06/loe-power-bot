import hashlib
import io
import os
import re
import time
from datetime import datetime, timedelta
from urllib.parse import urljoin
from zoneinfo import ZoneInfo
import requests
from PIL import Image
from pydantic import BaseModel, Field
from playwright.sync_api import sync_playwright
from google import genai
from google.genai import types

from simple_card import render_combined_group_card, render_simple_group_card

try:
    from simple_card import render_all_groups_card
except ImportError:
    render_all_groups_card = None

LOE_URL = "https://poweron.loe.lviv.ua/"
TELEGRAM_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
WORKER_URL = os.environ["WORKER_URL"].rstrip("/")
SYNC_SECRET = os.environ["SYNC_SECRET"]
GPV_UPLOAD_CHAT_ID = os.environ.get("GPV_UPLOAD_CHAT_ID", "").strip()
KYIV_TZ = ZoneInfo("Europe/Kyiv")
MAX_LOG_ENTRIES = 100


class LogEntry(BaseModel):
    ts: str
    scope: str  # "system" | "user"
    level: str  # "INFO" | "WARN" | "ERROR"
    event: str
    user_id: str | None = None
    details: str = ""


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
    """
    Зберігає тривалість відключень у хвилинах по місяцю (YYYY-MM), даті (ДД.ММ.РРРР) і групі.
    Значення за конкретну дату перезаписується актуальним станом дня,
    щоб часті зміни графіка протягом доби не задвоювали години.
    """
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


def extract_time_only(raw_updated: str) -> str:
    cleaned = raw_updated.strip()
    if not cleaned:
        return ""
    m = re.search(r"(\d{1,2}:\d{2})", cleaned)
    if m:
        return m.group(1)
    return re.sub(r"^(?:останнє оновлення графіку\s+)?станом на\s+", "", cleaned, flags=re.I).strip()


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


def _is_gpv_schedule_url(src: str) -> bool:
    low = src.lower()
    if "_gpv" not in low:
        return False
    if "_banner" in low or "banner" in low or "kopiyka" in low:
        return False
    if "_gpv-mobile" in low or "-mobile" in low or "_mobile" in low:
        return False
    return True


def _scrape_once() -> tuple[str, list[Image.Image], str, list[bytes]]:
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
        hasher = hashlib.sha256()
        hasher.update(page_text.encode("utf-8"))

        images = []
        raw_gpv_bytes_list: list[bytes] = []
        img_elements = page.query_selector_all("img")
        for img in img_elements:
            src = (img.get_attribute("src") or "").strip()
            box = img.bounding_box()
            if box and box["width"] > 350 and box["height"] > 200:
                png_bytes = img.screenshot()
                hasher.update(png_bytes)
                images.append(Image.open(io.BytesIO(png_bytes)))

            if _is_gpv_schedule_url(src):
                full_src = urljoin(LOE_URL, src)
                try:
                    r = requests.get(full_src, timeout=20)
                    if r.ok and r.content:
                        with Image.open(io.BytesIO(r.content)) as im:
                            w, h = im.size
                        if w >= 600 and h >= 400:
                            raw_gpv_bytes_list.append(r.content)
                            print(f"Знайдено GPV [{len(raw_gpv_bytes_list)}]: {full_src} ({w}x{h})")
                except Exception as e:
                    print(f"Не вдалося викачати GPV зображення {full_src}: {str(e)[:120]}")

        if not images:
            full_png = page.screenshot(full_page=True)
            hasher.update(full_png)
            images.append(Image.open(io.BytesIO(full_png)))

        browser.close()
        return page_text, images, hasher.hexdigest(), raw_gpv_bytes_list


def scrape_loe_page(retries: int = 2) -> tuple[str, list[Image.Image], str, list[bytes]]:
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


def get_candidate_models(client: genai.Client) -> list[str]:
    preferred = [
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-3-flash-preview",
    ]
    blocked_tokens = (
        "image", "imagen", "audio", "tts", "embedding", "veo", "lyria",
        "robotics", "computer-use", "gemma", "omni", "2.0", "1.5",
    )
    candidates = list(preferred)
    try:
        for m in client.models.list():
            name = (m.name or "").replace("models/", "")
            actions = getattr(m, "supported_actions", []) or []
            low = name.lower()
            if (
                name.startswith("gemini-")
                and "flash" in low
                and not any(tok in low for tok in blocked_tokens)
                and (not actions or "generateContent" in actions)
                and name not in candidates
            ):
                candidates.append(name)
    except Exception:
        pass
    return candidates


def analyze_all_groups(text: str, images: list) -> FullScheduleAnalysis:
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = (
        "Ти — парсер графіків погодинних відключень електроенергії Львівобленерго (poweron.loe.lviv.ua). "
        "На сторінці може бути один графік (на сьогодні) або два графіки одночасно (на сьогодні та на завтра). "
        "Проаналізуй увесь текст зі сторінки та всі зображення графіків. "
        "Для кожної з 12 підгруп (1.1, 1.2, 2.1, 2.2, 3.1, 3.2, 4.1, 4.2, 5.1, 5.2, 6.1, 6.2) "
        "витягни окремий запис у список `days` для КОЖНОЇ дати, представленої на сторінці. "
        "Правила: "
        "1) Дата `date` суворо у форматі ДД.ММ.РРРР (наприклад, '28.11.2026'). "
        "2) У `updated_at` запиши час оновлення саме цього графіка (наприклад, '19:03'). "
        "3) У `outages` запиши часові інтервали відключень у форматі 'ГГ:ХХ – ГГ:ХХ', відсортовані за часом."
    )
    contents: list = [prompt, f"Текст зі сторінки:\n{text[:15000]}"]
    contents.extend(images)

    models_to_try = get_candidate_models(client)
    last_error = None

    for model_name in models_to_try:
        for attempt in range(2):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=FullScheduleAnalysis,
                        temperature=0.1,
                    ),
                )
                print(f"Успішно розпізнано через {model_name}")
                return FullScheduleAnalysis.model_validate_json(response.text)
            except Exception as e:
                last_error = e
                err_str = str(e)
                print(f"Модель {model_name} (спроба {attempt + 1}) помилка: {err_str[:140]}")
                if (
                    "404" in err_str
                    or "NOT_FOUND" in err_str
                    or "429" in err_str
                    or "RESOURCE_EXHAUSTED" in err_str
                ):
                    break
                time.sleep(3)

    raise RuntimeError(f"Усі моделі Gemini тимчасово недоступні: {last_error}")


def upload_full_gpv_and_get_file_id(
    chat_id: str,
    image_bytes: bytes,
    filename: str,
    caption: str = "",
    delete_after: bool = True,
) -> str | None:
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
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
        if not resp.ok or not resp.json().get("ok"):
            print(f"Не вдалося завантажити фото для file_id у {chat_id}: {resp.text[:160]}")
            return None

        result = resp.json().get("result", {})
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

        return file_id
    except Exception as e:
        print(f"Виняток при отриманні file_id для фото: {str(e)[:160]}")
        return None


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
) -> str | None:
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
    try:
        if cached_file_id:
            payload = {"chat_id": str(chat_id), "photo": cached_file_id}
            if caption:
                payload["caption"] = caption[:1024]
                payload["parse_mode"] = "HTML"
            resp = requests.post(url, data=payload, timeout=20)
            if resp.ok and resp.json().get("ok"):
                return cached_file_id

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
        if not resp.ok:
            print(f"Помилка sendPhoto для {chat_id} (група {group}): HTTP {resp.status_code} {resp.text[:160]}")
            return cached_file_id

        res = resp.json()
        if not res.get("ok"):
            print(f"Telegram API відхилив фото для {chat_id}: {res}")
            return cached_file_id

        photos = res.get("result", {}).get("photo", [])
        return photos[-1].get("file_id") if photos else cached_file_id
    except Exception as e:
        print(f"Виняток при надсиланні спрощеної картки для {chat_id} (група {group}): {str(e)[:160]}")
        return cached_file_id


def _upload_all_groups_cards(
    upload_chat_id: str,
    state_map: dict[str, dict[str, list[str]]],
    changed_intervals_by_group_date: dict[tuple[str, str], list[str]],
    card_file_ids: dict[str, str],
    today_str: str,
    tomorrow_str: str,
    synced_stamp: str,
    force_dates: set[str] | None = None,
    event_logs: list[dict] | None = None,
) -> None:
    if render_all_groups_card is None or not upload_chat_id or not state_map:
        if event_logs is not None:
            add_log(
                event_logs,
                "all_card_skip",
                scope="system",
                level="WARN",
                details=f"renderer={render_all_groups_card is not None}, chat={bool(upload_chat_id)}, state={bool(state_map)}",
            )
        return

    sorted_groups = sorted(
        state_map.keys(),
        key=lambda s: tuple(int(p) for p in s.split(".") if p.isdigit()),
    )
    dates_for_all = [today_str]
    if any(tomorrow_str in (state_map.get(g) or {}) for g in sorted_groups):
        dates_for_all.append(tomorrow_str)

    for d_str in dates_for_all:
        if force_dates is not None and d_str not in force_dates:
            continue
        all_groups_payload = []
        for g in sorted_groups:
            g_days = state_map.get(g) or {}
            if d_str not in g_days:
                continue
            all_groups_payload.append(
                {
                    "group": g,
                    "intervals": g_days.get(d_str, []),
                    "changed_intervals": changed_intervals_by_group_date.get((g, d_str), []),
                }
            )
        if not all_groups_payload:
            continue
        try:
            all_png = render_all_groups_card(
                groups_data=all_groups_payload,
                date_str=d_str,
                updated_at=synced_stamp,
            )
            all_fid = upload_full_gpv_and_get_file_id(
                chat_id=upload_chat_id,
                image_bytes=all_png,
                filename=f"card_all_{d_str.replace('.', '_')}.png",
                caption=f"Card ALL {d_str}",
                delete_after=True,
            )
            if all_fid:
                card_file_ids[f"all|{d_str}"] = all_fid
                print(f"Завантажено загальну картку all|{d_str}")
            elif event_logs is not None:
                add_log(event_logs, "all_card_upload_fail", scope="system", level="ERROR", details=f"date={d_str}")
        except Exception as e:
            err = str(e)[:120]
            print(f"Не вдалося згенерувати/завантажити загальну картку ({d_str}): {err}")
            if event_logs is not None:
                add_log(event_logs, "all_card_render_fail", scope="system", level="ERROR", details=f"date={d_str}, err={err}")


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

    raw_last_state = sync_data.get("last_state", {})
    raw_outage_stats = sync_data.get("outage_stats", {})
    raw_card_file_ids = sync_data.get("card_file_ids", {})

    users = sync_data.get("users", {})
    upload_chat_id = GPV_UPLOAD_CHAT_ID or (next(iter(users.keys()), ""))

    state_for_stats: dict[str, dict[str, list[str]]] = {}
    if isinstance(raw_last_state, dict):
        for g, val in raw_last_state.items():
            if isinstance(val, dict):
                state_for_stats[g] = {
                    d_str: ivs for d_str, ivs in val.items() if isinstance(ivs, list)
                }

    outage_stats = update_outage_stats(raw_outage_stats, state_for_stats, today_date)

    try:
        text, images, page_hash, raw_gpv_bytes_list = scrape_loe_page()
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
    if prev_hash and prev_hash == page_hash:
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
                synced_stamp=synced_stamp,
                force_dates=missing_all_dates,
                event_logs=event_logs,
            )
            add_log(event_logs, "backfill_all_cards", scope="system", level="INFO", details=f"dates={','.join(sorted(missing_all_dates))}")
            requests.post(
                f"{WORKER_URL}/sync",
                headers=headers,
                json={
                    "card_file_ids": updated_card_ids,
                    "last_synced_at": synced_stamp,
                    "logs": event_logs,
                    "outage_stats": outage_stats,
                },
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

    raw_gpv_file_ids = sync_data.get("gpv_file_ids", {})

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

    gpv_file_ids: dict[str, str] = {}
    if isinstance(raw_gpv_file_ids, dict):
        for d_str, fid in raw_gpv_file_ids.items():
            try:
                if datetime.strptime(d_str, "%d.%m.%Y").date() >= today_date and isinstance(fid, str) and fid:
                    gpv_file_ids[d_str] = fid
            except ValueError:
                pass

    present_dates: list[str] = []
    for item in analysis.groups:
        for d in item.days:
            try:
                parsed_d = datetime.strptime(d.date, "%d.%m.%Y").date()
                if parsed_d >= today_date and d.date not in present_dates:
                    present_dates.append(d.date)
            except ValueError:
                continue
    present_dates.sort(key=lambda s: datetime.strptime(s, "%d.%m.%Y"))

    if upload_chat_id and raw_gpv_bytes_list and present_dates:
        date_to_bytes: dict[str, bytes] = {}
        if len(present_dates) == 1:
            date_to_bytes[present_dates[0]] = raw_gpv_bytes_list[-1]
        else:
            date_to_bytes[present_dates[0]] = raw_gpv_bytes_list[0]
            date_to_bytes[present_dates[-1]] = raw_gpv_bytes_list[-1]

        for d_str, img_bytes in date_to_bytes.items():
            fid = upload_full_gpv_and_get_file_id(
                chat_id=upload_chat_id,
                image_bytes=img_bytes,
                filename=f"gpv_{d_str.replace('.', '_')}.png",
                caption=f"GPV {d_str}",
                delete_after=True,
            )
            if fid:
                gpv_file_ids[d_str] = fid

    schedules_for_kv: dict[str, str] = {}
    new_state: dict[str, dict[str, list[str]]] = {}
    notifications_by_group: dict[str, list[str]] = {}
    card_date_by_group: dict[str, str] = {}
    card_updated_by_group: dict[str, str] = {}
    card_updated_by_group_date: dict[tuple[str, str], str] = {}
    changed_intervals_by_group_date: dict[tuple[str, str], list[str]] = {}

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
        card_updated_by_group[g] = synced_stamp

        for d in sorted_valid_days:
            card_updated_by_group_date[(g, d.date)] = synced_stamp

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

        if group_events:
            live_line = format_live_status(g, curr_group_days, now_kyiv)
            joined_events = "\n\n━━━━━━━━━━━━━━\n\n".join(group_events)
            notifications_by_group[g] = [f"{joined_events}\n\n━━━━━━━━━━━━━━\n\n{live_line}"]

    outage_stats = update_outage_stats(outage_stats, new_state, today_date)

    card_file_ids: dict[str, str] = {}
    if isinstance(raw_card_file_ids, dict):
        for k, v in raw_card_file_ids.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                card_file_ids[k] = v.strip()

    if upload_chat_id:
        for g in sorted(new_state.keys()):
            g_days = new_state.get(g, {})
            if not isinstance(g_days, dict) or not g_days:
                continue

            sorted_d_strs = sorted(
                g_days.keys(),
                key=lambda s: datetime.strptime(s, "%d.%m.%Y"),
            )
            combined_entries: list[dict] = []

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
                try:
                    card_png = _render_simple_card_safe(
                        group=g,
                        date_str=d_str,
                        intervals=d_intervals,
                        updated_at=synced_stamp,
                        is_tomorrow=is_tmr,
                        changed_intervals=d_changed,
                    )
                    fid = upload_full_gpv_and_get_file_id(
                        chat_id=upload_chat_id,
                        image_bytes=card_png,
                        filename=f"card_{g.replace('.', '_')}_{d_str.replace('.', '_')}.png",
                        caption=f"Card {g} {d_str}",
                        delete_after=True,
                    )
                    if fid:
                        card_file_ids[f"{g}|{d_str}"] = fid
                        card_file_ids[g] = fid
                except Exception as e:
                    print(f"Не вдалося згенерувати/завантажити картку для групи {g} ({d_str}): {str(e)[:120]}")

            if combined_entries:
                try:
                    combined_png = _render_combined_card_safe(group=g, days_entries=combined_entries)
                    comb_fid = upload_full_gpv_and_get_file_id(
                        chat_id=upload_chat_id,
                        image_bytes=combined_png,
                        filename=f"card_{g.replace('.', '_')}_both.png",
                        caption=f"Card {g} combined",
                        delete_after=True,
                    )
                    if comb_fid:
                        card_file_ids[f"{g}|both"] = comb_fid
                except Exception as e:
                    print(f"Не вдалося згенерувати/завантажити об'єднану картку для групи {g}: {str(e)[:120]}")

        _upload_all_groups_cards(
            upload_chat_id=upload_chat_id,
            state_map=new_state,
            changed_intervals_by_group_date=changed_intervals_by_group_date,
            card_file_ids=card_file_ids,
            today_str=today_str,
            tomorrow_str=tomorrow_str,
            synced_stamp=synced_stamp,
            force_dates=None,
            event_logs=event_logs,
        )

    session_file_ids: dict[str, str] = {}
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
            subscribed = u_info.get("groups", [])
            changed_groups_for_user = [g for g in subscribed if g in notifications_by_group]

            if changed_groups_for_user:
                for g in changed_groups_for_user:
                    group_date = card_date_by_group.get(g, today_str)
                    is_tmr = group_date == tomorrow_str
                    group_intervals = new_state.get(g, {}).get(group_date, [])
                    group_upd = synced_stamp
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
                    fid = send_simple_group_card(
                        chat_id=chat_id,
                        group=g,
                        date_str=group_date,
                        intervals=group_intervals,
                        updated_at=group_upd,
                        is_tomorrow=is_tmr,
                        changed_intervals=group_changed,
                        caption=f"🖼️ Група {g} · дата {group_date} · станом на {synced_stamp}",
                        cached_file_id=pre_fid,
                    )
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
                        user_id=str(chat_id),
                        details=f"група={g}, дата={group_date}",
                    )
    else:
        add_log(event_logs, "hash_changed_no_group_diff", scope="system", level="INFO")
        print("Нових графіків або змін немає.")

    requests.post(
        f"{WORKER_URL}/sync",
        headers=headers,
        json={
            "schedules": schedules_for_kv,
            "last_state": new_state,
            "gpv_file_ids": gpv_file_ids,
            "card_file_ids": card_file_ids,
            "page_hash": page_hash,
            "last_synced_at": synced_stamp,
            "logs": event_logs,
            "outage_stats": outage_stats,
        },
        timeout=15,
    ).raise_for_status()
    print(f"Дані успішно синхронізовано за {time.time() - t0:.1f} с. (карток надіслано: {sent_cards})")


if __name__ == "__main__":
    main()
