# SpacedDSA Daemon

A lightweight, cross-platform DSA practice coach that runs quietly on your laptop and sends personalized daily LeetCode problems to **Telegram** (with clickable feedback buttons) or **WhatsApp**.

### Why It Exists (The Idea in Simple Terms)
- **No Rigid Timers**: Instead of forcing you to revise every problem every 4–5 days, it tracks how fresh each **topic** (e.g., *Graph*, *DP*, *Trees*) is in your memory using a forgetting curve. If a topic is still fresh, you won't be nagged to revise it.
- **Catches Topic Avoidance**: If you keep solving *Trees* and skipping *Graphs*, the daemon notices and gradually puts more *Graph* problems (stepping down to an easier on-ramp if needed) into your daily slate until you break through.
- **3 + 2 Daily Batch & 1-at-a-Time Special Challenges**:
  - Every morning at **5:00 AM**, you get **3 Medium-prioritized problems** + **1 harder Special Problem** (bridging weak and strong concepts).
  - Solve all 3 daily problems → automatically unlocks **2 bonus problems** (max **5/day**).
  - Solve the Special Problem → automatically unlocks **1 more Special Problem** (max **2/day**, one at a time).
- **Nuanced 5-Level Mindset Feedback**: Whenever you get an `Accepted` submission on LeetCode (even outside the daily slate), the daemon sends a **1-tap 1–5 feedback prompt** (*1=Effortless* to *5=Looked at Solution*) so problems you needed hints/solutions for come back sooner.
- **Smart Reminders**: Nudges you at **12:00 PM, 5:00 PM, and 10:00 PM** with *only* the problems you haven't solved today.

## Quick Start (One-Command Interactive Setup)

Clone the repository and run the installer for your OS—it installs dependencies, validates your LeetCode username, generates `.env`, runs an initial backfill/preview, and configures background scheduling automatically:

### Linux & macOS
```bash
git clone https://github.com/adicodeswell/spaced-dsa-daemon.git
cd spaced-dsa-daemon
./install.sh
```

### Windows (PowerShell)
```powershell
git clone https://github.com/adicodeswell/spaced-dsa-daemon.git
cd spaced-dsa-daemon
.\install.ps1
```
*(If PowerShell blocks scripts, run `Set-ExecutionPolicy -Scope Process Bypass` first, or run `py -3 install.py` directly.)*

---

## Architecture

SpacedDSA separates **deterministic scheduling** (SQLite + FSRS/avoidance math) from **on-demand LLM coaching** (Groq) and **mobile delivery** (Twilio WhatsApp):

```
┌───────────────────────────┐      ┌──────────────────────────────────┐
│ OS Schedulers             │      │ External APIs                    │
│ • --daily  (05:00 AM)     │      │ • LeetCode GraphQL (public AC)   │
│ • --remind (12 PM, 8 PM)  │      │ • Groq Chat Completions (LLM)    │
│ • --sync   (every 5 min)  │      │ • Twilio WhatsApp REST API       │
└─────────────┬─────────────┘      └───────────────▲──────────────────┘
              │                                    │
              ▼                                    │
┌──────────────────────────────────────────────────┴──────────────────┐
│ algo_daemon.py                                                      │
│  1. Poller (--sync)       ──▶ Queries LeetCode AC, updates state.db │
│  2. Engine (--daily)      ──▶ Rolls over skips, scores FSRS + need  │
│  3. Reminder (--remind)   ──▶ Checks today's slate, nudges if 0/3   │
│  4. Coach (--stuck / skip)──▶ build_llm_context() + llm_cache       │
└─────────────────────────────┬───────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│ Local Storage & Modular Packages                                    │
│ • spaced_dsa/    (config, catalog, db, leetcode, llm, notifier,     │
│                   scheduler)                                        │
│ • data/problems.json  (646 free pure-DSA problems: 109 Easy, 407 Med, 130 Hard) │
│ • tests/test_spaced_dsa.py  (30 unit & CLI tests)                   │
│ • state.db (SQLite)                                                 │
│   ├─ concepts    (name, stability, last_practiced, skips)           │
│   ├─ solved      (slug, solved_at, source)                          │
│   ├─ daily_slate (date, slug, slot_type, status, note)              │
│   ├─ meta        (last_solved_slug for progressive follow-ups)      │
│   └─ llm_cache   (sha256 cache_key, response, created_at)           │
└─────────────────────────────────────────────────────────────────────┘
```

### Data Flow
1. **Daily Slate (`05:00 AM`)**: Rolls over any `pending` items from previous days as `skipped` (`skips += 1`), computes `need` for every concept, deterministically selects 3 problems, and calls Groq (with `llm_cache` + compact `build_llm_context()` snapshot) only if skipped concepts need a 2-sentence refresher. Sends the slate to WhatsApp.
2. **Submission Sync (`every 5 min`)**: Queries LeetCode's `recentAcSubmissionList`, records new solves, grows `stability` (`× 1.8`, capped at `180d`), resets `skips = 0`, updates `last_solved_slug`, and sends a WhatsApp solve confirmation.
3. **Conditional Reminders (`12:00 PM` & `08:00 PM`)**: Syncs LeetCode first; if `0` problems from today's slate are `solved`, sends a WhatsApp nudge. Silent if at least 1 problem is solved.
4. **Stuck Diagnosis (`--stuck "..."`)**: Halves `stability` for today's concepts, logs your note, and queries Groq (cached 72h) for a 3-line hint and prerequisite pattern.

### System Dependencies
- **Runtime**: Python 3.10+, `requests`, standard-library `sqlite3` / `hashlib` / `math`.
- **Schedulers**: `systemd --user` (Linux), `launchd` (macOS), or Task Scheduler `schtasks` (Windows).
- **Network APIs**: LeetCode GraphQL (`leetcode.com/graphql`), Groq (`api.groq.com`), Twilio (`api.twilio.com`).

## Scheduling Algorithm

1. **Concept-Level Forgetting Curve**:
   Each concept tracks `stability` (default `7.0` days), `last_practiced`, and `skips`:
   - **Retrievability**: $R = e^{-\text{days\_since} / \text{stability}}$ (never-practiced concepts default to `days_since = 30.0`).
   - **On Solve (`--sync` + `--rate`)**: `--sync` updates `last_practiced`, resets `skips = 0`, and prompts you with a 5-level mindset scale (`1 = Effortless`, `2 = Minor Debug`, `3 = Struggled Solo`, `4 = Needed Hint`, `5 = Looked at Solution`). `--rate <slug> <1-5>` scales stability (`2.2×`, `1.6×`, `1.1×`, `0.75×`, `0.45×`), and revisions prioritize problems with the highest rating (`5 > ... > 1`).
   - **On Struggle (`--stuck`)**: `stability` halves (`max(2.0, stability * 0.5)`).

2. **Avoidance, Canonical Concepts & Prerequisite DAG**:
   - Duplicate/plural tags (e.g., `Trees` → `Tree`, `1-D DP` / `2-D DP` → `Dynamic Programming`) are normalized into canonical concepts via `CONCEPT_ALIASES`.
   - Non-DSA tags (`JavaScript`, `Database`, `Shell`, `Concurrency`, `pandas`) are automatically filtered out by `load_catalog()`.
   - Unsolved problems from previous days are rolled over as `skipped`, incrementing `skips` on their concepts.
   - **Need**: $\text{need} = (1 - R) + 0.65 \times \text{skips}$.
   - **Medium Priority**: Problem scoring weights **Medium (`3.0`)** > **Hard (`1.8`)** > **Easy (`1.2`)**.
   - **Prerequisite Readiness**: Advanced topics (e.g., `Topological Sort`, `Shortest Path`, `Segment Tree`) receive a `0.65` readiness multiplier if their prerequisites (`Graph`, `BFS`, `DFS`, `Tree`) have `retrievability < 0.50` or `skips >= 2`.
   - **Step-Down On-Ramp**: At `skips >= 3`, difficulty weights shift (`Easy: 2.5, Medium: 2.0, Hard: 0.5`) to provide an approachable entry point.

3. **Daily 3-Problem Slate**:
   - **Slot 1 (`follow-up`)**: Chains onto the concepts of your most recent solve (`last_solved_slug`), prioritizing Medium follow-ups.
   - **Slot 2 (`focus` / `progressive`)**: Forces focus onto any concept with `skips >= 2`; otherwise picks the highest-need unsolved problem.
### 4. Daily Replenishment & Reminders
- **3 + 2 Daily Split**: Completing all 3 initial daily problems unlocks 2 `bonus` problems (max 5/day).
- **Special Challenges (Max 2/day)**: Served 1 at a time; solving the first unlocks a second stretch problem.
- **Reminders (`12:00 PM`, `5:00 PM`, `10:00 PM`)**: Exclude problems solved *today* while keeping overdue revision items until completed.

## Setup & Installation

### 1. Prerequisites (Linux, macOS, Windows)
Install **Python 3.10+** and `requests`:
```bash
# Linux / macOS
python3 -m pip install requests

# Windows (PowerShell or Command Prompt)
py -m pip install requests
```

### 2. Environment Configuration
Copy `.env.example` to `.env` and fill in your credentials:
```env
LEETCODE_USERNAME=your_username
GROQ_API_KEY=your_groq_key
GROQ_MODEL=llama-3.3-70b-versatile

TWILIO_ACCOUNT_SID=ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
TWILIO_AUTH_TOKEN=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
TWILIO_WHATSAPP_FROM=whatsapp:+14155238886
USER_WHATSAPP_TO=whatsapp:+91XXXXXXXXXX
```

### 3. Background Scheduling

#### Linux (`systemd --user`)
Unit files in `~/.config/systemd/user/`:
- `spaced-dsa-daily.timer` — Runs `--daily` at `05:00` every day (`Persistent=true`).
- `spaced-dsa-remind.timer` — Runs `--remind` at `12:00`, `17:00`, and `22:00` for remaining unsolved problems from today's slate.
- `spaced-dsa-sync.timer` — Runs `--sync` every 5 minutes.

```bash
systemctl --user daemon-reload
systemctl --user enable --now spaced-dsa-daily.timer spaced-dsa-sync.timer
systemctl --user list-timers 'spaced-dsa*'
```

#### macOS (`launchd`)
Create two plist files in `~/Library/LaunchAgents/`:

1. `~/Library/LaunchAgents/com.spaceddsa.daily.plist` (runs daily at 08:00):
```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.spaceddsa.daily</string>
  <key>ProgramArguments</key>
  <array><string>/usr/bin/python3</string><string>/path/to/spaced-dsa-daemon/algo_daemon.py</string><string>--daily</string></array>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>8</integer><key>Minute</key><integer>0</integer></dict>
</dict></plist>
```

2. `~/Library/LaunchAgents/com.spaceddsa.sync.plist` (runs every 5 minutes):
```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.spaceddsa.sync</string>
  <key>ProgramArguments</key>
  <array><string>/usr/bin/python3</string><string>/path/to/spaced-dsa-daemon/algo_daemon.py</string><string>--sync</string></array>
  <key>StartInterval</key><integer>300</integer>
  <key>RunAtLoad</key><true/>
</dict></plist>
```

Load both agents:
```bash
launchctl load ~/Library/LaunchAgents/com.spaceddsa.daily.plist
launchctl load ~/Library/LaunchAgents/com.spaceddsa.sync.plist
```

#### Windows (Task Scheduler)
Run these commands in **PowerShell** (replace `C:\path\to\spaced-dsa-daemon` with your folder path):
```powershell
schtasks /Create /TN "SpacedDSA-Daily" /TR "pythonw C:\path\to\spaced-dsa-daemon\algo_daemon.py --daily" /SC DAILY /ST 08:00 /F
schtasks /Create /TN "SpacedDSA-Sync" /TR "pythonw C:\path\to\spaced-dsa-daemon\algo_daemon.py --sync" /SC MINUTE /MO 5 /F
```
*(Using `pythonw` runs the script silently in the background without popping up a console window.)*

## Usage

```bash
# Preview today's 3-problem slate without saving or sending WhatsApp
python3 algo_daemon.py --daily --dry-run

# Generate today's slate and send via WhatsApp
python3 algo_daemon.py --daily

# Send a reminder if nothing from today's slate is solved yet
python3 algo_daemon.py --remind

# Sync recent LeetCode Accepted submissions and update mastery
python3 algo_daemon.py --sync

   - **Slot 3 (`revise` / `progressive`)**: Surfaces a previously solved problem *only* when a practiced concept's retrievability drops below `0.70`; otherwise fills with a 3rd Medium-prioritized problem.

# Updating After Local Changes
```bash
# Runs unit tests, commits, pushes to GitHub, and restarts the background server
./update.sh "Your commit message"
```

# Log a struggle on today's slate and get a Groq hint + prerequisite
python3 algo_daemon.py --stuck "struggling with state transitions in 2D DP"

# Backfill historical solved problems (uses LEETCODE_SESSION if set in .env)
python3 algo_daemon.py --backfill

# View top 10 highest-need / most-avoided concepts
python3 algo_daemon.py --stats

# Run the unit test suite
python3 -m unittest discover -s tests -v
```

## Common Setup Challenges & Troubleshooting

1. **Twilio "Try it out" Missing in Sidebar**
   - Twilio may open at the **Organization** level (`Select an account`) or under the **Monitor** tab, which hides sandbox menus. Click into your account (e.g., *My first Twilio account*) and switch to **Develop → Messaging → Try it out → Send a WhatsApp message**.

2. **WhatsApp Messages Queued (`HTTP 201`) but Not Arriving**
   - You must send `join <your-sandbox-code>` (or scan the QR code) from your phone's WhatsApp to `+1 415 523 8886` before Twilio can deliver messages.
   - Verify `USER_WHATSAPP_TO` includes both `whatsapp:` and your country code (e.g., `whatsapp:+91XXXXXXXXXX`).
   - Twilio Sandbox sessions expire after **72 hours** of inactivity—resend the `join` code if alerts stop after 3 days.

3. **Older LeetCode Solves Still Appearing**
   - LeetCode's public `recentAcSubmissionList` endpoint only returns your most recent ~20 accepted submissions. Older solves from before you installed the daemon won't be in `state.db` unless backfilled.

4. **Background Scheduler Not Firing (`systemd`, `launchd`, `schtasks`)**
   - **Linux**: Not all distros ship `cron` by default; `systemd --user` timers with `Persistent=true` will catch up on missed morning runs after your laptop wakes from sleep.
   - **macOS / Windows**: Always use absolute paths to both your Python binary (`python3` / `pythonw`) and `algo_daemon.py`, and make sure `requests` is installed in that exact Python environment.

5. **Groq API Errors or Rate Limits**
   - Double-check `.env` has no extra spaces or quotes around `GROQ_API_KEY`. If Groq is unreachable, the daemon gracefully skips the AI tip and still delivers your 3-problem slate.

