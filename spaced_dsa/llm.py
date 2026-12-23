"""Groq LLM client with SQLite response caching and compact state context."""

import datetime as dt
import hashlib
import json
import math
import os
import time
import requests

from spaced_dsa import catalog as cat_mod
from spaced_dsa import config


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


def call_groq(prompt: str, conn=None, ttl_hours: float = 168.0, json_mode: bool = False) -> str:
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return ""
    model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
    cache_key = hashlib.sha256(f"{model}:json={json_mode}:{prompt}".encode("utf-8")).hexdigest()

    if conn is not None:
        cached = conn.execute(
            "SELECT response, created_at FROM llm_cache WHERE cache_key = ?", (cache_key,)
        ).fetchone()
        if cached and (time.time() - cached["created_at"]) < ttl_hours * 3600:
            return cached["response"]

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a concise DSA interview coach."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.0 if json_mode else 0.4,
        "max_tokens": 220,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    try:
        resp = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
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


SHORT_ALIASES = {
    "dp": "Dynamic Programming",
    "bst": "Binary Search Tree",
    "ll": "Linked List",
    "mst": "Minimum Spanning Tree",
    "kmp": "Knuth–Morris–Pratt Algorithm",
    "bit": "Binary Indexed Tree",
    "fenwick": "Binary Indexed Tree",
    "dsu": "Union-Find",
    "union find": "Union-Find",
    "disjoint set": "Union-Find",
    "pq": "Heap (Priority Queue)",
    "heap": "Heap (Priority Queue)",
    "priority queue": "Heap (Priority Queue)",
    "topo": "Topological Sort",
    "dijkstra": "Dijkstra's Algorithm",
    "bellman ford": "Bellman–Ford Algorithm",
    "floyd warshall": "Floyd–Warshall Algorithm",
}


def _fallback_parse_query(text: str, valid_concepts: set[str]) -> dict:
    low = text.lower()
    is_coach = any(k in low for k in ("stuck", "hint", "explain", "how does", "how do", "why ", "what is")) or text.strip().endswith("?")
    is_rec = any(k in low for k in ("problem", "question", "give me", "suggest", "practice", "solve", "/next", "/problem", "revise", "revisit"))
    diff = None
    for d in ("Easy", "Medium", "Hard"):
        if d.lower() in low:
            diff = d
            break
    topics = []
    for k, v in SHORT_ALIASES.items():
        if k in low and v in valid_concepts and v not in topics:
            topics.append(v)
    for c in sorted(valid_concepts, key=len, reverse=True):
        if c.lower() in low and c not in topics:
            # Skip broader substring (e.g. "Stack") if a more specific topic ("Monotonic Stack") already matched
            if not any(c.lower() in existing.lower() for existing in topics):
                topics.append(c)
    include_solved = any(k in low for k in ("revise", "revisit", "solved before", "revision"))
    intent = "coach" if is_coach else ("recommend" if (is_rec or topics or diff) else "coach")
    return {
        "intent": intent,
        "topics": topics[:3],
        "difficulty": diff,
        "include_solved": include_solved,
    }


def parse_telegram_query(text: str, catalog: list[dict], conn=None) -> dict:
    """Parse free-text Telegram query into structured constraints using Groq JSON mode with deterministic fallback."""
    valid_concepts = set(config.CONCEPT_TIERS.keys()) | {c for p in catalog for c in p.get("concepts", [])}
    fallback = _fallback_parse_query(text, valid_concepts)
    # Deterministic coach override for explicit help/stuck/conceptual questions
    if fallback["intent"] == "coach" and any(k in text.lower() for k in ("stuck", "hint", "explain", "how does", "how do", "why ")):
        return {"intent": "coach", "topics": fallback["topics"], "difficulty": None, "include_solved": False}

    concept_list = ", ".join(sorted(config.CONCEPT_TIERS.keys()))
    prompt = (
        f"Classify this DSA student message into strict JSON: {json.dumps(text)}\n"
        "Schema:\n"
        '{"intent": "recommend" or "coach", "topics": [canonical topic strings], "difficulty": "Easy"|"Medium"|"Hard"|null, "include_solved": boolean}\n'
        "Rules:\n"
        '- Use "recommend" if asking for a problem/question OR typing a standalone topic/difficulty like "union find", "monotonic stack", "sliding window problem", "easy graph".\n'
        '- Use "coach" ONLY if asking for a hint, conceptual explanation ("how does..."), or saying they are stuck.\n'
        '- Set "include_solved": true ONLY if explicitly asking to revise/revisit a previously solved problem.\n'
        '- Return ONLY the most specific matching topic (e.g. ["Monotonic Stack"], NOT ["Monotonic Stack", "Stack"]).\n'
        f"- Map topics ONLY to these canonical names: {concept_list}"
    )
    raw = call_groq(prompt, conn=conn, ttl_hours=168.0, json_mode=True)
    if not raw or raw.startswith("(Groq unavailable"):
        return fallback
    try:
        parsed = json.loads(raw)
        intent = parsed.get("intent") if parsed.get("intent") in ("recommend", "coach") else fallback["intent"]
        diff = parsed.get("difficulty") if parsed.get("difficulty") in ("Easy", "Medium", "Hard") else fallback["difficulty"]
        raw_topics = parsed.get("topics") or []
        norm_topics = [cat_mod.normalize_concept(t) for t in raw_topics if isinstance(t, str)]
        topics = [t for t in norm_topics if t in valid_concepts]
        if not topics:
            topics = fallback["topics"]
        if len(topics) > 1:
            topics = [t for t in topics if not any(t != o and t.lower() in o.lower() for o in topics)]
        if topics and intent == "coach" and fallback["intent"] == "recommend":
            intent = "recommend"
        return {
            "intent": intent,
            "topics": topics[:3],
            "difficulty": diff,
            "include_solved": bool(parsed.get("include_solved", fallback["include_solved"])),
        }
    except Exception:
        return fallback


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
