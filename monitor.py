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

LOE_URL = "https://poweron.loe.lviv.ua/"
TELEGRAM_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
WORKER_URL = os.environ["WORKER_URL"].rstrip("/")
SYNC_SECRET = os.environ["SYNC_SECRET"]
KYIV_TZ = ZoneInfo("Europe/Kyiv")


class DayOutages(BaseModel):
    date: str = Field(description="Дата графіка у форматі ДД.ММ.РРРР, наприклад '28.11.2026'")
    updated_at: str = Field(description="Час оновлення на сайті для цього графіка, наприклад 'станом на 19:03', або порожній рядок")
    outages: list[str] = Field(description="Список інтервалів відключень у форматі '11:00 – 15:30'. Якщо відключень немає — []")


class GroupSchedule(BaseModel):
    group: str = Field(description="Номер черги: 1.1, 1.2, 2.1, 2.2, 3.1, 3.2, 4.1, 4.2, 5.1, 5.2, 6.1, 6.2")
    days: list[DayOutages] = Field(description="Усі дні на сторінці для цієї черги (сьогодні та, якщо вже опубліковано, завтра)")


class FullScheduleAnalysis(BaseModel):
    has_data: bool = Field(description="True, якщо вдалося знайти графіки відключень на сторінці")
    groups: list[GroupSchedule] = Field(description="Список усіх 12 підгруп від 1.1 до 6.2")


def calc_total_outage_duration(outages: list[str]) -> str:
    total_mins = 0
    for iv in outages:
        m = re.match(r"(\d{1,2}):(\d{2})\s*[–\-—]\s*(\d{1,2}):(\d{2})", iv.strip())
        if m:
            start = int(m.group(1)) * 60 + int(m.group(2))
            end = int(m.group(3)) * 60 + int(m.group(4))
            if end == 0 and start > 0:
                end = 1440
            if end > start:
                total_mins += end - start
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
        return "відключень не заплановано"
    return ", ".join(f"<code>{x}</code>" for x in outages)


def format_day_block(day: DayOutages, label: str = "") -> str:
    prefix = f" ({label})" if label else ""
    upd = f" <i>({day.updated_at})</i>" if day.updated_at else ""
    lines = [f"📅 <b>{day.date}{prefix}</b>{upd}"]
    if day.outages:
        for interval in day.outages:
            lines.append(f"  • <code>{interval}</code>")
        total_str = calc_total_outage_duration(day.outages)
        if total_str:
            lines.append(f"  ⏱ <i>Всього без світла: {total_str}</i>")
    else:
        lines.append("  ✅ Відключень не заплановано")
    return "\n".join(lines)


def format_full_group_message(group: str, days: list[DayOutages], today_str: str, tomorrow_str: str) -> str:
    sorted_days = sorted(days, key=lambda d: datetime.strptime(d.date, "%d.%m.%Y"))
    lines = [f"💡 <b>Графік відключень: група {group}</b>", ""]
    blocks = []
    for d in sorted_days:
        label = ""
        if d.date == today_str:
            label = "сьогодні"
        elif d.date == tomorrow_str:
            label = "завтра"
        blocks.append(format_day_block(d, label))
    lines.append("\n\n".join(blocks))
    return "\n".join(lines)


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
        hasher = hashlib.sha256()
        hasher.update(page_text.encode("utf-8"))

        images = []
        img_elements = page.query_selector_all("img")
        for img in img_elements:
            box = img.bounding_box()
            if box and box["width"] > 350 and box["height"] > 200:
                png_bytes = img.screenshot()
                hasher.update(png_bytes)
                images.append(Image.open(io.BytesIO(png_bytes)))

        if not images:
            full_png = page.screenshot(full_page=True)
            hasher.update(full_png)
            images.append(Image.open(io.BytesIO(full_png)))

        browser.close()
        return page_text, images, hasher.hexdigest()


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


def get_candidate_models(client: genai.Client) -> list[str]:
    candidates = ["gemini-2.5-flash", "gemini-2.0-flash"]
    try:
        for m in client.models.list():
            name = (m.name or "").replace("models/", "")
            actions = getattr(m, "supported_actions", []) or []
            if (
                name.startswith("gemini-")
                and "flash" in name
                and "embedding" not in name
                and "imagen" not in name
                and "tts" not in name
                and "audio" not in name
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
        "2) У `updated_at` запиши час оновлення саме цього графіка (наприклад, 'станом на 19:03'). "
        "3) У `outages` запиши часові інтервали відключень у форматі 'ГГ:ХХ – ГГ:ХХ', відсортовані за часом."
    )
    contents: list = [prompt, f"Текст зі сторінки:\n{text[:15000]}"]
    contents.extend(images)

    models_to_try = get_candidate_models(client)
    last_error = None

    for model_name in models_to_try:
        retries = 2 if model_name == "gemini-2.5-flash" else 1
        for attempt in range(retries):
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
                if "404" in err_str or "NOT_FOUND" in err_str:
                    break
                time.sleep(2)

    raise RuntimeError(f"Усі моделі Gemini тимчасово недоступні: {last_error}")


def send_telegram_message(chat_id: str, text: str) -> bool:
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    try:
        resp = requests.post(
            url,
            json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
            timeout=15,
        )
        if not resp.ok:
            print(f"Помилка Telegram для {chat_id}: HTTP {resp.status_code} {resp.text[:160]}")
            return False
        data = resp.json()
        if not data.get("ok"):
            print(f"Telegram API відхилив повідомлення для {chat_id}: {data}")
            return False
        return True
    except Exception as e:
        print(f"Виняток при надсиланні в Telegram для {chat_id}: {str(e)[:160]}")
        return False


def main():
    t0 = time.time()
    print("1. Швидка перевірка сторінки Львівобленерго...")
    text, images, page_hash = scrape_loe_page()

    headers = {"Authorization": f"Bearer {SYNC_SECRET}"}
    sync_resp = requests.get(f"{WORKER_URL}/sync", headers=headers, timeout=15)
    sync_resp.raise_for_status()
    sync_data = sync_resp.json()

    now_kyiv = datetime.now(KYIV_TZ)
    synced_stamp = now_kyiv.strftime("%d.%m.%Y %H:%M")

    prev_hash = sync_data.get("page_hash", "")
    if prev_hash and prev_hash == page_hash:
        requests.post(
            f"{WORKER_URL}/sync",
            headers=headers,
            json={"last_synced_at": synced_stamp},
            timeout=15,
        ).raise_for_status()
        print(f"Сторінка не змінилася (хеш збігається). Завершено за {time.time() - t0:.1f} с.")
        return

    print("2. Виявлено зміни на сторінці! Розпізнаємо графіки...")
    analysis = analyze_all_groups(text, images)

    if not analysis.has_data or not analysis.groups:
        print("Не вдалося отримати дані графіків зі сторінки.")
        return

    today_date = now_kyiv.date()
    today_str = today_date.strftime("%d.%m.%Y")
    tomorrow_str = (today_date + timedelta(days=1)).strftime("%d.%m.%Y")

    users = sync_data.get("users", {})
    raw_last_state = sync_data.get("last_state", {})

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

        schedules_for_kv[g] = format_full_group_message(g, valid_days, today_str, tomorrow_str)

        prev_group_days = last_state.get(g, {})
        curr_group_days = dict(prev_group_days)
        group_events = []

        for d in sorted(valid_days, key=lambda x: datetime.strptime(x.date, "%d.%m.%Y")):
            curr_intervals = [x.strip() for x in d.outages]
            curr_group_days[d.date] = curr_intervals

            day_tag = ""
            if d.date == today_str:
                day_tag = " (сьогодні)"
            elif d.date == tomorrow_str:
                day_tag = " (завтра)"

            if d.date not in prev_group_days:
                title = (
                    f"📅 <b>З'явився графік на завтра ({d.date}) — група {g}</b>"
                    if d.date == tomorrow_str
                    else f"📅 <b>Опубліковано графік на {d.date}{day_tag} — група {g}</b>"
                )
                upd = f"\n<i>({d.updated_at})</i>" if d.updated_at else ""
                group_events.append(
                    f"{title}{upd}\n⚡ <b>Відключення:</b> {format_intervals_inline(curr_intervals)}"
                )
            elif prev_group_days[d.date] != curr_intervals:
                old_intervals = prev_group_days[d.date]
                upd = f" <i>({d.updated_at})</i>" if d.updated_at else ""
                group_events.append(
                    f"🔄 <b>Зміна графіка відключень у групі {g} на {d.date}{day_tag}</b>{upd}\n\n"
                    f"❌ <b>Було:</b> {format_intervals_inline(old_intervals)}\n"
                    f"✅ <b>Стало:</b> {format_intervals_inline(curr_intervals)}"
                )

        new_state[g] = curr_group_days
        if group_events:
            notifications_by_group[g] = group_events

    if notifications_by_group:
        print(f"Є події для груп: {', '.join(notifications_by_group.keys())}")
        for chat_id, u_info in users.items():
            subscribed = u_info.get("groups", [])
            user_messages = []
            for g in subscribed:
                if g in notifications_by_group:
                    user_messages.extend(notifications_by_group[g])
            if user_messages:
                send_telegram_message(chat_id, "\n\n━━━━━━━━━━━━━━\n\n".join(user_messages))
    else:
        print("Нових графіків або змін немає.")

    requests.post(
        f"{WORKER_URL}/sync",
        headers=headers,
        json={
            "schedules": schedules_for_kv,
            "last_state": new_state,
            "page_hash": page_hash,
            "last_synced_at": synced_stamp,
        },
        timeout=15,
    ).raise_for_status()
    print(f"Дані успішно синхронізовано за {time.time() - t0:.1f} с.")


if __name__ == "__main__":
    main()
