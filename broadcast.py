import os
import time
import requests

TELEGRAM_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
WORKER_URL = os.environ["WORKER_URL"].rstrip("/")
SYNC_SECRET = os.environ["SYNC_SECRET"]

TEXT = (
    "⚠️ Останні сповіщення щодо графіків відключень надійшли помилково "
    "через некоректні позначення на сайті Львівобленерго. "
    "Наразі графіки до кінця доби 13 грудня скасовані та на завтра ще не опубліковані."
)

def main():
    resp = requests.get(
        f"{WORKER_URL}/sync",
        headers={"Authorization": f"Bearer {SYNC_SECRET}"},
        timeout=15,
    )
    resp.raise_for_status()
    users = resp.json().get("users", {})
    print(f"Підписників у базі: {len(users)}")

    api_url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    sent, errors = 0, 0

    for chat_id in users.keys():
        r = requests.post(
            api_url,
            json={"chat_id": str(chat_id), "text": TEXT},
            timeout=15,
        )
        if r.ok and r.json().get("ok"):
            sent += 1
        else:
            errors += 1
            print(f"Помилка для {chat_id}: {r.text[:120]}")
        time.sleep(0.05)

    print(f"Готово: надіслано {sent}, помилок {errors}")

if __name__ == "__main__":
    main()
