"""Twilio WhatsApp notification delivery."""

import os
import requests


def send_whatsapp(body: str, dry_run: bool = False):
    sid = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    from_num = os.getenv("TWILIO_WHATSAPP_FROM", "").strip()
    to_num = os.getenv("USER_WHATSAPP_TO", "").strip()

    if dry_run or not (sid and token and from_num and to_num):
        print("\n--- WhatsApp Message Preview ---")
        print(body)
        print("--------------------------------")
        if not dry_run:
            print("(Twilio credentials not set in .env; skipped sending.)")
        return

    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
    resp = requests.post(
        url,
        auth=(sid, token),
        data={"From": from_num, "To": to_num, "Body": body},
        timeout=15,
    )
    if resp.status_code >= 300:
        print(f"Twilio error {resp.status_code}: {resp.text}")
    else:
        print("WhatsApp message sent.")
