import io
import os
import time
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


class GroupSchedule(BaseModel):
    group: str = Field(description="Номер черги: 1.1, 1.2, 2.1, 2.2, 3.1, 3.2, 4.1, 4.2, 5.1, 5.2, 6.1, 6.2")
    fingerprint: str = Field(description="Короткий технічний зліпок графіка: дата + точні інтервали годин відключень")
    message: str = Field(description="Готове повідомлення українською мовою з HTML-розміткою (<b>, <i>) для відправки в Telegram")


class FullScheduleAnalysis(BaseModel):
    has_data: bool = Field(description="True, якщо вдалося знайти графіки відключень на сторінці")
    groups: list[GroupSchedule] = Field(description="Список усіх 12 підгруп від 1.1 до 6.2")


def scrape_loe_page():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1440, "height": 1800},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        )
        page = context.new_page()
        page.goto(LOE_URL, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(4000)

        page_text = page.inner_text("body")
        images = []
        img_elements = page.query_selector_all("img")
        for img in img_elements:
            box = img.bounding_box()
            if box and box["width"] > 350 and box["height"] > 200:
                png_bytes = img.screenshot()
                images.append(Image.open(io.BytesIO(png_bytes)))

        if not images:
            full_png = page.screenshot(full_page=True)
            images.append(Image.open(io.BytesIO(full_png)))

        browser.close()
        return page_text, images


def analyze_all_groups(text: str, images: list) -> FullScheduleAnalysis:
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = (
        "Ти — парсер графіків погодинних відключень електроенергії Львівобленерго (poweron.loe.lviv.ua). "
        "Проаналізуй текст зі сторінки та всі зображення графіків (таблиці черг). "
        "Витягни актуальний графік відключень окремо для кожної з 12 підгруп: 1.1, 1.2, 2.1, 2.2, 3.1, 3.2, 4.1, 4.2, 5.1, 5.2, 6.1, 6.2. "
        "Правила: 1) Врахуй усі дні на сторінці та час оновлення інформації. "
        "2) Поле fingerprint має містити лише сухі факти (дату оновлення та точні години відключень). "
        "3) Поле message має бути зрозумілим повідомленням українською мовою з HTML-розміткою (<b>, <code>), "
        "де вказано номер групи, час оновлення на сайті та чіткі години відключень."
    )
    contents: list = [prompt, f"Текст зі сторінки:\n{text[:15000]}"]
    contents.extend(images)

    models_to_try = ["gemini-2.5-flash", "gemini-3.8-flash"]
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
                return FullScheduleAnalysis.model_validate_json(response.text)
            except Exception as e:
                last_error = e
                print(f"Модель {model_name} (спроба {attempt + 1}) тимчасово недоступна: {e}")
                time.sleep(3)

    raise RuntimeError(f"Усі моделі Gemini тимчасово перевантажені: {last_error}")


def send_telegram_message(chat_id: str, text: str):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    requests.post(url, json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"}, timeout=15)


def main():
    print("1. Отримуємо дані з сайту Львівобленерго...")
    text, images = scrape_loe_page()
    analysis = analyze_all_groups(text, images)

    if not analysis.has_data or not analysis.groups:
        print("Не вдалося отримати дані графіків зі сторінки.")
        return

    headers = {"Authorization": f"Bearer {SYNC_SECRET}"}
    sync_resp = requests.get(f"{WORKER_URL}/sync", headers=headers, timeout=15)
    sync_resp.raise_for_status()
    sync_data = sync_resp.json()

    users = sync_data.get("users", {})
    last_state = sync_data.get("last_state", {})

    current_groups_map = {item.group: item for item in analysis.groups}
    schedules_for_kv = {g: item.message for g, item in current_groups_map.items()}
    new_state = {}
    changed_groups = []

    for group_id, item in current_groups_map.items():
        new_state[group_id] = item.fingerprint
        if last_state.get(group_id) != item.fingerprint:
            changed_groups.append(group_id)

    if changed_groups:
        print(f"Оновилися групи: {', '.join(changed_groups)}")
        for chat_id, u_info in users.items():
            subscribed = u_info.get("groups", [])
            to_notify = [g for g in subscribed if g in changed_groups]
            if to_notify:
                header = "⚡ <b>Оновлення графіка відключень!</b>\n\n"
                body = "\n\n━━━━━━━━━━━━━━\n\n".join(
                    current_groups_map[g].message for g in to_notify
                )
                send_telegram_message(chat_id, header + body)
    else:
        print("Змін у графіках немає.")

    requests.post(
        f"{WORKER_URL}/sync",
        headers=headers,
        json={"schedules": schedules_for_kv, "last_state": new_state},
        timeout=15,
    ).raise_for_status()
    print("Дані успішно синхронізовано з Cloudflare.")


if __name__ == "__main__":
    main()
