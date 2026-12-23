"""SQLite persistence for concepts, solved history, daily slates, and LLM cache."""

import sqlite3
from pathlib import Path

from spaced_dsa import config


def get_db(db_path: Path | None = None):
    conn = sqlite3.connect(db_path or config.DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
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
            source TEXT DEFAULT 'leetcode',
            last_rating INTEGER DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS daily_slate (
            date TEXT,
            slug TEXT,
            slot_type TEXT,
            status TEXT DEFAULT 'pending',
            note TEXT DEFAULT '',
            rating INTEGER DEFAULT 0,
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
        CREATE TABLE IF NOT EXISTS feedback_prompts (
            message_sid TEXT PRIMARY KEY,
            slug TEXT,
            created_at REAL
        );
        """
    )
    for stmt in (
        "ALTER TABLE solved ADD COLUMN last_rating INTEGER DEFAULT 1",
        "ALTER TABLE daily_slate ADD COLUMN rating INTEGER DEFAULT 0",
    ):
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError:
            pass
    return conn


def seed_concepts(conn, catalog):
    names = {c for p in catalog for c in p.get("concepts", [])}
    for name in names:
        conn.execute("INSERT OR IGNORE INTO concepts (name) VALUES (?)", (name,))
    conn.commit()


def rollup_previous_skips(conn, catalog, today: str):
    by_slug = {p["slug"]: p for p in catalog}
    pending = conn.execute(
        "SELECT date, slug, slot_type FROM daily_slate WHERE date < ? AND status = 'pending'", (today,)
    ).fetchall()
    skipped_followup = False
    for row in pending:
        if row["slot_type"] == "follow-up":
            skipped_followup = True
        conn.execute(
            "UPDATE daily_slate SET status = 'skipped' WHERE date = ? AND slug = ?",
            (row["date"], row["slug"]),
        )
        prob = by_slug.get(row["slug"])
        if prob:
            for c in prob["concepts"]:
                conn.execute("UPDATE concepts SET skips = skips + 1 WHERE name = ?", (c,))
    if skipped_followup:
        conn.execute("DELETE FROM meta WHERE key = 'followup_queue'")
    conn.commit()
