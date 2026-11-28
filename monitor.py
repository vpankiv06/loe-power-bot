import json
import os
from io import BytesIO
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from google import genai
from google.genai import types
from PIL import Image
from playwright.sync_api import sync_playwright
from pydantic import BaseModel, Field

load_dotenv()

URL = "https://poweron.loe.lviv.ua/"
STATE_FILE = "last_state.json"
SUBSCRIBERS_FILE = "subscribers.json"

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")

GROUPS = ["1.1", "1.2", "2.1", "2.2", "3.1", "3.2", "4.1", "4.2", "5.1", "5.2", "6.1", "6.2"]


class GroupSchedule(BaseModel):
    group: str = Field(description="Номер групи, наприклад 1.1 або 2.2")
    fingerprint: str = Field(
        description="Стислий технічний рядок лише з годинами відключень для цієї групи на всі вказані дні"
    )
    message: str = Field(
        description="Готове лаконічне повідомлення українською з HTML-тегами (<b>, <code>) про відключення саме для цієї групи"
    )


class FullScheduleAnalysis(BaseModel):
    has_data: bool = Field(description="Чи знайдено дані про графіки на сторінці")
    updated_at: str = Field(description="Дата та час оновлення на сайті")
    schedules: list[GroupSchedule] = Field(
        description="Список графіків для всіх 12 груп (від 1.1 до 6.2)"
    )


def load_json(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_json(path: str, data: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def get_keyboard(selected_groups: list[str]) -> dict:
    """Формує клавіатуру з кнопками 1.1 - 6.2, позначаючи обрані галочкою."""
    rows = []
    for i in range(0, len(GROUPS), 4):
        row = []
        for g in GROUPS[i : i + 4]:
            label = f"✅ {g}" if g in selected_groups else g
            row.append({"text": label})
        rows.append(row)
    rows.append([{"text": "📋 Мій актуальний графік"}, {"text": "❌ Вимкнути сповіщення"}])
    return {"keyboard": rows, "resize_keyboard": True}


def tg_request(method: str, payload: dict) -> dict:
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}"
    resp = requests.post(url, json=payload, timeout=20)
    resp.raise_for_status()
    return resp.json()


def send_message(chat_id: str, text: str, selected_groups: list[str]) -> None:
    tg_request(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": get_keyboard(selected_groups),
        },
    )


def fetch_page_content(url: str) -> tuple[str, list[Image.Image]]:
    images: list[Image.Image] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 1600},
        )
        page = context.new_page()
        page.goto(url, wait_until="networkidle", timeout=45000)
        page.wait_for_timeout(3000)

        html = page.content()
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        visible_text = "\n".join(
            line.strip() for line in soup.get_text(separator="\n").splitlines() if line.strip()
        )

        img_urls = set()
        for img in soup.find_all("img"):
            src = img.get("src")
            if not src or src.startswith("data:image/svg"):
                continue
            full_url = urljoin(url, src)
            if any(skip in full_url.lower() for skip in ["logo", "icon", "favicon"]):
                continue
            img_urls.add(full_url)

        for img_url in list(img_urls)[:4]:
            try:
                resp = requests.get(img_url, timeout=15)
                if resp.status_code == 200:
                    pil_img = Image.open(BytesIO(resp.content))
                    if pil_img.width >= 300 and pil_img.height >= 200:
                        images.append(pil_img)
            except Exception as e:
                print(f"Помилка завантаження зображення {img_url}: {e}")

        browser.close()
    return visible_text, images


def analyze_all_groups(text: str, images: list[Image.Image]) -> FullScheduleAnalysis:
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
Ти — аналізатор графіків відключення світла ПрАТ «Львівобленерго».
Проаналізуй текст та зображення зі сторінки poweron.loe.lviv.ua і витягни актуальний графік для КОЖНОЇ з 12 груп: {', '.join(GROUPS)}.

Правила:
1. Врахуй усі дні, які є на сторінці (наприклад, сьогодні та завтра) і час оновлення інформації.
2. Поле `fingerprint` для кожної групи має містити лише сухі факти (дату оновлення та точні години відключень), без зайвого тексту — воно використовується для перевірки, чи змінився графік.
3. Поле `message` для кожної групи має бути зрозумілим повідомленням українською мовою з HTML-розміткою (<b>, <code>), де вказано номер групи, час оновлення на сайті та години, коли не буде світла.
"""
    contents: list = [prompt, f"Текст зі сторінки:\n{text[:15000]}"]
    contents.extend(images)

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=contents,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=FullScheduleAnalysis,
            temperature=0.1,
        ),
    )
    return FullScheduleAnalysis.model_validate_json(response.text)


def process_telegram_updates(sub_data: dict, current_groups_map: dict) -> dict:
    """Обробляє натискання кнопок користувачами в Telegram."""
    last_update_id = sub_data.get("last_update_id", 0)
    users: dict = sub_data.get("users", {})

    resp = tg_request("getUpdates", {"offset": last_update_id + 1, "timeout": 5})
    updates = resp.get("result", [])

    for upd in updates:
        last_update_id = max(last_update_id, upd["update_id"])
        msg = upd.get("message")
        if not msg or "text" not in msg:
            continue

        chat_id = str(msg["chat"]["id"])
        text = msg["text"].strip()
        user_groups: list[str] = users.get(chat_id, [])

        # Очищаємо текст кнопки від галочки ✅
        clean_text = text.replace("✅ ", "").strip()

        if text == "/start":
            send_message(
                chat_id,
                "⚡ <b>Моніторинг графіків Львівобленерго</b>\n\n"
                "Оберіть свою групу (чергу) на клавіатурі нижче. Можна обрати кілька груп.\n"
                "<i>Сповіщення надходитимуть автоматично при кожному оновленні на сайті.</i>",
                user_groups,
            )
        elif clean_text in GROUPS:
            if clean_text in user_groups:
                user_groups.remove(clean_text)
                users[chat_id] = user_groups
                send_message(chat_id, f"🔕 Групу <b>{clean_text}</b> видалено зі сповіщень.", user_groups)
            else:
                user_groups.append(clean_text)
                user_groups.sort()
                users[chat_id] = user_groups
                reply = f"🔔 Ви підписалися на групу <b>{clean_text}</b>!\n\n"
                if clean_text in current_groups_map:
                    reply += current_groups_map[clean_text]["message"]
                send_message(chat_id, reply, user_groups)
        elif text == "📋 Мій актуальний графік":
            if not user_groups:
                send_message(chat_id, "Спочатку оберіть хоча б одну групу на кнопках нижче.", user_groups)
            else:
                parts = [
                    current_groups_map[g]["message"]
                    for g in user_groups
                    if g in current_groups_map
                ]
                reply = "\n\n━━━━━━━━━━\n\n".join(parts) if parts else "Дані тимчасово недоступні."
                send_message(chat_id, reply, user_groups)
        elif text == "❌ Вимкнути сповіщення":
            users[chat_id] = []
            send_message(chat_id, "Сповіщення вимкнено. Щоб увімкнути знову — натисніть номер групи.", [])

    return {"last_update_id": last_update_id, "users": users}


def main() -> None:
    if not GEMINI_API_KEY or not TELEGRAM_BOT_TOKEN:
        raise ValueError("Не задано GEMINI_API_KEY або TELEGRAM_BOT_TOKEN.")

    print("1. Отримуємо дані з сайту Львівобленерго...")
    text, images = fetch_page_content(URL)
    analysis = analyze_all_groups(text, images)

    if not analysis.has_data:
        print("Не вдалося отримати дані графіків зі сторінки.")
        return

    current_groups_map = {
        item.group: {"fingerprint": item.fingerprint.strip(), "message": item.message}
        for item in analysis.schedules
    }

    print("2. Перевіряємо нові команди та натискання кнопок у Telegram...")
    sub_data = load_json(SUBSCRIBERS_FILE)
    sub_data = process_telegram_updates(sub_data, current_groups_map)
    save_json(SUBSCRIBERS_FILE, sub_data)

    print("3. Порівнюємо графіки та розсилаємо оновлення підписникам...")
    last_state = load_json(STATE_FILE)
    old_groups_map = last_state.get("groups", {})
    users: dict = sub_data.get("users", {})

    changed_groups = set()
    for g, info in current_groups_map.items():
        old_fp = old_groups_map.get(g, {}).get("fingerprint", "")
        if info["fingerprint"] != old_fp:
            changed_groups.add(g)

    if changed_groups:
        print(f"Оновилися групи: {', '.join(sorted(changed_groups))}")
        for chat_id, user_groups in users.items():
            updated_for_user = [g for g in user_groups if g in changed_groups]
            if not updated_for_user:
                continue
            msg_body = "\n\n━━━━━━━━━━\n\n".join(
                current_groups_map[g]["message"] for g in updated_for_user
            )
            try:
                send_message(chat_id, f"🔄 <b>Оновлення графіка!</b>\n\n{msg_body}", user_groups)
            except Exception as e:
                print(f"Помилка відправки користувачу {chat_id}: {e}")
    else:
        print("Змін у графіках не виявлено.")

    save_json(
        STATE_FILE,
        {"updated_at": analysis.updated_at, "groups": current_groups_map},
    )
    print("Роботу завершено.")


if __name__ == "__main__":
    main()
