"""Groq LLM client with SQLite response caching and compact state context."""

import datetime as dt
import hashlib
import math
import os
import time
import requests


def _need_for_ctx(row, now: float) -> float:
    days_since = 30.0 if row["last_practiced"] <= 0 else max(0.0, (now - row["last_practiced"]) / 86400.0)
    retr = math.exp(-days_since / max(1.0, row["stability"]))
    return (1.0 - retr) + 0.65 * row["skips"]


def build_llm_context(conn, catalog) -> str:
    """Build a compact state snapshot (recent solves + weak concepts) without full chat history."""
    by_slug = {p["slug"]: p for p in catalog}
    recent = conn.execute("SELECT slug FROM solved ORDER BY solved_at DESC LIMIT 5").fetchall()
    recent_titles = [by_slug[r["slug"]]["title"] if r["slug"] in by_slug else r["slug"] for r in recent]

    now = time.time()
    rows = conn.execute("SELECT * FROM concepts").fetchall()
    weak = sorted(
        ((_need_for_ctx(r, now), r["skips"], r["stability"], r["name"]) for r in rows if r["skips"] > 0 or r["last_practiced"] > 0),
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
