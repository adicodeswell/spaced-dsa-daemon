"""LeetCode GraphQL sync and historical backfill."""

import datetime as dt
import os
import time
import requests

from spaced_dsa import catalog as cat_mod
from spaced_dsa import llm, notifier, scheduler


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


def fetch_question_details(slug: str) -> dict | None:
    """Fetch metadata for an unknown LeetCode problem so it can be added to problems.json."""
    query = """
    query($titleSlug: String!) {
      question(titleSlug: $titleSlug) {
        title
        titleSlug
        difficulty
        acRate
        isPaidOnly
        topicTags { name }
      }
    }
    """
    try:
        resp = requests.post(
            "https://leetcode.com/graphql",
            json={"query": query, "variables": {"titleSlug": slug}},
            timeout=10,
        )
        resp.raise_for_status()
        q = resp.json().get("data", {}).get("question")
        if not q:
            return None
        return {
            "slug": q["titleSlug"],
            "title": q["title"],
            "difficulty": q["difficulty"],
            "ac_rate": round(float(q.get("acRate", 50.0)), 1),
            "paid_only": bool(q.get("isPaidOnly", False)),
            "concepts": [t["name"] for t in q.get("topicTags", [])],
        }
    except Exception:
        return None


def fetch_all_solved_slugs() -> list[str]:
    """Fetch full AC history when LEETCODE_SESSION is configured; otherwise empty."""
    session = os.getenv("LEETCODE_SESSION", "").strip()
    if not session:
        return []
    cookies = {"LEETCODE_SESSION": session}
    csrf = os.getenv("LEETCODE_CSRF_TOKEN", "").strip()
    if csrf:
        cookies["csrftoken"] = csrf
    headers = {"Referer": "https://leetcode.com/problemset/"}
    if csrf:
        headers["x-csrftoken"] = csrf

    solved = []
    skip = 0
    limit = 500
    query = """
    query($categorySlug: String, $limit: Int, $skip: Int, $filters: QuestionListFilterInput) {
      problemsetQuestionList: questionList(categorySlug: $categorySlug, limit: $limit, skip: $skip, filters: $filters) {
        total: totalNum
        questions: data { titleSlug }
      }
    }
    """
    while True:
        resp = requests.post(
            "https://leetcode.com/graphql",
            json={"query": query, "variables": {"categorySlug": "", "skip": skip, "limit": limit, "filters": {"status": "AC"}}},
            cookies=cookies,
            headers=headers,
            timeout=20,
        )
        resp.raise_for_status()
        ql = resp.json()["data"]["problemsetQuestionList"]
        batch = [q["titleSlug"] for q in ql["questions"]]
        if not batch:
            break
        solved.extend(batch)
        skip += len(batch)
        if skip >= ql["total"]:
            break
    return solved


def backfill_leetcode(conn, catalog):
    by_slug = {p["slug"]: p for p in catalog}
    username = os.getenv("LEETCODE_USERNAME", "dev_adijha")
    slugs = fetch_all_solved_slugs()
    used_full = bool(slugs)
    recent_ac = fetch_leetcode_recent_ac(username, limit=20)
    if not slugs:
        slugs = [s["titleSlug"] for s in recent_ac]

    now = time.time()
    # Stamp older historical solves at 75 days ago so stale topics (2-3+ months untouched) surface for practice;
    # then overlay exact timestamps from recent AC submissions so active topics stay fresh.
    backfill_ts = now - 75 * 86400 if used_full else now
    added = 0
    for slug in slugs:
        if not conn.execute("SELECT 1 FROM solved WHERE slug = ?", (slug,)).fetchone():
            conn.execute(
                "INSERT INTO solved (slug, solved_at, source) VALUES (?, ?, ?)",
                (slug, backfill_ts, "backfill" if used_full else "leetcode_recent"),
            )
            added += 1
            if slug in by_slug:
                for c in by_slug[slug]["concepts"]:
                    conn.execute(
                        "UPDATE concepts SET last_practiced = MAX(last_practiced, ?) WHERE name = ?",
                        (backfill_ts, c),
                    )
    for sub in recent_ac:
        slug = sub["titleSlug"]
        ts = float(sub["timestamp"])
        conn.execute("UPDATE solved SET solved_at = MAX(solved_at, ?) WHERE slug = ?", (ts, slug))
        if slug in by_slug:
            for c in by_slug[slug]["concepts"]:
                conn.execute(
                    "UPDATE concepts SET last_practiced = MAX(last_practiced, ?) WHERE name = ?",
                    (ts, c),
                )
    conn.commit()
    mode = "full LEETCODE_SESSION" if used_full else "public recent-20 (set LEETCODE_SESSION in .env for full history)"
    print(f"Backfilled {added} newly recorded solves ({len(slugs)} fetched via {mode}).")


def sync_leetcode(conn, catalog, dry_run: bool = False):
    username = os.getenv("LEETCODE_USERNAME", "dev_adijha")
    by_slug = {p["slug"]: p for p in catalog}
    recent = fetch_leetcode_recent_ac(username)
    today = dt.date.today().isoformat()
    now = time.time()
    last_sync_row = conn.execute("SELECT value FROM meta WHERE key = 'last_sync_at'").fetchone()
    re_solve_cutoff = float(last_sync_row["value"]) - 60.0 if last_sync_row and last_sync_row["value"] else now - 3600.0
    newly_solved = []

    for sub in recent:
        slug = sub["titleSlug"]
        ts = float(sub["timestamp"])
        existing = conn.execute("SELECT solved_at FROM solved WHERE slug = ?", (slug,)).fetchone()
        is_new_solve = existing is None
        is_recent_resolve = existing is not None and ts > (existing["solved_at"] or 0.0) + 60.0 and ts >= re_solve_cutoff

        if is_new_solve or is_recent_resolve:
            if slug not in by_slug:
                details = fetch_question_details(slug)
                if details:
                    added_prob = cat_mod.add_problem_if_missing(catalog, details)
                    if added_prob:
                        by_slug[slug] = added_prob
                        for c in added_prob["concepts"]:
                            conn.execute("INSERT OR IGNORE INTO concepts (name) VALUES (?)", (c,))
            if is_new_solve:
                conn.execute(
                    "INSERT INTO solved (slug, solved_at, source) VALUES (?, ?, 'leetcode')",
                    (slug, ts),
                )
            else:
                conn.execute(
                    "UPDATE solved SET solved_at = ?, source = 'leetcode' WHERE slug = ?",
                    (ts, slug),
                )
            newly_solved.append(by_slug.get(slug, {"title": sub["title"], "slug": slug}))
            if slug in by_slug:
                for c in by_slug[slug]["concepts"]:
                    row = conn.execute(
                        "SELECT stability, last_practiced FROM concepts WHERE name = ?", (c,)
                    ).fetchone()
                    if row:
                        new_last = max(row["last_practiced"], ts)
                        conn.execute(
                            "UPDATE concepts SET last_practiced = ?, skips = 0 WHERE name = ?",
                            (new_last, c),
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

    if not dry_run:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('last_sync_at', ?)", (str(now),))
    conn.commit()
    print(f"Synced {len(recent)} recent AC submissions for {username}.")
    if newly_solved:
        _queue_groq_followups(conn, catalog, newly_solved[-1]["slug"])
        streak, total_xp = 0, 0
        for p in newly_solved:
            streak, total_xp = scheduler.award_streak_and_xp(conn, p, today=today)
        titles = ", ".join(p["title"] for p in newly_solved)
        notifier.send_whatsapp(f"Solved: {titles}\nStreak: {streak}d | XP: {total_xp}", dry_run=dry_run)

        base_url = os.getenv("FEEDBACK_BASE_URL", "").strip().rstrip("/")
        labels = ["Effortless", "Minor Debug", "Struggled Solo", "Needed Hint", "Looked at Solution"]
        for p in newly_solved:
            if notifier.send_telegram_feedback(p["slug"], p["title"], dry_run=dry_run):
                continue
            if base_url:
                opts = "\n".join(f"{i}. {labels[i-1]} — {base_url}/rate?s={p['slug']}&r={i}" for i in range(1, 6))
                msg = f"*{p['title']}* — How did it go?\n\n{opts}"
            else:
                opts = "\n".join(f"{i}. {labels[i-1]}" for i in range(1, 6))
                msg = f"*{p['title']}* — How did it go?\n\n{opts}\n\nReply with *1–5*."
            msg_sid = notifier.send_whatsapp(msg, dry_run=dry_run)
            if isinstance(msg_sid, str) and msg_sid and not dry_run:
                conn.execute(
                    "INSERT OR REPLACE INTO feedback_prompts (message_sid, slug, created_at) VALUES (?, ?, ?)",
                    (msg_sid, p["slug"], time.time()),
                )
        conn.commit()
        scheduler.check_and_replenish_slate(conn, catalog, dry_run=dry_run)
    poll_telegram_callbacks(conn, catalog, dry_run=dry_run)
    poll_twilio_replies(conn, catalog, dry_run=dry_run)


def _queue_groq_followups(conn, catalog, solved_slug: str):
    """Ask Groq to pick 2 progressive follow-up slugs for a newly solved problem."""
    by_slug = {p["slug"]: p for p in catalog}
    prob = by_slug.get(solved_slug)
    if not prob:
        return
    solved_set = {r["slug"] for r in conn.execute("SELECT slug FROM solved").fetchall()}
    tags = set(prob.get("concepts", []))
    unlocked = scheduler.compute_unlocked_tier(conn)
    candidates = [
        p for p in catalog
        if p["slug"] not in solved_set
        and scheduler.is_problem_allowed(p, unlocked)
        and tags.intersection(p.get("concepts", []))
    ][:12]
    if not candidates:
        return
    cand_list = ", ".join(f"{p['slug']} ({p['difficulty']})" for p in candidates)
    resp = llm.call_groq(
        f"User just solved '{prob['title']}' ({prob['difficulty']}, topics: {', '.join(tags)}). "
        f"Pick up to 2 progressive follow-up slugs in order from: {cand_list}. "
        "Reply ONLY with comma-separated slugs, nothing else.",
        conn=conn,
        ttl_hours=168.0,
    )
    cand_slugs = {p["slug"] for p in candidates}
    picked = [s.strip().strip("`*") for s in resp.split(",") if s.strip().strip("`*") in cand_slugs][:2]
    if not picked:
        picked = [p["slug"] for p in candidates[:2]]
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('followup_queue', ?)", (",".join(picked),))
    conn.commit()


def poll_telegram_callbacks(conn, catalog, dry_run: bool = False):
    """Poll Telegram getUpdates for clickable inline-button ratings (rate:<slug>:<1-5>)."""
    if dry_run:
        return
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not bot_token:
        return
    row = conn.execute("SELECT value FROM meta WHERE key = 'telegram_update_offset'").fetchone()
    offset = int(row["value"]) if row and row["value"] else 0
    try:
        resp = requests.get(
            f"https://api.telegram.org/bot{bot_token}/getUpdates",
            params={"offset": offset, "timeout": 1},
            timeout=10,
        )
        if resp.status_code >= 300:
            return
        updates = resp.json().get("result", [])
    except Exception:
        return

    max_id = offset - 1
    for upd in updates:
        uid = upd.get("update_id", 0)
        if uid > max_id:
            max_id = uid
        msg_obj = upd.get("message")
        if msg_obj and msg_obj.get("text"):
            text = msg_obj["text"].strip()
            chat_id = msg_obj["chat"]["id"]
            if text and not text.startswith("/start"):
                parsed = llm.parse_telegram_query(text, catalog, conn=conn)
                if parsed["intent"] == "recommend":
                    pick = scheduler.pick_next_problem_for_user(
                        conn,
                        catalog,
                        topics=parsed["topics"] or None,
                        difficulty=parsed["difficulty"],
                        include_solved=parsed["include_solved"],
                    )
                    if pick:
                        tags = ", ".join(pick["concepts"][:3])
                        url = pick.get("leetcode_url") or f"https://leetcode.com/problems/{pick['slug']}/"
                        reply = f"[{pick['title']}]({url}) · `{pick['difficulty']}`\n_{tags}_"
                    else:
                        filt = " ".join(filter(None, [parsed["difficulty"], ", ".join(parsed["topics"])])) or "matching"
                        reply = f"No {'solved' if parsed['include_solved'] else 'unsolved'} {filt} problems left in your catalog."
                else:
                    ctx = llm.build_llm_context(conn, catalog)
                    reply = llm.call_groq(
                        f"{ctx}\nUser message from Telegram: '{text}'. "
                        "Give a concise, helpful 3-line DSA hint or answer without spoiling full code.",
                        conn=conn,
                        ttl_hours=24.0,
                    )
                if reply:
                    try:
                        r = requests.post(
                            f"https://api.telegram.org/bot{bot_token}/sendMessage",
                            json={"chat_id": chat_id, "text": reply, "parse_mode": "Markdown"},
                            timeout=5,
                        )
                        if r.status_code >= 300:
                            requests.post(
                                f"https://api.telegram.org/bot{bot_token}/sendMessage",
                                json={"chat_id": chat_id, "text": reply},
                                timeout=5,
                            )
                    except Exception as e:
                        print(f"Telegram reply error: {e}")
        cb = upd.get("callback_query")
        if not cb:
            continue
        data = cb.get("data", "")
        if data.startswith("rate:"):
            parts = data.split(":", 2)
            if len(parts) == 3 and parts[2] in ("1", "2", "3", "4", "5"):
                slug, rating = parts[1], int(parts[2])
                scheduler.rate_problem(conn, catalog, slug, rating)
                labels = {1: "Effortless", 2: "Minor Debug", 3: "Struggled Solo", 4: "Needed Hint", 5: "Looked at Solution"}
                chat_id = (cb.get("message") or {}).get("chat", {}).get("id") or os.getenv("TELEGRAM_CHAT_ID", "").strip()
                msg_id = (cb.get("message") or {}).get("message_id")
                try:
                    requests.post(
                        f"https://api.telegram.org/bot{bot_token}/answerCallbackQuery",
                        json={"callback_query_id": cb["id"], "text": f"Saved {rating}/5 ({labels[rating]})!"},
                        timeout=5,
                    )
                    if chat_id and msg_id:
                        requests.post(
                            f"https://api.telegram.org/bot{bot_token}/editMessageReplyMarkup",
                            json={"chat_id": chat_id, "message_id": msg_id, "reply_markup": {"inline_keyboard": []}},
                            timeout=5,
                        )
                    if chat_id:
                        requests.post(
                            f"https://api.telegram.org/bot{bot_token}/sendMessage",
                            json={"chat_id": chat_id, "text": f"Saved *{rating}/5 ({labels[rating]})* for `{slug}`.", "parse_mode": "Markdown"},
                            timeout=5,
                        )
                except Exception:
                    pass
    if updates:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('telegram_update_offset', ?)", (str(max_id + 1),))
        conn.commit()


def poll_twilio_replies(conn, catalog, dry_run: bool = False):
    """Poll Twilio inbound WhatsApp messages so 1-5 replies register without a public tunnel."""
    if dry_run:
        return
    sid = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    if not (sid and token):
        return
    try:
        resp = requests.get(
            f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json?PageSize=10",
            auth=(sid, token),
            timeout=10,
        )
        if resp.status_code >= 300:
            return
        msgs = resp.json().get("messages", [])
    except Exception:
        return

    seen_row = conn.execute("SELECT value FROM meta WHERE key = 'processed_inbound_sids'").fetchone()
    seen = set((seen_row["value"].split(",") if seen_row and seen_row["value"] else []))
    inbound = [m for m in msgs if m.get("direction") == "inbound" and m.get("sid") not in seen]
    for m in reversed(inbound):
        body = (m.get("body") or "").strip()
        seen.add(m["sid"])
        if body in ("1", "2", "3", "4", "5"):
            row = conn.execute("SELECT slug FROM solved ORDER BY solved_at DESC LIMIT 1").fetchone()
            if row:
                scheduler.rate_problem(conn, catalog, row["slug"], int(body))
    if inbound:
        trimmed = ",".join(list(seen)[-50:])
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('processed_inbound_sids', ?)", (trimmed,))
        conn.commit()
