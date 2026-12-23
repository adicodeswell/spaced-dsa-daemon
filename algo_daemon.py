#!/usr/bin/env python3
"""Minimal LeetCode + SpacedDSA progressive FSRS & avoidance-tracking daemon."""

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import sqlite3
import sys
import time
from pathlib import Path

import requests

BASE_DIR = Path(__file__).resolve().parent
CATALOG_PATH = BASE_DIR / "problems.json"
DB_PATH = BASE_DIR / "state.db"
ENV_PATH = BASE_DIR / ".env"

DIFF_WEIGHT = {"Medium": 3.0, "Easy": 1.2, "Hard": 1.8}
DECAY_THRESHOLD = 0.70  # Only revise a concept when retrievability drops below 70%


def load_env():
    """Load key=value pairs from .env without requiring python-dotenv."""
    if not ENV_PATH.exists():
        return
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS concepts (
            name TEXT PRIMARY KEY,
            stability REAL DEFAULT 7.0,
            last_practiced REAL DEFAULT 0,
            skips INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS solved (
            slug TEXT PRIMARY KEY,
            solved_at REAL,
            source TEXT DEFAULT 'leetcode'
        );
        CREATE TABLE IF NOT EXISTS daily_slate (
            date TEXT,
            slug TEXT,
            slot_type TEXT,
            status TEXT DEFAULT 'pending',
            note TEXT DEFAULT '',
            PRIMARY KEY (date, slug)
        );
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        CREATE TABLE IF NOT EXISTS llm_cache (
            cache_key TEXT PRIMARY KEY,
            response TEXT,
            created_at REAL
        );
        """
    )
    return conn


def load_catalog():
    if not CATALOG_PATH.exists():
        sys.exit(f"Missing {CATALOG_PATH}. Run catalog fetch first.")
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def seed_concepts(conn, catalog):
    names = {c for p in catalog for c in p.get("concepts", [])}
    for name in names:
        conn.execute("INSERT OR IGNORE INTO concepts (name) VALUES (?)", (name,))
    conn.commit()


def build_llm_context(conn, catalog) -> str:
    """Build a compact state snapshot (recent solves + weak concepts) without full chat history."""
    by_slug = {p["slug"]: p for p in catalog}
    recent = conn.execute(
        "SELECT slug FROM solved ORDER BY solved_at DESC LIMIT 5"
    ).fetchall()
    recent_titles = [by_slug[r["slug"]]["title"] if r["slug"] in by_slug else r["slug"] for r in recent]

    now = time.time()
    rows = conn.execute("SELECT * FROM concepts").fetchall()
    weak = sorted(
        ((concept_need(r, now)[0], r["skips"], r["stability"], r["name"]) for r in rows if r["skips"] > 0 or r["last_practiced"] > 0),
        reverse=True,
    )[:5]
    weak_str = ", ".join(f"{name} (skips={skips}, stab={stab:.0f}d)" for _, skips, stab, name in weak) or "none yet"
    return f"Recent solves: {', '.join(recent_titles) or 'none'}. Priority concepts: {weak_str}."


def call_groq(prompt: str, conn=None, ttl_hours: float = 168.0) -> str:
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return ""
    model = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    cache_key = hashlib.sha256(f"{model}:{prompt}".encode("utf-8")).hexdigest()

    if conn is not None:
        cached = conn.execute(
            "SELECT response, created_at FROM llm_cache WHERE cache_key = ?", (cache_key,)
        ).fetchone()
        if cached and (time.time() - cached["created_at"]) < ttl_hours * 3600:
            return cached["response"]

    try:
        resp = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": "You are a concise DSA interview coach."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.4,
                "max_tokens": 220,
            },
            timeout=15,
        )
        resp.raise_for_status()
        text = resp.json()["choices"][0]["message"]["content"].strip()
        if conn is not None and text:
            conn.execute(
                "INSERT OR REPLACE INTO llm_cache (cache_key, response, created_at) VALUES (?, ?, ?)",
                (cache_key, text, time.time()),
            )
            conn.commit()
        return text
    except Exception as e:
        return f"(Groq unavailable: {e})"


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


def fetch_leetcode_recent_ac(username: str, limit: int = 20):
    query = """
    query($username: String!, $limit: Int!) {
      recentAcSubmissionList(username: $username, limit: $limit) {
        title
        titleSlug
        timestamp
      }
    }
    """
    resp = requests.post(
        "https://leetcode.com/graphql",
        json={"query": query, "variables": {"username": username, "limit": limit}},
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json().get("data", {}).get("recentAcSubmissionList") or []


def sync_leetcode(conn, catalog, dry_run: bool = False):
    username = os.getenv("LEETCODE_USERNAME", "dev_adijha")
    by_slug = {p["slug"]: p for p in catalog}
    recent = fetch_leetcode_recent_ac(username)
    today = dt.date.today().isoformat()
    newly_solved_today = []

    for sub in recent:
        slug = sub["titleSlug"]
        ts = float(sub["timestamp"])
        existing = conn.execute("SELECT 1 FROM solved WHERE slug = ?", (slug,)).fetchone()

        if not existing:
            conn.execute(
                "INSERT INTO solved (slug, solved_at, source) VALUES (?, ?, 'leetcode')",
                (slug, ts),
            )
            if slug in by_slug:
                for c in by_slug[slug]["concepts"]:
                    row = conn.execute(
                        "SELECT stability, last_practiced FROM concepts WHERE name = ?", (c,)
                    ).fetchone()
                    if row:
                        new_stab = min(180.0, row["stability"] * 1.8)
                        new_last = max(row["last_practiced"], ts)
                        conn.execute(
                            "UPDATE concepts SET stability = ?, last_practiced = ?, skips = 0 WHERE name = ?",
                            (new_stab, new_last, c),
                        )
                conn.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES ('last_solved_slug', ?)",
                    (slug,),
                )

        slate_row = conn.execute(
            "SELECT status FROM daily_slate WHERE date = ? AND slug = ?", (today, slug)
        ).fetchone()
        if slate_row and slate_row["status"] == "pending":
            conn.execute(
                "UPDATE daily_slate SET status = 'solved' WHERE date = ? AND slug = ?",
                (today, slug),
            )
            newly_solved_today.append(by_slug.get(slug, {"title": sub["title"], "slug": slug}))

    conn.commit()
    print(f"Synced {len(recent)} recent AC submissions for {username}.")
    if newly_solved_today:
        titles = ", ".join(p["title"] for p in newly_solved_today)
        msg = f"Solved on LeetCode: {titles}\nConcept stability updated and skip counters reset."
        send_whatsapp(msg, dry_run=dry_run)


def concept_need(row, now: float) -> tuple[float, float]:
    days_since = 30.0 if row["last_practiced"] <= 0 else max(0.0, (now - row["last_practiced"]) / 86400.0)
    retrievability = math.exp(-days_since / max(1.0, row["stability"]))
    need = (1.0 - retrievability) + 0.65 * row["skips"]
    return need, retrievability


def rollup_previous_skips(conn, catalog, today: str):
    by_slug = {p["slug"]: p for p in catalog}
    pending = conn.execute(
        "SELECT date, slug FROM daily_slate WHERE date < ? AND status = 'pending'", (today,)
    ).fetchall()
    for row in pending:
        conn.execute(
            "UPDATE daily_slate SET status = 'skipped' WHERE date = ? AND slug = ?",
            (row["date"], row["slug"]),
        )
        prob = by_slug.get(row["slug"])
        if prob:
            for c in prob["concepts"]:
                conn.execute("UPDATE concepts SET skips = skips + 1 WHERE name = ?", (c,))
    conn.commit()


def score_problem(prob, need_map, prefer_medium=True, step_down=False):
    tags = prob.get("concepts", [])
    if not tags:
        return 0.0
    max_need = max(need_map.get(c, 0.5) for c in tags)
    avg_need = sum(need_map.get(c, 0.5) for c in tags) / len(tags)
    diff = prob["difficulty"]
    if step_down:
        diff_bonus = {"Easy": 2.5, "Medium": 2.0, "Hard": 0.5}.get(diff, 1.0)
    elif prefer_medium:
        diff_bonus = DIFF_WEIGHT.get(diff, 1.0)
    else:
        diff_bonus = 1.0
    curriculum_bias = max(0.0, 1.0 - prob["order"] / 2000.0)
    return (0.7 * max_need + 0.3 * avg_need) * diff_bonus + curriculum_bias


def generate_daily_slate(conn, catalog, dry_run: bool = False):
    today = dt.date.today().isoformat()
    existing = conn.execute("SELECT * FROM daily_slate WHERE date = ?", (today,)).fetchall()
    if existing:
        print(f"Slate for {today} already exists ({len(existing)} problems).")
        if not dry_run:
            return

    rollup_previous_skips(conn, catalog, today)
    now = time.time()
    solved_slugs = {r["slug"] for r in conn.execute("SELECT slug FROM solved").fetchall()}
    by_slug = {p["slug"]: p for p in catalog}

    concept_rows = conn.execute("SELECT * FROM concepts").fetchall()
    need_map, retr_map, skip_map = {}, {}, {}
    for r in concept_rows:
        need, retr = concept_need(r, now)
        need_map[r["name"]] = need
        retr_map[r["name"]] = retr
        skip_map[r["name"]] = r["skips"]

    unsolved = [p for p in catalog if p["slug"] not in solved_slugs]
    chosen = []
    chosen_slugs = set()

    # Slot 1: Progressive follow-up from the last solved problem (prioritizing Medium)
    last_row = conn.execute("SELECT value FROM meta WHERE key = 'last_solved_slug'").fetchone()
    if last_row and last_row["value"] in by_slug:
        last_prob = by_slug[last_row["value"]]
        last_tags = set(last_prob["concepts"])
        followups = [
            p for p in unsolved
            if last_tags.intersection(p["concepts"]) and p["order"] > last_prob["order"] - 50
        ]
        if followups:
            followups.sort(
                key=lambda p: (
                    len(last_tags.intersection(p["concepts"])) * DIFF_WEIGHT.get(p["difficulty"], 1.0),
                    -abs(p["order"] - last_prob["order"]),
                ),
                reverse=True,
            )
            p1 = followups[0]
            chosen.append(("follow-up", p1))
            chosen_slugs.add(p1["slug"])

    # Slot 2 (and Slot 3 if forced): Highest-need / most-skipped concepts
    top_skipped = sorted(skip_map.items(), key=lambda x: x[1], reverse=True)
    forced_concept = top_skipped[0][0] if top_skipped and top_skipped[0][1] >= 2 else None
    step_down = bool(forced_concept and skip_map[forced_concept] >= 3)

    candidates = [p for p in unsolved if p["slug"] not in chosen_slugs]
    if forced_concept:
        forced_pool = [p for p in candidates if forced_concept in p["concepts"]]
        if forced_pool:
            forced_pool.sort(key=lambda p: score_problem(p, need_map, True, step_down), reverse=True)
            p2 = forced_pool[0]
            chosen.append((f"focus:{forced_concept}", p2))
            chosen_slugs.add(p2["slug"])

    # Dynamic Revision slot: ONLY if a practiced concept's retrievability < DECAY_THRESHOLD
    decaying = [
        (c, retr_map[c])
        for c in retr_map
        if retr_map[c] < DECAY_THRESHOLD
        and conn.execute("SELECT last_practiced FROM concepts WHERE name = ?", (c,)).fetchone()["last_practiced"] > 0
    ]
    if decaying:
        decaying.sort(key=lambda x: x[1])
        weak_concept = decaying[0][0]
        rev_pool = [p for p in catalog if p["slug"] in solved_slugs and weak_concept in p["concepts"]]
        if rev_pool:
            rev_pool.sort(key=lambda p: DIFF_WEIGHT.get(p["difficulty"], 1.0), reverse=True)
            pr = rev_pool[0]
            if pr["slug"] not in chosen_slugs:
                chosen.append((f"revise:{weak_concept}", pr))
                chosen_slugs.add(pr["slug"])

    # Fill remaining slots up to 3 with progressive Medium-prioritized SpacedDSA problems
    while len(chosen) < 3:
        rem = [p for p in unsolved if p["slug"] not in chosen_slugs]
        if not rem:
            break
        if forced_concept and len(chosen) < 2:
            pool = [p for p in rem if forced_concept in p["concepts"]] or rem
        else:
            pool = rem
        pool.sort(key=lambda p: score_problem(p, need_map, True, step_down), reverse=True)
        pick = pool[0]
        chosen.append(("progressive", pick))
        chosen_slugs.add(pick["slug"])

    if not dry_run:
        for slot_type, p in chosen:
            conn.execute(
                "INSERT OR IGNORE INTO daily_slate (date, slug, slot_type, status) VALUES (?, ?, ?, 'pending')",
                (today, p["slug"], slot_type),
            )
        conn.commit()

    # Build WhatsApp message
    missed = [c for c, s in top_skipped[:3] if s > 0]
    lines = [f"*SpacedDSA Daily Slate ({today})*", "Pick at least 1 (solving all 3 boosts mastery):"]
    for i, (slot_type, p) in enumerate(chosen, 1):
        tags = ", ".join(p["concepts"][:3])
        lines.append(f"\n{i}. *{p['title']}* [{p['difficulty']}] ({slot_type})\n   Topics: {tags}\n   {p['leetcode_url']}")

    if missed:
        ctx = build_llm_context(conn, catalog)
        refresher = call_groq(
            f"{ctx}\nSkipped concepts: {', '.join(missed)}. "
            "Give a 2-sentence ultra-concise pattern reminder to help them start today's problem.",
            conn=conn,
            ttl_hours=168.0,
        )
        lines.append(f"\n*Skipped Concepts Alert:* {', '.join(missed)}")
        if refresher:
            lines.append(f"Tip: {refresher}")

    send_whatsapp("\n".join(lines), dry_run=dry_run)


def log_stuck(conn, catalog, note: str):
    today = dt.date.today().isoformat()
    slate = conn.execute("SELECT slug FROM daily_slate WHERE date = ? AND status = 'pending'", (today,)).fetchall()
    by_slug = {p["slug"]: p for p in catalog}
    concepts = set()
    for r in slate:
        conn.execute("UPDATE daily_slate SET note = ? WHERE date = ? AND slug = ?", (note, today, r["slug"]))
        if r["slug"] in by_slug:
            for c in by_slug[r["slug"]]["concepts"]:
                concepts.add(c)
                conn.execute("UPDATE concepts SET stability = MAX(2.0, stability * 0.5) WHERE name = ?", (c,))
    conn.commit()

    ctx = build_llm_context(conn, catalog)
    advice = call_groq(
        f"{ctx}\nUser is stuck on today's DSA problems ({', '.join(r['slug'] for r in slate)}). "
        f"Concepts: {', '.join(concepts)}. Note: '{note}'. "
        "Give a 3-line hint without spoiling the full code, and name 1 easier prerequisite pattern to review.",
        conn=conn,
        ttl_hours=72.0,
    )
    print(advice or "Logged stuck note and reduced concept stability.")


def send_reminder(conn, catalog, dry_run: bool = False):
    sync_leetcode(conn, catalog, dry_run=dry_run)
    today = dt.date.today().isoformat()
    rows = conn.execute("SELECT slug, slot_type, status FROM daily_slate WHERE date = ?", (today,)).fetchall()
    if not rows:
        print(f"No slate found for {today}.")
        return
    if any(r["status"] == "solved" for r in rows):
        print("Daily target already met; skipping reminder.")
        return
    by_slug = {p["slug"]: p for p in catalog}
    lines = [f"*SpacedDSA Reminder ({today})*", "You haven't solved a problem from today's slate yet:"]
    for i, r in enumerate(rows, 1):
        p = by_slug.get(r["slug"])
        if p:
            lines.append(f"{i}. *{p['title']}* [{p['difficulty']}] - {p['leetcode_url']}")
    send_whatsapp("\n".join(lines), dry_run=dry_run)


def print_stats(conn):
    now = time.time()
    rows = conn.execute("SELECT * FROM concepts").fetchall()
    scored = []
    for r in rows:
        need, retr = concept_need(r, now)
        scored.append((need, retr, r["skips"], r["stability"], r["name"]))
    scored.sort(reverse=True)
    print("Top 10 Highest-Need Concepts:")
    for need, retr, skips, stab, name in scored[:10]:
        print(f"  {name:25s} | need={need:.2f} | retr={retr:.2f} | skips={skips} | stab={stab:.1f}d")


def main():
    load_env()
    parser = argparse.ArgumentParser(description="SpacedDSA Progressive Daemon")
    parser.add_argument("--sync", action="store_true", help="Sync recent LeetCode AC submissions")
    parser.add_argument("--daily", action="store_true", help="Generate and send today's 3-problem slate")
    parser.add_argument("--remind", action="store_true", help="Remind via WhatsApp if no daily problem is solved yet")
    parser.add_argument("--stuck", type=str, help="Log where you are stuck on today's slate")
    parser.add_argument("--stats", action="store_true", help="Show top avoided/decaying concepts")
    parser.add_argument("--dry-run", action="store_true", help="Preview without sending WhatsApp or saving slate")
    args = parser.parse_args()

    catalog = load_catalog()
    conn = get_db()
    seed_concepts(conn, catalog)

    if args.sync:
        sync_leetcode(conn, catalog, dry_run=args.dry_run)
    if args.daily:
        generate_daily_slate(conn, catalog, dry_run=args.dry_run)
    if args.remind:
        send_reminder(conn, catalog, dry_run=args.dry_run)
    if args.stuck:
        log_stuck(conn, catalog, args.stuck)
    if args.stats:
        print_stats(conn)
    if not any([args.sync, args.daily, args.remind, args.stuck, args.stats]):
        parser.print_help()


if __name__ == "__main__":
    main()
