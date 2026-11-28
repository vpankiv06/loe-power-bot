import io
import os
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
    group: str = Field(description="Номер черги, наприклад: 1.1, 1.2, 2.1, 2.2, 3.1, 3.2, 4.1, 4.2, 5.1, 5.2, 6.1, 6.2")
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


def analyze_all_groups(text: str, images: list) ->
