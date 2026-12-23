"""Notification delivery with automatic fallback: Twilio -> Telegram -> ntfy -> desktop/log."""

import datetime as dt
import os
import shutil
import subprocess
import requests

from spaced_dsa import config


def _send_twilio(body: str) -> str | None:
    sid = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    from_num = os.getenv("TWILIO_WHATSAPP_FROM", "").strip()
    to_num = os.getenv("USER_WHATSAPP_TO", "").strip()
    if not (sid and token and from_num and to_num):
        return None
    try:
        url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
        resp = requests.post(url, auth=(sid, token), data={"From": from_num, "To": to_num, "Body": body}, timeout=15)
        if resp.status_code < 300:
            print("WhatsApp message sent.")
            return resp.json().get("sid") or "sent"
        print(f"Twilio failed ({resp.status_code}): {resp.text}")
        return None
    except Exception as e:
        print(f"Twilio error: {e}")
        return None


def _send_telegram(body: str) -> bool:
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not (bot_token and chat_id):
        return False
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": chat_id, "text": body, "parse_mode": "Markdown", "disable_web_page_preview": True},
            timeout=15,
        )
        if resp.status_code < 300:
            print("Telegram fallback message sent.")
            return True
        print(f"Telegram failed ({resp.status_code}): {resp.text}")
        return False
    except Exception as e:
        print(f"Telegram error: {e}")
        return False


def send_telegram_feedback(slug: str, title: str, dry_run: bool = False) -> bool:
    """Send a Telegram message with 5 native clickable inline buttons (rate:<slug>:<1-5>)."""
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not (bot_token and chat_id):
        return False
    labels = ["1. Effortless", "2. Minor Debug", "3. Struggled Solo", "4. Needed Hint", "5. Looked at Solution"]
    keyboard = [[{"text": lbl, "callback_data": f"rate:{slug}:{i}"}] for i, lbl in enumerate(labels, 1)]
    text = f"*{title}* — How did it go?"
    if dry_run:
        print(f"\n--- Telegram Inline Feedback Preview ---\n{text}\nButtons: {labels}\n----------------------------------------")
        return True
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "Markdown",
                "reply_markup": {"inline_keyboard": keyboard},
            },
            timeout=15,
        )
        if resp.status_code < 300:
            print("Telegram inline feedback sent.")
            return True
        print(f"Telegram feedback failed ({resp.status_code}): {resp.text}")
        return False
    except Exception as e:
        print(f"Telegram feedback error: {e}")
        return False


def _send_ntfy(body: str) -> bool:
    topic = os.getenv("NTFY_TOPIC", "").strip()
    if not topic:
        return False
    try:
        resp = requests.post(f"https://ntfy.sh/{topic}", data=body.encode("utf-8"), headers={"Title": "SpacedDSA"}, timeout=15)
        if resp.status_code < 300:
            print("ntfy fallback notification sent.")
            return True
        return False
    except Exception:
        return False


def _send_local_fallback(body: str):
    log_path = config.BASE_DIR / "notifications.log"
    ts = dt.datetime.now().isoformat(timespec="seconds")
    with log_path.open("a", encoding="utf-8") as f:
        f.write(f"[{ts}]\n{body}\n{'-' * 40}\n")
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "SpacedDSA", body[:200]], check=False)
    print(f"Saved notification to {log_path} (local fallback).")


def send_whatsapp(body: str, dry_run: bool = False) -> str | None:
    if dry_run:
        print("\n--- Message Preview ---")
        print(body)
        print("-----------------------")
        return None

    # Prefer Telegram if configured (free, no credit limits), else Twilio WhatsApp, else ntfy/local
    if os.getenv("TELEGRAM_BOT_TOKEN", "").strip() and os.getenv("TELEGRAM_CHAT_ID", "").strip():
        if _send_telegram(body):
            return None

    msg_sid = _send_twilio(body)
    if msg_sid:
        return msg_sid
    if _send_telegram(body):
        return None
    if _send_ntfy(body):
        return None
    _send_local_fallback(body)
    return None
