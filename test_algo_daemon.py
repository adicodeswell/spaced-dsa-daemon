#!/usr/bin/env python3
"""Comprehensive unit tests for SpacedDSA Daemon decisions and scheduling rules."""

import datetime as dt
import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import algo_daemon as ad


SAMPLE_CATALOG = [
    {"order": 1, "slug": "two-sum", "title": "Two Sum", "difficulty": "Easy", "concepts": ["Array", "Hash Table"], "leetcode_url": "https://leetcode.com/problems/two-sum/"},
    {"order": 2, "slug": "3sum", "title": "3Sum", "difficulty": "Medium", "concepts": ["Array", "Two Pointers"], "leetcode_url": "https://leetcode.com/problems/3sum/"},
    {"order": 3, "slug": "number-of-islands", "title": "Number of Islands", "difficulty": "Medium", "concepts": ["Graph", "BFS"], "leetcode_url": "https://leetcode.com/problems/number-of-islands/"},
    {"order": 4, "slug": "flood-fill", "title": "Flood Fill", "difficulty": "Easy", "concepts": ["Graph", "BFS"], "leetcode_url": "https://leetcode.com/problems/flood-fill/"},
    {"order": 5, "slug": "course-schedule", "title": "Course Schedule", "difficulty": "Medium", "concepts": ["Graph", "Topological Sort"], "leetcode_url": "https://leetcode.com/problems/course-schedule/"},
    {"order": 6, "slug": "coin-change", "title": "Coin Change", "difficulty": "Medium", "concepts": ["Dynamic Programming"], "leetcode_url": "https://leetcode.com/problems/coin-change/"},
    {"order": 7, "slug": "climbing-stairs", "title": "Climbing Stairs", "difficulty": "Easy", "concepts": ["Dynamic Programming"], "leetcode_url": "https://leetcode.com/problems/climbing-stairs/"},
]


class TestSpacedDSADaemon(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_db = ad.DB_PATH
        ad.DB_PATH = Path(self.tmp.name) / "test_state.db"
        self.conn = ad.get_db()
        ad.seed_concepts(self.conn, SAMPLE_CATALOG)

    def tearDown(self):
        self.conn.close()
        ad.DB_PATH = self.orig_db
        self.tmp.cleanup()

    def test_catalog_exists_and_sanitized(self):
        catalog = ad.load_catalog()
        self.assertGreaterEqual(len(catalog), 700)
        diffs = {p["difficulty"] for p in catalog}
        self.assertEqual(diffs, {"Easy", "Medium", "Hard"})
        code_text = Path(ad.__file__).read_text(encoding="utf-8").lower()
        self.assertNotIn("algomaster", code_text)
        self.assertNotIn("neetcode", code_text)

    def test_fsrs_decay_and_need_ordering(self):
        now = time.time()
        self.conn.execute("UPDATE concepts SET stability = 10.0, last_practiced = ?, skips = 0 WHERE name = 'Array'", (now,))
        self.conn.execute("UPDATE concepts SET stability = 10.0, last_practiced = ?, skips = 0 WHERE name = 'Graph'", (now - 15 * 86400,))
        self.conn.commit()
        r_fresh = self.conn.execute("SELECT * FROM concepts WHERE name = 'Array'").fetchone()
        r_stale = self.conn.execute("SELECT * FROM concepts WHERE name = 'Graph'").fetchone()
        need_fresh, retr_fresh = ad.concept_need(r_fresh, now)
        need_stale, retr_stale = ad.concept_need(r_stale, now)
        self.assertGreater(retr_fresh, 0.95)
        self.assertLess(retr_stale, 0.30)
        self.assertGreater(need_stale, need_fresh)

    def test_medium_prioritized_over_easy_normally(self):
        need_map = {"Graph": 1.0, "BFS": 1.0}
        med = SAMPLE_CATALOG[2]   # Number of Islands [Medium]
        easy = SAMPLE_CATALOG[3]  # Flood Fill [Easy]
        self.assertGreater(
            ad.score_problem(med, need_map, prefer_medium=True, step_down=False),
            ad.score_problem(easy, need_map, prefer_medium=True, step_down=False),
        )

    def test_step_down_on_chronic_avoidance(self):
        need_map = {"Graph": 2.5, "BFS": 2.5}
        med = SAMPLE_CATALOG[2]
        easy = SAMPLE_CATALOG[3]
        self.assertGreater(
            ad.score_problem(easy, need_map, prefer_medium=True, step_down=True),
            ad.score_problem(med, need_map, prefer_medium=True, step_down=True),
        )

    def test_rollup_skips_and_forced_focus_in_daily_slate(self):
        yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        self.conn.execute("INSERT INTO daily_slate (date, slug, slot_type, status) VALUES (?, 'number-of-islands', 'progressive', 'pending')", (yesterday,))
        self.conn.execute("UPDATE concepts SET skips = 1 WHERE name = 'Graph'")
        self.conn.commit()

        with patch.object(ad, "send_whatsapp") as mock_wa, patch.object(ad, "call_groq", return_value="Use BFS/DFS."):
            ad.generate_daily_slate(self.conn, SAMPLE_CATALOG, dry_run=False)

        graph_row = self.conn.execute("SELECT skips FROM concepts WHERE name = 'Graph'").fetchone()
        self.assertEqual(graph_row["skips"], 2)
        today = dt.date.today().isoformat()
        slate = self.conn.execute("SELECT * FROM daily_slate WHERE date = ?", (today,)).fetchall()
        self.assertEqual(len(slate), 3)
        self.assertTrue(any(r["slot_type"] == "focus:Graph" for r in slate))
        mock_wa.assert_called_once()

    def test_progressive_followup_chaining(self):
        now = time.time()
        self.conn.execute("INSERT INTO solved (slug, solved_at) VALUES ('two-sum', ?)", (now,))
        self.conn.execute("INSERT INTO meta (key, value) VALUES ('last_solved_slug', 'two-sum')")
        for c in ("Array", "Hash Table", "Graph", "BFS", "Dynamic Programming", "Two Pointers", "Topological Sort"):
            self.conn.execute("UPDATE concepts SET last_practiced = ? WHERE name = ?", (now, c))
        self.conn.commit()

        with patch.object(ad, "send_whatsapp"):
            ad.generate_daily_slate(self.conn, SAMPLE_CATALOG, dry_run=False)

        today = dt.date.today().isoformat()
        followup = self.conn.execute("SELECT slug FROM daily_slate WHERE date = ? AND slot_type = 'follow-up'", (today,)).fetchone()
        self.assertIsNotNone(followup)
        self.assertEqual(followup["slug"], "3sum")

    def test_dynamic_revision_only_when_decayed(self):
        now = time.time()
        # All concepts fresh -> no revise slot
        for r in self.conn.execute("SELECT name FROM concepts").fetchall():
            self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 30.0 WHERE name = ?", (now, r["name"]))
        self.conn.execute("INSERT INTO solved (slug, solved_at) VALUES ('coin-change', ?)", (now,))
        self.conn.commit()

        with patch.object(ad, "send_whatsapp"):
            ad.generate_daily_slate(self.conn, SAMPLE_CATALOG, dry_run=False)
        today = dt.date.today().isoformat()
        slots = [r["slot_type"] for r in self.conn.execute("SELECT slot_type FROM daily_slate WHERE date = ?", (today,)).fetchall()]
        self.assertFalse(any(s.startswith("revise:") for s in slots))

        # Now decay Dynamic Programming below 0.70 -> revise:Dynamic Programming must appear
        self.conn.execute("DELETE FROM daily_slate WHERE date = ?", (today,))
        self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 5.0 WHERE name = 'Dynamic Programming'", (now - 10 * 86400,))
        self.conn.commit()

        with patch.object(ad, "send_whatsapp"):
            ad.generate_daily_slate(self.conn, SAMPLE_CATALOG, dry_run=False)
        slots2 = [r["slot_type"] for r in self.conn.execute("SELECT slot_type FROM daily_slate WHERE date = ?", (today,)).fetchall()]
        self.assertIn("revise:Dynamic Programming", slots2)

    def test_sync_leetcode_updates_stability_and_resets_skips(self):
        today = dt.date.today().isoformat()
        self.conn.execute("INSERT INTO daily_slate (date, slug, slot_type, status) VALUES (?, 'course-schedule', 'focus:Graph', 'pending')", (today,))
        self.conn.execute("UPDATE concepts SET skips = 3, stability = 7.0 WHERE name = 'Graph'")
        self.conn.commit()

        fake_ac = [{"title": "Course Schedule", "titleSlug": "course-schedule", "timestamp": str(int(time.time()))}]
        with patch.object(ad, "fetch_leetcode_recent_ac", return_value=fake_ac), patch.object(ad, "send_whatsapp") as mock_wa:
            ad.sync_leetcode(self.conn, SAMPLE_CATALOG, dry_run=False)

        graph = self.conn.execute("SELECT skips, stability FROM concepts WHERE name = 'Graph'").fetchone()
        self.assertEqual(graph["skips"], 0)
        self.assertAlmostEqual(graph["stability"], 12.6, places=1)
        slate_status = self.conn.execute("SELECT status FROM daily_slate WHERE date = ? AND slug = 'course-schedule'", (today,)).fetchone()["status"]
        self.assertEqual(slate_status, "solved")
        mock_wa.assert_called_once()

    def test_conditional_reminder_only_when_unsolved(self):
        today = dt.date.today().isoformat()
        self.conn.execute("INSERT INTO daily_slate (date, slug, slot_type, status) VALUES (?, '3sum', 'progressive', 'pending')", (today,))
        self.conn.commit()

        with patch.object(ad, "fetch_leetcode_recent_ac", return_value=[]), patch.object(ad, "send_whatsapp") as mock_wa:
            ad.send_reminder(self.conn, SAMPLE_CATALOG, dry_run=False)
            mock_wa.assert_called_once()

        self.conn.execute("UPDATE daily_slate SET status = 'solved' WHERE date = ? AND slug = '3sum'", (today,))
        self.conn.commit()
        with patch.object(ad, "fetch_leetcode_recent_ac", return_value=[]), patch.object(ad, "send_whatsapp") as mock_wa2:
            ad.send_reminder(self.conn, SAMPLE_CATALOG, dry_run=False)
            mock_wa2.assert_not_called()

    def test_stuck_halves_stability_and_llm_cache_hits(self):
        today = dt.date.today().isoformat()
        self.conn.execute("INSERT INTO daily_slate (date, slug, slot_type, status) VALUES (?, 'coin-change', 'progressive', 'pending')", (today,))
        self.conn.execute("UPDATE concepts SET stability = 10.0 WHERE name = 'Dynamic Programming'")
        self.conn.commit()

        os.environ["GROQ_API_KEY"] = "test-key"
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"choices": [{"message": {"content": "Try 1D bottom-up DP first."}}]}
        mock_resp.raise_for_status.return_value = None

        with patch("algo_daemon.requests.post", return_value=mock_resp) as mock_post:
            ad.log_stuck(self.conn, SAMPLE_CATALOG, "stuck on transition")
            self.assertEqual(mock_post.call_count, 1)
            # Second identical call should hit SQLite llm_cache without calling requests.post again
            ad.log_stuck(self.conn, SAMPLE_CATALOG, "stuck on transition")
            self.assertEqual(mock_post.call_count, 1)

        dp = self.conn.execute("SELECT stability FROM concepts WHERE name = 'Dynamic Programming'").fetchone()
        self.assertEqual(dp["stability"], 2.5)
        note = self.conn.execute("SELECT note FROM daily_slate WHERE date = ? AND slug = 'coin-change'", (today,)).fetchone()["note"]
        self.assertEqual(note, "stuck on transition")


if __name__ == "__main__":
    unittest.main()
