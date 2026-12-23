"""LeetCode GraphQL sync and historical backfill."""

import datetime as dt
import os
import time
import requests

from spaced_dsa import notifier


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
    slugs = fetch_all_solved_slugs()
    used_full = bool(slugs)
    if not slugs:
        username = os.getenv("LEETCODE_USERNAME", "dev_adijha")
        slugs = [s["titleSlug"] for s in fetch_leetcode_recent_ac(username, limit=20)]

    now = time.time()
    added = 0
    for slug in slugs:
        if not conn.execute("SELECT 1 FROM solved WHERE slug = ?", (slug,)).fetchone():
            conn.execute(
                "INSERT INTO solved (slug, solved_at, source) VALUES (?, ?, ?)",
                (slug, now, "backfill" if used_full else "leetcode_recent"),
            )
            added += 1
            if slug in by_slug:
                for c in by_slug[slug]["concepts"]:
                    conn.execute(
                        "UPDATE concepts SET last_practiced = MAX(last_practiced, ?) WHERE name = ?",
                        (now, c),
                    )
    conn.commit()
    mode = "full LEETCODE_SESSION" if used_full else "public recent-20 (set LEETCODE_SESSION in .env for full history)"
    print(f"Backfilled {added} newly recorded solves ({len(slugs)} fetched via {mode}).")


def sync_leetcode(conn, catalog, dry_run: bool = False):
    username = os.getenv("LEETCODE_USERNAME", "dev_adijha")
    by_slug = {p["slug"]: p for p in catalog}
    recent = fetch_leetcode_recent_ac(username)
    today = dt.date.today().isoformat()
    newly_solved = []

    for sub in recent:
        slug = sub["titleSlug"]
        ts = float(sub["timestamp"])
        existing = conn.execute("SELECT 1 FROM solved WHERE slug = ?", (slug,)).fetchone()

        if not existing:
            conn.execute(
                "INSERT INTO solved (slug, solved_at, source) VALUES (?, ?, 'leetcode')",
                (slug, ts),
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

    conn.commit()
    print(f"Synced {len(recent)} recent AC submissions for {username}.")
    if newly_solved:
        titles = ", ".join(p["title"] for p in newly_solved)
        notifier.send_whatsapp(f"Solved: {titles}", dry_run=dry_run)

        base_url = os.getenv("FEEDBACK_BASE_URL", "").strip().rstrip("/")
        labels = ["Effortless", "Minor Debug", "Struggled Solo", "Needed Hint", "Looked at Solution"]
        for p in newly_solved:
            if base_url:
                opts = "\n".join(f"{i}. {labels[i-1]} — {base_url}/rate?s={p['slug']}&r={i}" for i in range(1, 6))
                msg = f"*{p['title']}* — How did it go?\n\n{opts}"
            else:
                opts = "\n".join(f"{i}. {labels[i-1]}" for i in range(1, 6))
                msg = f"*{p['title']}* — How did it go?\n\n{opts}\n\nReply with *1–5*."
            notifier.send_whatsapp(msg, dry_run=dry_run)
