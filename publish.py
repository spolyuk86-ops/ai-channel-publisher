"""Publish a scheduled post to Telegram."""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

# Слоти за київським часом. Який пост публікувати, визначає state.json, а не
# cron: будь-який запуск (schedule, external-trigger, ручний) бере найстаріший
# слот, що вже настав і ще не був опублікований.
KYIV = ZoneInfo("Europe/Kyiv")
SLOT_LABELS = ["08:00", "11:00", "15:00"]
# Якщо запуск спізнився більше ніж на стільки годин, слот пропускаємо.
MAX_DELAY = timedelta(hours=14)
STATE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json")
MAX_RETRIES = 3
RETRY_DELAY_SEC = 5


def load_schedule():
    path = os.path.join(os.path.dirname(__file__), "schedule.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_day_index(schedule: dict, day: date) -> int:
    start = date.fromisoformat(schedule["start_date"])
    return (day - start).days % len(schedule["days"])


def load_last_slot() -> datetime:
    with open(STATE_PATH, "r", encoding="utf-8") as f:
        return datetime.fromisoformat(json.load(f)["last_slot"])


def save_last_slot(slot: datetime):
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump({"last_slot": slot.isoformat()}, f)
        f.write("\n")


def find_due_slot(now: datetime, last_slot: datetime):
    """Найстаріший неопублікований слот, що вже настав: (час, індекс) або None."""
    for day in (now.date() - timedelta(days=1), now.date()):
        for index, label in enumerate(SLOT_LABELS):
            slot = datetime.combine(day, dtime.fromisoformat(label), KYIV)
            if slot > last_slot and slot <= now and now - slot <= MAX_DELAY:
                return slot, index
    return None


def build_payload(chat_id: str, post) -> dict:
    if isinstance(post, str):
        text, button = post, None
    else:
        text, button = post.get("text", ""), post.get("button")

    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if button:
        payload["reply_markup"] = json.dumps({
            "inline_keyboard": [[{"text": button["text"], "url": button["url"]}]]
        })
    return payload


def send_message(token: str, payload: dict):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode(payload).encode()
    last_error = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            req = urllib.request.Request(url, data=data)
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = json.loads(resp.read().decode())
            if not body.get("ok"):
                raise RuntimeError(f"Telegram API ok=false: {body}")
            print("Успіх, message_id:", body.get("result", {}).get("message_id"))
            return
        except (urllib.error.URLError, urllib.error.HTTPError, RuntimeError) as e:
            last_error = e
            print(f"Спроба {attempt}/{MAX_RETRIES} не вдалась: {e}")
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_DELAY_SEC)

    raise SystemExit(f"Усі {MAX_RETRIES} спроби публікації провалились: {last_error}")


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    channel = os.environ.get("CHANNEL_USERNAME")
    if not token or not channel:
        print("Помилка: не задано TELEGRAM_BOT_TOKEN або CHANNEL_USERNAME")
        sys.exit(1)

    schedule = load_schedule()
    force_slot = os.environ.get("FORCE_SLOT", "").strip()
    force_day = os.environ.get("FORCE_DAY_INDEX", "").strip()

    now = datetime.now(KYIV)
    slot_time = None

    if force_slot:
        if force_slot not in SLOT_LABELS:
            print(f"Помилка: FORCE_SLOT має бути одним з {SLOT_LABELS}")
            sys.exit(1)
        slot_index = SLOT_LABELS.index(force_slot)
        day_index = int(force_day) % len(schedule["days"]) if force_day else get_day_index(schedule, now.date())
        print(f"Тестовий режим: день {day_index}, слот {force_slot}")
    else:
        due = find_due_slot(now, load_last_slot())
        if due is None:
            print("Немає неопублікованих постів на цей час.")
            return
        slot_time, slot_index = due
        day_index = get_day_index(schedule, slot_time.date())

    try:
        post = schedule["days"][day_index][slot_index]
    except (IndexError, KeyError):
        raise SystemExit(f"Немає поста для day_index={day_index}, slot_index={slot_index}")

    send_message(token, build_payload(channel, post))
    if slot_time is not None:
        save_last_slot(slot_time)
    print(f"Опубліковано: день {day_index + 1}/{len(schedule['days'])}, слот {SLOT_LABELS[slot_index]}")


if __name__ == "__main__":
    main()
