#!/usr/bin/env python3
"""Cross-platform interactive installer for SpacedDSA Daemon (Linux, macOS, Windows)."""

import os
import platform
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"


def ensure_requests():
    try:
        import requests  # noqa: F401
        return
    except ImportError:
        print("Installing required package: requests ...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "requests"])


def normalize_whatsapp_number(raw: str) -> str:
    val = raw.strip()
    if not val:
        return ""
    if not val.startswith("whatsapp:"):
        if not val.startswith("+"):
            val = "+" + val
        val = "whatsapp:" + val
    return val


def verify_leetcode_user(username: str) -> bool:
    import requests
    try:
        resp = requests.post(
            "https://leetcode.com/graphql",
            json={"query": "query($u:String!){matchedUser(username:$u){username}}", "variables": {"u": username}},
            timeout=10,
        )
        return bool(resp.json().get("data", {}).get("matchedUser"))
    except Exception:
        return True  # Offline/network hiccup: don't block setup


def write_env_file(values: dict[str, str], env_path: Path = ENV_PATH):
    lines = [f"{k}={v}" for k, v in values.items()]
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def setup_linux_systemd():
    unit_dir = Path.home() / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    py = sys.executable
    daemon = BASE_DIR / "algo_daemon.py"

    units = {
        "spaced-dsa-daily.service": f"[Unit]\nDescription=SpacedDSA Daily Slate\n\n[Service]\nType=oneshot\nWorkingDirectory={BASE_DIR}\nExecStart={py} {daemon} --daily\n",
        "spaced-dsa-daily.timer": "[Unit]\nDescription=Run SpacedDSA Daily Slate at 05:00\n\n[Timer]\nOnCalendar=*-*-* 05:00:00\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n",
        "spaced-dsa-remind.service": f"[Unit]\nDescription=SpacedDSA Conditional Reminder\n\n[Service]\nType=oneshot\nWorkingDirectory={BASE_DIR}\nExecStart={py} {daemon} --remind\n",
        "spaced-dsa-remind.timer": "[Unit]\nDescription=Send SpacedDSA reminder at 12:00 and 20:00\n\n[Timer]\nOnCalendar=*-*-* 12:00:00\nOnCalendar=*-*-* 20:00:00\nPersistent=false\n\n[Install]\nWantedBy=timers.target\n",
        "spaced-dsa-sync.service": f"[Unit]\nDescription=SpacedDSA LeetCode Sync\n\n[Service]\nType=oneshot\nWorkingDirectory={BASE_DIR}\nExecStart={py} {daemon} --sync\n",
        "spaced-dsa-sync.timer": "[Unit]\nDescription=Sync LeetCode every 5 minutes\n\n[Timer]\nOnBootSec=1min\nOnUnitActiveSec=5min\n\n[Install]\nWantedBy=timers.target\n",
    }
    for name, content in units.items():
        (unit_dir / name).write_text(content, encoding="utf-8")

    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(
        ["systemctl", "--user", "enable", "--now", "spaced-dsa-daily.timer", "spaced-dsa-remind.timer", "spaced-dsa-sync.timer"],
        check=True,
    )
    print("Enabled systemd --user timers (daily 05:00, remind 12:00/20:00, sync 5m).")


def setup_macos_launchd():
    agents_dir = Path.home() / "Library" / "LaunchAgents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    py = sys.executable
    daemon = str(BASE_DIR / "algo_daemon.py")

    def plist(label: str, flag: str, schedule_xml: str) -> str:
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0"><dict>\n'
            f"  <key>Label</key><string>{label}</string>\n"
            f"  <key>ProgramArguments</key><array><string>{py}</string><string>{daemon}</string><string>{flag}</string></array>\n"
            f"  {schedule_xml}\n"
            "</dict></plist>\n"
        )

    jobs = {
        "com.spaceddsa.daily.plist": plist("com.spaceddsa.daily", "--daily", "<key>StartCalendarInterval</key><dict><key>Hour</key><integer>5</integer><key>Minute</key><integer>0</integer></dict>"),
        "com.spaceddsa.remind.plist": plist("com.spaceddsa.remind", "--remind", "<key>StartCalendarInterval</key><array><dict><key>Hour</key><integer>12</integer><key>Minute</key><integer>0</integer></dict><dict><key>Hour</key><integer>20</integer><key>Minute</key><integer>0</integer></dict></array>"),
        "com.spaceddsa.sync.plist": plist("com.spaceddsa.sync", "--sync", "<key>StartInterval</key><integer>300</integer><key>RunAtLoad</key><true/>"),
    }
    for name, body in jobs.items():
        p = agents_dir / name
        p.write_text(body, encoding="utf-8")
        subprocess.run(["launchctl", "unload", str(p)], stderr=subprocess.DEVNULL)
        subprocess.run(["launchctl", "load", str(p)], check=True)
    print("Loaded macOS launchd agents (daily 05:00, remind 12:00/20:00, sync 5m).")


def setup_windows_tasks():
    py_dir = Path(sys.executable).parent
    pythonw = py_dir / "pythonw.exe"
    exe = str(pythonw if pythonw.exists() else sys.executable)
    daemon = str(BASE_DIR / "algo_daemon.py")

    cmds = [
        ["schtasks", "/Create", "/TN", "SpacedDSA-Daily", "/TR", f'"{exe}" "{daemon}" --daily', "/SC", "DAILY", "/ST", "05:00", "/F"],
        ["schtasks", "/Create", "/TN", "SpacedDSA-Remind-Noon", "/TR", f'"{exe}" "{daemon}" --remind', "/SC", "DAILY", "/ST", "12:00", "/F"],
        ["schtasks", "/Create", "/TN", "SpacedDSA-Remind-Night", "/TR", f'"{exe}" "{daemon}" --remind', "/SC", "DAILY", "/ST", "20:00", "/F"],
        ["schtasks", "/Create", "/TN", "SpacedDSA-Sync", "/TR", f'"{exe}" "{daemon}" --sync', "/SC", "MINUTE", "/MO", "5", "/F"],
    ]
    for cmd in cmds:
        subprocess.run(cmd, check=True)
    print("Created Windows Task Scheduler jobs (daily 05:00, remind 12:00/20:00, sync 5m).")


def main():
    print("=== SpacedDSA Daemon Interactive Installer ===\n")
    ensure_requests()

    print("1) LeetCode Profile")
    print("   Found in your profile URL: https://leetcode.com/u/<username>/")
    while True:
        username = input("   LeetCode username: ").strip()
        if not username:
            print("   Username cannot be empty.")
            continue
        if verify_leetcode_user(username):
            break
        print(f"   Could not find LeetCode user '{username}'. Please check spelling and try again.")

    print("\n2) LEETCODE_SESSION Cookie (Optional)")
    print("   Why: Lets '--backfill' import ALL your past solved problems so you aren't re-assigned old ones.")
    print("   How: Log into leetcode.com -> F12 (DevTools) -> Application -> Cookies -> copy 'LEETCODE_SESSION'.")
    print("   If skipped: The daemon still works, syncing your recent ~20 public solves and all future solves.")
    session = input("   LEETCODE_SESSION (press Enter to skip): ").strip()

    print("\n3) Groq API Key (Optional)")
    print("   Why: Powers AI hints ('--stuck') and short tips for concepts you keep skipping.")
    print("   How: Create a free API key at https://console.groq.com/keys")
    print("   If skipped: Scheduling and WhatsApp alerts still work without AI tips.")
    groq_key = input("   Groq API key (press Enter to skip): ").strip()

    print("\n4) Twilio WhatsApp Sandbox (Optional)")
    print("   How: 1) Sign up at https://console.twilio.com -> click your account ('My first Twilio account').")
    print("        2) Copy Account SID & Auth Token from the Account Info card.")
    print("        3) Open Develop -> Messaging -> Try it out -> Send a WhatsApp message,")
    print("           and send the 'join <code-words>' WhatsApp message from your phone to +14155238886.")
    print("   If skipped: Previews print in your terminal instead of sending to WhatsApp.")
    twilio_sid = input("   Twilio Account SID (press Enter to skip): ").strip()
    twilio_token = input("   Twilio Auth Token (press Enter to skip): ").strip()
    twilio_from = input("   Twilio WhatsApp From [whatsapp:+14155238886]: ").strip() or "whatsapp:+14155238886"
    user_to = normalize_whatsapp_number(input("   Your WhatsApp number with country code (e.g. +919821709422): "))

    write_env_file(
        {
            "LEETCODE_USERNAME": username,
            "LEETCODE_SESSION": session,
            "GROQ_API_KEY": groq_key,
            "GROQ_MODEL": "llama-3.3-70b-versatile",
            "TWILIO_ACCOUNT_SID": twilio_sid,
            "TWILIO_AUTH_TOKEN": twilio_token,
            "TWILIO_WHATSAPP_FROM": normalize_whatsapp_number(twilio_from),
            "USER_WHATSAPP_TO": user_to,
        }
    )
    print(f"\nSaved configuration to {ENV_PATH}")

    print("\nRunning initial LeetCode backfill & dry-run slate preview...")
    try:
        subprocess.run([sys.executable, str(BASE_DIR / "algo_daemon.py"), "--backfill"], check=True)
        subprocess.run([sys.executable, str(BASE_DIR / "algo_daemon.py"), "--daily", "--dry-run"], check=True)
    except subprocess.CalledProcessError as e:
        print(f"\n[Error] Initial sync/preview failed: {e}")
        print("Check your network connection or .env values and re-run install.")
        sys.exit(1)

    ans = input("\nSet up automatic background scheduling now? [Y/n]: ").strip().lower()
    if ans in ("", "y", "yes"):
        system = platform.system()
        try:
            if system == "Linux":
                setup_linux_systemd()
            elif system == "Darwin":
                setup_macos_launchd()
            elif system == "Windows":
                setup_windows_tasks()
            else:
                print(f"Unsupported OS '{system}' for auto-scheduling; run algo_daemon.py manually.")
        except Exception as e:
            print(f"\n[Warning] Could not configure background scheduler automatically: {e}")
            print("You can still run --daily, --sync, and --remind manually or check README.md.")

    print("\nSetup complete!")


if __name__ == "__main__":
    main()
