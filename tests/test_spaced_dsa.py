#!/usr/bin/env python3
"""Comprehensive unit tests for SpacedDSA Daemon decisions and modular packages."""

import datetime as dt
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from spaced_dsa import catalog as cat_mod
from spaced_dsa import config, db, leetcode, llm, scheduler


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
        self.orig_db = config.DB_PATH
        config.DB_PATH = Path(self.tmp.name) / "test_state.db"
        self.conn = db.get_db()
        db.seed_concepts(self.conn, SAMPLE_CATALOG)

    def tearDown(self):
        self.conn.close()
        config.DB_PATH = self.orig_db
        self.tmp.cleanup()

    def test_catalog_exists_and_sanitized(self):
        probs = cat_mod.load_catalog()
        self.assertGreaterEqual(len(probs), 640)
        diffs = {p["difficulty"] for p in probs}
        self.assertEqual(diffs, {"Easy", "Medium", "Hard"})
        for p in probs:
            self.assertTrue(set(p["concepts"]).isdisjoint(cat_mod.NON_DSA_TAGS))
            self.assertFalse(p.get("paid_only", False))
        for py_file in Path(config.BASE_DIR / "spaced_dsa").glob("*.py"):
            txt = py_file.read_text(encoding="utf-8").lower()
            self.assertNotIn("algomaster", txt)
            self.assertNotIn("neetcode", txt)

    def test_fsrs_decay_and_need_ordering(self):
        now = time.time()
        self.conn.execute("UPDATE concepts SET stability = 10.0, last_practiced = ?, skips = 0 WHERE name = 'Array'", (now,))
        self.conn.execute("UPDATE concepts SET stability = 10.0, last_practiced = ?, skips = 0 WHERE name = 'Graph'", (now - 15 * 86400,))
        self.conn.commit()
        r_fresh = self.conn.execute("SELECT * FROM concepts WHERE name = 'Array'").fetchone()
        r_stale = self.conn.execute("SELECT * FROM concepts WHERE name = 'Graph'").fetchone()
        need_fresh, retr_fresh = scheduler.concept_need(r_fresh, now)
        need_stale, retr_stale = scheduler.concept_need(r_stale, now)
        self.assertGreater(retr_fresh, 0.95)
        self.assertLess(retr_stale, 0.30)
        self.assertGreater(need_stale, need_fresh)

    def test_medium_prioritized_over_easy_normally(self):
        need_map = {"Graph": 1.0, "BFS": 1.0}
        med = SAMPLE_CATALOG[2]
        easy = SAMPLE_CATALOG[3]
        self.assertGreater(
            scheduler.score_problem(med, need_map, prefer_medium=True, step_down=False),
            scheduler.score_problem(easy, need_map, prefer_medium=True, step_down=False),
        )

    def test_step_down_on_chronic_avoidance(self):
        need_map = {"Graph": 2.5, "BFS": 2.5}
        med = SAMPLE_CATALOG[2]
        easy = SAMPLE_CATALOG[3]
        self.assertGreater(
            scheduler.score_problem(easy, need_map, prefer_medium=True, step_down=True),
            scheduler.score_problem(med, need_map, prefer_medium=True, step_down=True),
        )

    def test_rollup_skips_and_forced_focus_in_daily_slate(self):
        for r in self.conn.execute("SELECT name FROM concepts").fetchall():
            self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 10.0 WHERE name = ?", (time.time(), r["name"]))
        yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        self.conn.execute("INSERT INTO daily_slate (date, slug, slot_type, status) VALUES (?, 'number-of-islands', 'progressive', 'pending')", (yesterday,))
        self.conn.execute("UPDATE concepts SET skips = 1 WHERE name = 'Graph'")
        self.conn.commit()

        with patch("spaced_dsa.notifier.send_whatsapp") as mock_wa, patch("spaced_dsa.llm.call_groq", return_value="Use BFS/DFS."):
            scheduler.generate_daily_slate(self.conn, SAMPLE_CATALOG, dry_run=False)

        graph_row = self.conn.execute("SELECT skips FROM concepts WHERE name = 'Graph'").fetchone()
        self.assertEqual(graph_row["skips"], 2)
        today = dt.date.today().isoformat()
        slate = self.conn.execute("SELECT * FROM daily_slate WHERE date = ?", (today,)).fetchall()
        self.assertEqual(len(slate), 4)
        self.assertTrue(any(r["slot_type"] == "focus:Graph" for r in slate))
        self.assertTrue(any(r["slot_type"] == "special" for r in slate))
        mock_wa.assert_called_once()

    def test_progressive_followup_chaining(self):
        now = time.time()
        self.conn.execute("INSERT INTO solved (slug, solved_at) VALUES ('two-sum', ?)", (now,))
        self.conn.execute("INSERT INTO meta (key, value) VALUES ('last_solved_slug', 'two-sum')")
        for c in ("Array", "Hash Table", "Graph", "BFS", "Dynamic Programming", "Two Pointers", "Topological Sort"):
            self.conn.execute("UPDATE concepts SET last_practiced = ? WHERE name = ?", (now, c))
        self.conn.commit()

        with patch("spaced_dsa.notifier.send_whatsapp"):
            scheduler.generate_daily_slate(self.conn, SAMPLE_CATALOG, dry_run=False)

        today = dt.date.today().isoformat()
        followup = self.conn.execute("SELECT slug FROM daily_slate WHERE date = ? AND slot_type = 'follow-up'", (today,)).fetchone()
        self.assertIsNotNone(followup)
        self.assertEqual(followup["slug"], "3sum")

    def test_dynamic_revision_only_when_decayed(self):
        now = time.time()
        for r in self.conn.execute("SELECT name FROM concepts").fetchall():
            self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 30.0 WHERE name = ?", (now, r["name"]))
        self.conn.execute("INSERT INTO solved (slug, solved_at) VALUES ('coin-change', ?)", (now,))
        self.conn.commit()

        with patch("spaced_dsa.notifier.send_whatsapp"):
            scheduler.generate_daily_slate(self.conn, SAMPLE_CATALOG, dry_run=False)
        today = dt.date.today().isoformat()
        slots = [r["slot_type"] for r in self.conn.execute("SELECT slot_type FROM daily_slate WHERE date = ?", (today,)).fetchall()]
        self.assertFalse(any(s.startswith("revise:") for s in slots))

        self.conn.execute("DELETE FROM daily_slate WHERE date = ?", (today,))
        self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 5.0 WHERE name = 'Dynamic Programming'", (now - 10 * 86400,))
        self.conn.commit()

        with patch("spaced_dsa.notifier.send_whatsapp"):
            scheduler.generate_daily_slate(self.conn, SAMPLE_CATALOG, dry_run=False)
        slots2 = [r["slot_type"] for r in self.conn.execute("SELECT slot_type FROM daily_slate WHERE date = ?", (today,)).fetchall()]
        self.assertIn("revise:Dynamic Programming", slots2)

    def test_sync_leetcode_updates_stability_and_resets_skips(self):
        today = dt.date.today().isoformat()
        self.conn.execute("INSERT INTO daily_slate (date, slug, slot_type, status) VALUES (?, 'course-schedule', 'focus:Graph', 'pending')", (today,))
        self.conn.execute("UPDATE concepts SET skips = 3, stability = 7.0 WHERE name = 'Graph'")
        self.conn.commit()

        fake_ac = [{"title": "Course Schedule", "titleSlug": "course-schedule", "timestamp": str(int(time.time()))}]
        with patch.object(leetcode, "fetch_leetcode_recent_ac", return_value=fake_ac), patch("spaced_dsa.notifier.send_whatsapp", return_value="SM_MOCK") as mock_wa:
            leetcode.sync_leetcode(self.conn, SAMPLE_CATALOG, dry_run=False)

        graph = self.conn.execute("SELECT skips, stability FROM concepts WHERE name = 'Graph'").fetchone()
        self.assertEqual(graph["skips"], 0)
        self.assertEqual(graph["stability"], 7.0)
        slate_status = self.conn.execute("SELECT status FROM daily_slate WHERE date = ? AND slug = 'course-schedule'", (today,)).fetchone()["status"]
        self.assertEqual(slate_status, "solved")
        self.assertEqual(mock_wa.call_count, 2)

    def test_sync_prompts_feedback_for_non_slate_solved_problems(self):
        # Solving a problem NOT on today's daily slate still triggers solve + feedback prompt
        fake_ac = [{"title": "3Sum", "titleSlug": "3sum", "timestamp": str(int(time.time()))}]
        with patch.object(leetcode, "fetch_leetcode_recent_ac", return_value=fake_ac), patch("spaced_dsa.notifier.send_whatsapp", return_value="SM_MOCK") as mock_wa:
            leetcode.sync_leetcode(self.conn, SAMPLE_CATALOG, dry_run=False)

        self.assertEqual(mock_wa.call_count, 2)
        feedback_msg = mock_wa.call_args_list[1].args[0]
        self.assertIn("3Sum", feedback_msg)
        self.assertIn("1. Effortless", feedback_msg)

    def test_post_solve_rating_adjusts_stability_and_prioritizes_revision(self):
        now = time.time()
        self.conn.execute("UPDATE concepts SET stability = 10.0, last_practiced = ? WHERE name = 'Dynamic Programming'", (now - 10 * 86400,))
        self.conn.execute("INSERT INTO solved (slug, solved_at, last_rating) VALUES ('climbing-stairs', ?, 1)", (now,))
        self.conn.execute("INSERT INTO solved (slug, solved_at, last_rating) VALUES ('coin-change', ?, 1)", (now,))
        self.conn.commit()

        # Rating 5 (Looked at Solution) shrinks stability (10.0 -> 4.5)
        scheduler.rate_problem(self.conn, SAMPLE_CATALOG, "coin-change", 5)
        dp = self.conn.execute("SELECT stability FROM concepts WHERE name = 'Dynamic Programming'").fetchone()
        self.assertAlmostEqual(dp["stability"], 4.5, places=1)

        # Revision should pick 'coin-change' (rating=5) over 'climbing-stairs' (rating=1)
        for r in self.conn.execute("SELECT name FROM concepts WHERE name != 'Dynamic Programming'").fetchall():
            self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 30.0 WHERE name = ?", (now, r["name"]))
        self.conn.commit()
        with patch("spaced_dsa.notifier.send_whatsapp"):
            scheduler.generate_daily_slate(self.conn, SAMPLE_CATALOG, dry_run=False)
        today = dt.date.today().isoformat()
        rev = self.conn.execute("SELECT slug FROM daily_slate WHERE date = ? AND slot_type = 'revise:Dynamic Programming'", (today,)).fetchone()
        self.assertIsNotNone(rev)
        self.assertEqual(rev["slug"], "coin-change")

        # Rating 4 (Needed Hint) reduces stability (4.5 -> 3.375), Rating 1 (Effortless) boosts 2.2x (3.375 -> 7.425)
        scheduler.rate_problem(self.conn, SAMPLE_CATALOG, "coin-change", 4)
        scheduler.rate_problem(self.conn, SAMPLE_CATALOG, "coin-change", 1)
        dp2 = self.conn.execute("SELECT stability FROM concepts WHERE name = 'Dynamic Programming'").fetchone()
        self.assertAlmostEqual(dp2["stability"], 7.425, places=2)

    def test_conditional_reminder_only_when_unsolved(self):
        today = dt.date.today().isoformat()
        self.conn.execute("INSERT INTO daily_slate (date, slug, slot_type, status) VALUES (?, 'two-sum', 'progressive', 'solved')", (today,))
        self.conn.execute("INSERT INTO daily_slate (date, slug, slot_type, status) VALUES (?, '3sum', 'progressive', 'pending')", (today,))
        self.conn.commit()

        # Reminder should include only remaining '3sum', excluding solved 'two-sum'
        with patch.object(leetcode, "fetch_leetcode_recent_ac", return_value=[]), patch("spaced_dsa.notifier.send_whatsapp") as mock_wa:
            scheduler.send_reminder(self.conn, SAMPLE_CATALOG, dry_run=False)
            mock_wa.assert_called_once()
            msg = mock_wa.call_args.args[0]
            self.assertIn("3Sum", msg)
            self.assertNotIn("Two Sum", msg)

        # Once all are solved, reminder is silent
        self.conn.execute("UPDATE daily_slate SET status = 'solved' WHERE date = ? AND slug = '3sum'", (today,))
        self.conn.commit()
        with patch.object(leetcode, "fetch_leetcode_recent_ac", return_value=[]), patch("spaced_dsa.notifier.send_whatsapp") as mock_wa2:
            scheduler.send_reminder(self.conn, SAMPLE_CATALOG, dry_run=False)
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

        with patch("spaced_dsa.llm.requests.post", return_value=mock_resp) as mock_post:
            llm.log_stuck(self.conn, SAMPLE_CATALOG, "stuck on transition")
            self.assertEqual(mock_post.call_count, 1)
            llm.log_stuck(self.conn, SAMPLE_CATALOG, "stuck on transition")
            self.assertEqual(mock_post.call_count, 1)

        dp = self.conn.execute("SELECT stability FROM concepts WHERE name = 'Dynamic Programming'").fetchone()
        self.assertEqual(dp["stability"], 2.5)
        note = self.conn.execute("SELECT note FROM daily_slate WHERE date = ? AND slug = 'coin-change'", (today,)).fetchone()["note"]
        self.assertEqual(note, "stuck on transition")

    def test_concept_normalization_deduplicates_aliases(self):
        raw = ["Trees", "Tree", "Tries", "1-D DP", "2-D DP", "Arrays & Hashing"]
        self.assertEqual(cat_mod.normalize_concepts(raw), ["Tree", "Trie", "Dynamic Programming", "Array"])

    def test_prerequisite_readiness_penalizes_advanced_without_foundation(self):
        need_map = {"Topological Sort": 1.0, "Graph": 1.0, "BFS": 1.0}
        topo_prob = {"order": 5, "slug": "course-schedule", "difficulty": "Medium", "concepts": ["Topological Sort"]}
        base_prob = {"order": 5, "slug": "number-of-islands", "difficulty": "Medium", "concepts": ["Graph", "BFS"]}

        unready = scheduler.score_problem(topo_prob, need_map, retr_map={"Graph": 0.0, "BFS": 0.0, "DFS": 0.0})
        foundation = scheduler.score_problem(base_prob, need_map, retr_map={"Graph": 0.0, "BFS": 0.0})
        self.assertGreater(foundation, unready)

        ready = scheduler.score_problem(topo_prob, need_map, retr_map={"Graph": 0.9, "BFS": 0.9, "DFS": 0.9})
        self.assertGreater(ready, unready)

    def test_backfill_marks_historical_solves_and_excludes_from_daily(self):
        with patch.object(leetcode, "fetch_all_solved_slugs", return_value=["two-sum", "3sum", "coin-change"]):
            leetcode.backfill_leetcode(self.conn, SAMPLE_CATALOG)

        solved = {r["slug"] for r in self.conn.execute("SELECT slug FROM solved").fetchall()}
        self.assertTrue({"two-sum", "3sum", "coin-change"}.issubset(solved))

        dp_last = self.conn.execute("SELECT last_practiced FROM concepts WHERE name = 'Dynamic Programming'").fetchone()["last_practiced"]
        self.assertGreater(dp_last, 0)

        with patch("spaced_dsa.notifier.send_whatsapp"):
            scheduler.generate_daily_slate(self.conn, SAMPLE_CATALOG, dry_run=False)
        today = dt.date.today().isoformat()
        non_rev_slugs = {
            r["slug"]
            for r in self.conn.execute("SELECT slug, slot_type FROM daily_slate WHERE date = ?", (today,)).fetchall()
            if not r["slot_type"].startswith("revise:")
        }
        self.assertTrue(non_rev_slugs.isdisjoint({"two-sum", "3sum", "coin-change"}))

    def test_installer_helpers_and_windows_mac_linux_schedulers(self):
        import install as inst

        self.assertEqual(inst.normalize_whatsapp_number("1234567890"), "whatsapp:+1234567890")
        self.assertEqual(inst.normalize_whatsapp_number("+911234567890"), "whatsapp:+911234567890")
        self.assertEqual(inst.normalize_whatsapp_number("whatsapp:+14155238886"), "whatsapp:+14155238886")

        env_file = Path(self.tmp.name) / ".env"
        inst.write_env_file({"LEETCODE_USERNAME": "dev_adijha", "GROQ_MODEL": "openai/gpt-oss-120b"}, env_path=env_file)
        self.assertIn("LEETCODE_USERNAME=dev_adijha", env_file.read_text(encoding="utf-8"))

        with patch("install.subprocess.run") as mock_run:
            inst.setup_windows_tasks()
            self.assertEqual(mock_run.call_count, 5)
            cmds = [" ".join(c.args[0]) for c in mock_run.call_args_list]
            self.assertTrue(any("SpacedDSA-Daily" in c and "05:00" in c for c in cmds))
            self.assertTrue(any("SpacedDSA-Sync" in c and "/MO 5" in c for c in cmds))

        # Mandatory prompt rejects empty / invalid inputs before accepting valid input
        with patch("builtins.input", side_effect=["", "bad_sid", "AC1234567890"]):
            sid = inst.prompt_required("SID: ", validator=lambda v: v.startswith("AC") and len(v) >= 10)
            self.assertEqual(sid, "AC1234567890")

    def test_feedback_http_server_rate_and_webhook(self):
        import threading
        import urllib.request
        from http.server import HTTPServer
        from spaced_dsa import server

        now = time.time()
        self.conn.execute("INSERT INTO solved (slug, solved_at) VALUES ('coin-change', ?)", (now,))
        self.conn.execute("UPDATE concepts SET stability = 10.0 WHERE name = 'Dynamic Programming'")
        self.conn.commit()

        srv = HTTPServer(("127.0.0.1", 0), server.make_handler(SAMPLE_CATALOG))
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/rate?s=coin-change&r=5") as r:
                self.assertEqual(r.status, 200)
                self.assertIn(b"Recorded rating 5/5", r.read())
            dp = self.conn.execute("SELECT stability FROM concepts WHERE name = 'Dynamic Programming'").fetchone()
            self.assertAlmostEqual(dp["stability"], 4.5, places=1)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_notifier_falls_back_when_twilio_fails(self):
        from spaced_dsa import notifier

        with patch.object(notifier, "_send_twilio", return_value=False), \
             patch.object(notifier, "_send_telegram", return_value=True) as mock_tg:
            notifier.send_whatsapp("Fallback test", dry_run=False)
            mock_tg.assert_called_once_with("Fallback test")

        orig_base = config.BASE_DIR
        config.BASE_DIR = Path(self.tmp.name)
        try:
            with patch.object(notifier, "_send_twilio", return_value=False), \
                 patch.object(notifier, "_send_telegram", return_value=False), \
                 patch.object(notifier, "_send_ntfy", return_value=False), \
                 patch("spaced_dsa.notifier.shutil.which", return_value=None):
                notifier.send_whatsapp("Local log test", dry_run=False)
            log_file = Path(self.tmp.name) / "notifications.log"
            self.assertTrue(log_file.exists())
            self.assertIn("Local log test", log_file.read_text(encoding="utf-8"))
        finally:
            config.BASE_DIR = orig_base

    def test_webhook_maps_replied_message_sid_to_exact_problem(self):
        import threading
        import urllib.request
        from http.server import HTTPServer
        from urllib.parse import urlencode
        from spaced_dsa import server

        now = time.time()
        self.conn.execute("INSERT INTO solved (slug, solved_at, last_rating) VALUES ('two-sum', ?, 1)", (now - 100,))
        self.conn.execute("INSERT INTO solved (slug, solved_at, last_rating) VALUES ('coin-change', ?, 1)", (now,))
        self.conn.execute("INSERT INTO feedback_prompts VALUES ('SM_TWOSUM', 'two-sum', ?)", (now - 100,))
        self.conn.execute("INSERT INTO feedback_prompts VALUES ('SM_COIN', 'coin-change', ?)", (now,))
        self.conn.commit()

        srv = HTTPServer(("127.0.0.1", 0), server.make_handler(SAMPLE_CATALOG))
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            payload = urlencode({"Body": "3", "OriginalRepliedMessageSid": "SM_TWOSUM"}).encode("utf-8")
            req = urllib.request.Request(f"http://127.0.0.1:{port}/twilio-webhook", data=payload, method="POST")
            with urllib.request.urlopen(req) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn(b"Saved 3/5 for two-sum", resp.read())
            ts_rating = self.conn.execute("SELECT last_rating FROM solved WHERE slug = 'two-sum'").fetchone()["last_rating"]
            cc_rating = self.conn.execute("SELECT last_rating FROM solved WHERE slug = 'coin-change'").fetchone()["last_rating"]
            self.assertEqual(ts_rating, 3)
            self.assertEqual(cc_rating, 1)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_poll_twilio_replies_applies_inbound_rating_once(self):
        now = time.time()
        self.conn.execute("INSERT INTO solved (slug, solved_at, last_rating) VALUES ('coin-change', ?, 1)", (now,))
        self.conn.commit()

        os.environ["TWILIO_ACCOUNT_SID"] = "AC_TEST_12345"
        os.environ["TWILIO_AUTH_TOKEN"] = "tok_test"
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "messages": [
                {"sid": "SM_IN_1", "direction": "inbound", "body": "4"},
                {"sid": "SM_OUT_1", "direction": "outbound-api", "body": "How was Coin Change?"},
            ]
        }
        with patch("spaced_dsa.leetcode.requests.get", return_value=mock_resp):
            leetcode.poll_twilio_replies(self.conn, SAMPLE_CATALOG, dry_run=False)
            leetcode.poll_twilio_replies(self.conn, SAMPLE_CATALOG, dry_run=False)

        row = self.conn.execute("SELECT last_rating FROM solved WHERE slug = 'coin-change'").fetchone()
        self.assertEqual(row["last_rating"], 4)

    def test_telegram_inline_buttons_and_callback_polling(self):
        from spaced_dsa import notifier

        now = time.time()
        self.conn.execute("INSERT INTO solved (slug, solved_at, last_rating) VALUES ('two-sum', ?, 1)", (now - 50,))
        self.conn.execute("INSERT INTO solved (slug, solved_at, last_rating) VALUES ('coin-change', ?, 1)", (now,))
        self.conn.commit()

        os.environ["TELEGRAM_BOT_TOKEN"] = "123:ABC"
        os.environ["TELEGRAM_CHAT_ID"] = "99999"
        try:
            mock_send = MagicMock(status_code=200)
            with patch("spaced_dsa.notifier.requests.post", return_value=mock_send) as mock_post:
                ok = notifier.send_telegram_feedback("two-sum", "Two Sum", dry_run=False)
                self.assertTrue(ok)
                payload = mock_post.call_args.kwargs["json"]
                kb = payload["reply_markup"]["inline_keyboard"]
                self.assertEqual(len(kb), 5)
                self.assertEqual(kb[2][0]["callback_data"], "rate:two-sum:3")

            mock_get = MagicMock(status_code=200)
            mock_get.json.return_value = {
                "result": [{"update_id": 42, "callback_query": {"id": "cb1", "data": "rate:two-sum:3", "message": {"chat": {"id": 99999}, "message_id": 7}}}]
            }
            with patch("spaced_dsa.leetcode.requests.get", return_value=mock_get), \
                 patch("spaced_dsa.leetcode.requests.post", return_value=MagicMock(status_code=200)) as mock_cb_post:
                leetcode.poll_telegram_callbacks(self.conn, SAMPLE_CATALOG, dry_run=False)
                urls = [c.args[0] for c in mock_cb_post.call_args_list]
                self.assertTrue(any(u.endswith("/sendMessage") for u in urls))

            ts_rating = self.conn.execute("SELECT last_rating FROM solved WHERE slug = 'two-sum'").fetchone()["last_rating"]
            cc_rating = self.conn.execute("SELECT last_rating FROM solved WHERE slug = 'coin-change'").fetchone()["last_rating"]
            offset = self.conn.execute("SELECT value FROM meta WHERE key = 'telegram_update_offset'").fetchone()["value"]
            self.assertEqual(ts_rating, 3)
            self.assertEqual(cc_rating, 1)
            self.assertEqual(offset, "43")
        finally:
            os.environ.pop("TELEGRAM_BOT_TOKEN", None)
            os.environ.pop("TELEGRAM_CHAT_ID", None)

    def test_special_problem_is_fourth_slot_and_prefers_hard(self):
        ext_catalog = SAMPLE_CATALOG + [
            {"order": 8, "slug": "trapping-rain-water", "title": "Trapping Rain Water", "difficulty": "Hard", "concepts": ["Array", "Two Pointers", "Stack", "Dynamic Programming"], "leetcode_url": "https://leetcode.com/problems/trapping-rain-water/"},
        ]
        db.seed_concepts(self.conn, ext_catalog)
        for r in self.conn.execute("SELECT name FROM concepts").fetchall():
            self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 10.0 WHERE name = ?", (time.time(), r["name"]))
        self.conn.commit()
        with patch("spaced_dsa.notifier.send_whatsapp") as mock_wa:
            scheduler.generate_daily_slate(self.conn, ext_catalog, dry_run=False)
        today = dt.date.today().isoformat()
        spec = self.conn.execute("SELECT slug FROM daily_slate WHERE date = ? AND slot_type = 'special'", (today,)).fetchone()
        self.assertIsNotNone(spec)
        self.assertEqual(spec["slug"], "trapping-rain-water")
        self.assertIn("★", mock_wa.call_args.args[0])

    def test_replenish_adds_two_bonus_and_new_special_on_completion(self):
        ext_catalog = SAMPLE_CATALOG + [
            {"order": 8, "slug": "trapping-rain-water", "title": "Trapping Rain Water", "difficulty": "Hard", "concepts": ["Array", "Two Pointers", "Stack", "Dynamic Programming"], "leetcode_url": "https://leetcode.com/problems/trapping-rain-water/"},
            {"order": 9, "slug": "word-ladder", "title": "Word Ladder", "difficulty": "Hard", "concepts": ["Graph", "BFS", "String"], "leetcode_url": "https://leetcode.com/problems/word-ladder/"},
            {"order": 10, "slug": "merge-intervals", "title": "Merge Intervals", "difficulty": "Medium", "concepts": ["Array", "Sorting"], "leetcode_url": "https://leetcode.com/problems/merge-intervals/"},
            {"order": 11, "slug": "longest-increasing-subsequence", "title": "Longest Increasing Subsequence", "difficulty": "Medium", "concepts": ["Dynamic Programming", "Binary Search"], "leetcode_url": "https://leetcode.com/problems/longest-increasing-subsequence/"},
        ]
        today = dt.date.today().isoformat()
        for r in self.conn.execute("SELECT name FROM concepts").fetchall():
            self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 10.0 WHERE name = ?", (time.time(), r["name"]))
        for slug, stype in [("3sum", "progressive"), ("number-of-islands", "progressive"), ("coin-change", "progressive"), ("trapping-rain-water", "special")]:
            self.conn.execute("INSERT INTO daily_slate (date, slug, slot_type, status) VALUES (?, ?, ?, 'solved')", (today, slug, stype))
            self.conn.execute("INSERT INTO solved (slug, solved_at) VALUES (?, ?)", (slug, time.time()))
        self.conn.commit()

        with patch("spaced_dsa.notifier.send_whatsapp") as mock_wa:
            scheduler.check_and_replenish_slate(self.conn, ext_catalog, dry_run=False)
            mock_wa.assert_called_once()

        rows = self.conn.execute("SELECT slot_type, status FROM daily_slate WHERE date = ? AND status = 'pending'", (today,)).fetchall()
        types = [r["slot_type"] for r in rows]
        self.assertEqual(types.count("bonus"), 2)
        self.assertEqual(types.count("special"), 1)

        # Solving the 2 bonus + 2nd special must NOT unlock more problems (daily cap: 5 regular + 2 special)
        self.conn.execute("UPDATE daily_slate SET status = 'solved' WHERE date = ?", (today,))
        self.conn.commit()
        with patch("spaced_dsa.notifier.send_whatsapp") as mock_wa2:
            scheduler.check_and_replenish_slate(self.conn, ext_catalog, dry_run=False)
            mock_wa2.assert_not_called()

    def test_load_catalog_filters_non_dsa_tags_from_disk(self):
        tmp_cat = Path(self.tmp.name) / "cat.json"
        tmp_cat.write_text(
            json.dumps([
                {"order": 1, "slug": "memoize", "title": "Memoize", "difficulty": "Medium", "concepts": ["JavaScript"]},
                {"order": 2, "slug": "combine-two-tables", "title": "Combine Two Tables", "difficulty": "Easy", "concepts": ["Database"]},
                {"order": 3, "slug": "two-sum", "title": "Two Sum", "difficulty": "Easy", "concepts": ["Array", "Hash Table"]},
            ]),
            encoding="utf-8",
        )
        loaded = cat_mod.load_catalog(tmp_cat)
        self.assertEqual([p["slug"] for p in loaded], ["two-sum"])

    def test_daily_slate_never_picks_non_dsa_even_with_high_need(self):
        tmp_cat = Path(self.tmp.name) / "cat.json"
        tmp_cat.write_text(json.dumps(SAMPLE_CATALOG + [
            {"order": 99, "slug": "debounce", "title": "Debounce", "difficulty": "Medium", "concepts": ["JavaScript"]},
        ]), encoding="utf-8")
        loaded = cat_mod.load_catalog(tmp_cat)
        self.conn.execute("INSERT OR IGNORE INTO concepts (name, skips) VALUES ('JavaScript', 10)")
        self.conn.commit()
        with patch("spaced_dsa.notifier.send_whatsapp"):
            scheduler.generate_daily_slate(self.conn, loaded, dry_run=False)
        today = dt.date.today().isoformat()
        slugs = {r["slug"] for r in self.conn.execute("SELECT slug FROM daily_slate WHERE date = ?", (today,)).fetchall()}
        self.assertNotIn("debounce", slugs)

    def test_cli_end_to_end_dry_run_and_stats(self):
        import subprocess
        import sys
        for flag in (["--daily", "--dry-run"], ["--stats"]):
            res = subprocess.run(
                [sys.executable, str(config.BASE_DIR / "algo_daemon.py"), *flag],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr)

    def test_catalog_excludes_premium_problems(self):
        tmp_cat = Path(self.tmp.name) / "paid_cat.json"
        tmp_cat.write_text(
            json.dumps([
                {"order": 1, "slug": "minimum-knight-moves", "title": "Minimum Knight Moves", "difficulty": "Medium", "paid_only": True, "concepts": ["BFS"]},
                {"order": 2, "slug": "two-sum", "title": "Two Sum", "difficulty": "Easy", "paid_only": False, "concepts": ["Array"]},
            ]),
            encoding="utf-8",
        )
        loaded = cat_mod.load_catalog(tmp_cat)
        self.assertEqual([p["slug"] for p in loaded], ["two-sum"])

    def test_beginner_gating_blocks_hard_dp_graph_and_keeps_easy_topics_for_advanced(self):
        dp_prob = {"order": 6, "slug": "coin-change", "difficulty": "Medium", "ac_rate": 45.0, "concepts": ["Dynamic Programming"]}
        hard_prob = {"order": 8, "slug": "trapping-rain-water", "difficulty": "Hard", "ac_rate": 62.0, "concepts": ["Stack", "Two Pointers"]}
        easy_prob = {"order": 1, "slug": "two-sum", "difficulty": "Easy", "ac_rate": 54.0, "concepts": ["Array"]}

        # Even with 130 solves in Tier 0 only, Tier 3 DP and Hard remain locked without Tier 1/2 mastery
        self.conn.execute("INSERT OR IGNORE INTO concepts (name) VALUES ('Sliding Window')")
        for i in range(130):
            self.conn.execute("INSERT INTO solved (slug, solved_at) VALUES (?, ?)", (f"p-{i}", time.time()))
        self.conn.commit()
        self.assertEqual(scheduler.compute_unlocked_tier(self.conn), 1)
        self.assertFalse(scheduler.is_problem_allowed(dp_prob, 1))
        self.assertFalse(scheduler.is_problem_allowed(hard_prob, 1))
        self.assertTrue(scheduler.is_problem_allowed(easy_prob, 1))

        # Once Tier 1, 2, 3 concepts reach mastery (stability >= 7.0), Tier 4 unlocks AND Easy stays allowed
        for name in ("Sliding Window", "Tree", "Graph", "Dynamic Programming"):
            self.conn.execute("INSERT OR IGNORE INTO concepts (name) VALUES (?)", (name,))
        for r in self.conn.execute("SELECT name FROM concepts").fetchall():
            self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 10.0 WHERE name = ?", (time.time(), r["name"]))
        self.conn.commit()
        unlocked = scheduler.compute_unlocked_tier(self.conn)
        self.assertEqual(unlocked, 4)
        self.assertTrue(scheduler.is_problem_allowed(dp_prob, unlocked))
        self.assertTrue(scheduler.is_problem_allowed(hard_prob, unlocked))
        self.assertTrue(scheduler.is_problem_allowed(easy_prob, unlocked))

    def test_groq_followup_chain_serves_consecutive_days_when_precursor_solved(self):
        ext_cat = SAMPLE_CATALOG + [
            {"order": 9, "slug": "4sum", "title": "4Sum", "difficulty": "Medium", "concepts": ["Array", "Two Pointers"]},
        ]
        for r in self.conn.execute("SELECT name FROM concepts").fetchall():
            self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 10.0 WHERE name = ?", (time.time(), r["name"]))
        self.conn.execute("INSERT INTO solved (slug, solved_at) VALUES ('two-sum', ?)", (time.time(),))
        self.conn.commit()

        with patch("spaced_dsa.llm.call_groq", return_value="3sum, 4sum"):
            leetcode._queue_groq_followups(self.conn, ext_cat, "two-sum")

        with patch("spaced_dsa.notifier.send_whatsapp"):
            scheduler.generate_daily_slate(self.conn, ext_cat, dry_run=False)
        today = dt.date.today().isoformat()
        f1 = self.conn.execute("SELECT slug FROM daily_slate WHERE date = ? AND slot_type = 'follow-up'", (today,)).fetchone()
        self.assertEqual(f1["slug"], "3sum")
        rem = self.conn.execute("SELECT value FROM meta WHERE key = 'followup_queue'").fetchone()["value"]
        self.assertEqual(rem, "4sum")

    def test_bonus_two_problems_are_equal_or_harder_than_first_three(self):
        ext_catalog = [
            {"order": 1, "slug": "p1", "title": "P1", "difficulty": "Medium", "ac_rate": 58.0, "concepts": ["Array"]},
            {"order": 2, "slug": "p2", "title": "P2", "difficulty": "Medium", "ac_rate": 56.0, "concepts": ["Array"]},
            {"order": 3, "slug": "p3", "title": "P3", "difficulty": "Medium", "ac_rate": 55.0, "concepts": ["Array"]},
            {"order": 4, "slug": "easy-one", "title": "Easy One", "difficulty": "Easy", "ac_rate": 75.0, "concepts": ["Array"]},
            {"order": 5, "slug": "harder-med", "title": "Harder Med", "difficulty": "Medium", "ac_rate": 41.0, "concepts": ["Array"]},
            {"order": 6, "slug": "hard-boss", "title": "Hard Boss", "difficulty": "Hard", "ac_rate": 38.0, "concepts": ["Array"]},
        ]
        today = dt.date.today().isoformat()
        for r in self.conn.execute("SELECT name FROM concepts").fetchall():
            self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 10.0 WHERE name = ?", (time.time(), r["name"]))
        for s in ("p1", "p2", "p3"):
            self.conn.execute("INSERT INTO daily_slate (date, slug, slot_type, status) VALUES (?, ?, 'progressive', 'solved')", (today, s))
            self.conn.execute("INSERT INTO solved (slug, solved_at) VALUES (?, ?)", (s, time.time()))
        self.conn.commit()
        with patch("spaced_dsa.notifier.send_whatsapp"):
            scheduler.check_and_replenish_slate(self.conn, ext_catalog, dry_run=False)
        bonus_slugs = {r["slug"] for r in self.conn.execute("SELECT slug FROM daily_slate WHERE date = ? AND slot_type = 'bonus'", (today,)).fetchall()}
        self.assertEqual(bonus_slugs, {"harder-med", "hard-boss"})

    def test_sync_auto_ingests_unknown_solved_problem_into_catalog(self):
        tmp_cat = Path(self.tmp.name) / "ingest_cat.json"
        tmp_cat.write_text(json.dumps(SAMPLE_CATALOG), encoding="utf-8")
        orig_cat = config.CATALOG_PATH
        config.CATALOG_PATH = tmp_cat
        try:
            local_cat = cat_mod.load_catalog(tmp_cat)
            fake_ac = [{"title": "LRU Cache", "titleSlug": "lru-cache", "timestamp": str(int(time.time()))}]
            fake_details = {"slug": "lru-cache", "title": "LRU Cache", "difficulty": "Medium", "ac_rate": 44.0, "paid_only": False, "concepts": ["Hash Table", "Linked List", "Design"]}
            with patch.object(leetcode, "fetch_leetcode_recent_ac", return_value=fake_ac), \
                 patch.object(leetcode, "fetch_question_details", return_value=fake_details), \
                 patch("spaced_dsa.notifier.send_whatsapp", return_value="SM_INGEST") as mock_wa:
                leetcode.sync_leetcode(self.conn, local_cat, dry_run=False)
            self.assertTrue(any(p["slug"] == "lru-cache" for p in local_cat))
            self.assertIn("lru-cache", tmp_cat.read_text(encoding="utf-8"))
            self.assertEqual(mock_wa.call_count, 2)
        finally:
            config.CATALOG_PATH = orig_cat

    def test_all_catalog_concepts_mapped_and_wal_enabled(self):
        probs = cat_mod.load_catalog()
        all_c = {c for p in probs for c in p["concepts"]}
        unmapped = [c for c in all_c if c not in config.CONCEPT_TIERS]
        self.assertEqual(unmapped, [])
        self.assertEqual(scheduler.problem_tier({"concepts": ["Unknown New CP Topic"]}), 3)
        mode = self.conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(mode.lower(), "wal")

    def test_telegram_two_way_chat_and_skipped_followup_clears_queue(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "123:ABC"
        try:
            mock_get = MagicMock(status_code=200)
            mock_get.json.return_value = {
                "result": [{"update_id": 77, "message": {"chat": {"id": 99999}, "text": "stuck on DP transition"}}]
            }
            with patch("spaced_dsa.leetcode.requests.get", return_value=mock_get), \
                 patch("spaced_dsa.llm.call_groq", return_value="Define dp[i] clearly."), \
                 patch("spaced_dsa.leetcode.requests.post", return_value=MagicMock(status_code=200)) as mock_post:
                leetcode.poll_telegram_callbacks(self.conn, SAMPLE_CATALOG, dry_run=False)
                self.assertTrue(any(c.args[0].endswith("/sendMessage") for c in mock_post.call_args_list))
        finally:
            os.environ.pop("TELEGRAM_BOT_TOKEN", None)

        yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        self.conn.execute("INSERT INTO daily_slate (date, slug, slot_type, status) VALUES (?, '3sum', 'follow-up', 'pending')", (yesterday,))
        self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('followup_queue', '4sum')")
        self.conn.commit()
        db.rollup_previous_skips(self.conn, SAMPLE_CATALOG, dt.date.today().isoformat())
        self.assertIsNone(self.conn.execute("SELECT value FROM meta WHERE key = 'followup_queue'").fetchone())

    def test_telegram_problem_request_uses_algorithm(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "123:ABC"
        try:
            mock_get = MagicMock(status_code=200)
            mock_get.json.return_value = {
                "result": [{"update_id": 88, "message": {"chat": {"id": 99999}, "text": "give me a random problem to solve"}}]
            }
            with patch("spaced_dsa.leetcode.requests.get", return_value=mock_get), \
                 patch("spaced_dsa.llm.call_groq", return_value='{"intent": "recommend", "topics": [], "difficulty": null, "include_solved": false}'), \
                 patch("spaced_dsa.leetcode.requests.post", return_value=MagicMock(status_code=200)) as mock_post:
                leetcode.poll_telegram_callbacks(self.conn, SAMPLE_CATALOG, dry_run=False)
                sent = [c.kwargs["json"]["text"] for c in mock_post.call_args_list if c.args[0].endswith("/sendMessage")]
                self.assertEqual(len(sent), 1)
                self.assertIn("3Sum", sent[0])
        finally:
            os.environ.pop("TELEGRAM_BOT_TOKEN", None)

    def test_struggled_solved_problem_surfaces_for_revision_even_when_concept_fresh(self):
        now = time.time()
        for r in self.conn.execute("SELECT name FROM concepts").fetchall():
            self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 60.0 WHERE name = ?", (now, r["name"]))
        # Solved 'coin-change' 4 days ago with rating=5 (Looked at Solution)
        self.conn.execute("INSERT INTO solved (slug, solved_at, last_rating) VALUES ('coin-change', ?, 5)", (now - 4 * 86400,))
        self.conn.commit()

        with patch("spaced_dsa.notifier.send_whatsapp"):
            scheduler.generate_daily_slate(self.conn, SAMPLE_CATALOG, dry_run=False)
        today = dt.date.today().isoformat()
        rev = self.conn.execute("SELECT slug, slot_type FROM daily_slate WHERE date = ? AND slot_type = 'revise:struggled'", (today,)).fetchone()
        self.assertIsNotNone(rev)
        self.assertEqual(rev["slug"], "coin-change")

    def test_streak_and_xp_reward_system(self):
        s1, xp1 = scheduler.award_streak_and_xp(self.conn, {"difficulty": "Medium"}, today="2026-12-22")
        self.assertEqual((s1, xp1), (1, 25))
        s1b, xp1b = scheduler.award_streak_and_xp(self.conn, {"difficulty": "Easy"}, today="2026-12-22")
        self.assertEqual((s1b, xp1b), (1, 35))
        s2, xp2 = scheduler.award_streak_and_xp(self.conn, {"difficulty": "Hard"}, today="2026-12-23")
        self.assertEqual((s2, xp2), (2, 85))

    def test_structured_query_parser_and_constrained_picker_15_queries(self):
        real_probs = cat_mod.load_catalog()
        db.seed_concepts(self.conn, real_probs)
        self.conn.execute("INSERT OR IGNORE INTO solved (slug, solved_at) VALUES ('longest-palindromic-substring', ?)", (time.time(),))
        self.conn.commit()

        cases = [
            ("sliding window problem", "recommend", ["Sliding Window"], None, False),
            ("give me a sliding window problem", "recommend", ["Sliding Window"], None, False),
            ("give me an easy problem to solve", "recommend", [], "Easy", False),
            ("give me a linked list medium", "recommend", ["Linked List"], "Medium", False),
            ("hard graph problem", "recommend", ["Graph"], "Hard", False),
            ("dp problem", "recommend", ["Dynamic Programming"], None, False),
            ("revise a dynamic programming problem", "recommend", ["Dynamic Programming"], None, True),
            ("give me a random problem", "recommend", [], None, False),
            ("binary search easy", "recommend", ["Binary Search"], "Easy", False),
            ("backtracking medium", "recommend", ["Backtracking"], "Medium", False),
            ("trie problem", "recommend", ["Trie"], None, False),
            ("union find", "recommend", ["Union-Find"], None, False),
            ("monotonic stack", "recommend", ["Monotonic Stack"], None, False),
            ("stuck on dp transition, give me a hint", "coach", [], None, False),
            ("how does sliding window work?", "coach", [], None, False),
        ]

        with patch("spaced_dsa.llm.call_groq", return_value=""):
            for q, exp_intent, exp_topics, exp_diff, exp_solved in cases:
                res = llm.parse_telegram_query(q, real_probs, conn=self.conn)
                self.assertEqual(res["intent"], exp_intent, msg=f"Failed intent for {q!r}: {res}")
                for t in exp_topics:
                    self.assertIn(t, res["topics"], msg=f"Missing topic {t} for {q!r}: {res}")
                self.assertEqual(res["difficulty"], exp_diff, msg=f"Failed difficulty for {q!r}: {res}")
                self.assertEqual(res["include_solved"], exp_solved, msg=f"Failed include_solved for {q!r}: {res}")
                if exp_intent == "recommend":
                    pick = scheduler.pick_next_problem_for_user(
                        self.conn,
                        real_probs,
                        topics=res["topics"] or None,
                        difficulty=res["difficulty"],
                        include_solved=res["include_solved"],
                    )
                    self.assertIsNotNone(pick, msg=f"No pick for {q!r}")
                    if exp_topics:
                        self.assertTrue(set(exp_topics).intersection(pick["concepts"]), msg=f"Wrong topic picked for {q!r}: {pick}")
                    if exp_diff:
                        self.assertEqual(pick["difficulty"], exp_diff, msg=f"Wrong difficulty picked for {q!r}: {pick}")

    def test_stale_practiced_topics_outrank_fresh_and_unpracticed_in_unsolved_picks(self):
        mini_catalog = [
            {"slug": "fresh-arr", "title": "Fresh Array", "difficulty": "Medium", "ac_rate": 55.0, "order": 1, "concepts": ["Array"]},
            {"slug": "unpracticed-tp", "title": "Unpracticed TP", "difficulty": "Medium", "ac_rate": 55.0, "order": 2, "concepts": ["Two Pointers"]},
            {"slug": "stale-ll", "title": "Stale Linked List", "difficulty": "Medium", "ac_rate": 55.0, "order": 3, "concepts": ["Linked List"]},
        ]
        db.seed_concepts(self.conn, mini_catalog)
        now = time.time()
        # Unlock Tier 2 by marking concepts mastered, and set them recently practiced
        for r in self.conn.execute("SELECT name FROM concepts").fetchall():
            self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 10.0 WHERE name = ?", (now - 86400, r["name"]))
        # Leave Two Pointers unpracticed (last_practiced = 0) and Linked List stale (75 days untouched)
        self.conn.execute("UPDATE concepts SET last_practiced = 0, stability = 3.0 WHERE name = 'Two Pointers'")
        self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 7.0 WHERE name = 'Linked List'", (now - 75 * 86400,))
        self.conn.commit()

        pick = scheduler.pick_next_problem_for_user(self.conn, mini_catalog, include_solved=False)
        self.assertIsNotNone(pick)
        self.assertEqual(pick["slug"], "stale-ll")

    def test_revision_slot_always_prioritizes_core_interview_solved_problems(self):
        now = time.time()
        # Keep all concepts fresh so decaying is empty
        for r in self.conn.execute("SELECT name FROM concepts").fetchall():
            self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 60.0 WHERE name = ?", (now, r["name"]))
        # Solve two problems 10 days ago with rating=1 (not struggled): one non-core, one core-150 ('lru-cache')
        extra_cat = list(SAMPLE_CATALOG) + [
            {"order": 99, "slug": "random-obscure-prob", "title": "Random Obscure", "difficulty": "Hard", "ac_rate": 40.0, "concepts": ["Array"]},
            {"order": 146, "slug": "lru-cache", "title": "LRU Cache", "difficulty": "Medium", "ac_rate": 45.0, "concepts": ["Linked List"]},
        ]
        db.seed_concepts(self.conn, extra_cat)
        for r in self.conn.execute("SELECT name FROM concepts").fetchall():
            self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 60.0 WHERE name = ?", (now, r["name"]))
        self.conn.execute("INSERT INTO solved (slug, solved_at, last_rating) VALUES ('random-obscure-prob', ?, 1)", (now - 10 * 86400,))
        self.conn.execute("INSERT INTO solved (slug, solved_at, last_rating) VALUES ('lru-cache', ?, 1)", (now - 10 * 86400,))
        self.conn.commit()

        with patch("spaced_dsa.notifier.send_whatsapp"):
            scheduler.generate_daily_slate(self.conn, extra_cat, dry_run=False)
        today = dt.date.today().isoformat()
        rev = self.conn.execute("SELECT slug, slot_type FROM daily_slate WHERE date = ? AND slot_type LIKE 'revise:%'", (today,)).fetchone()
        self.assertIsNotNone(rev)
        self.assertEqual(rev["slug"], "lru-cache")
        self.assertEqual(rev["slot_type"], "revise:core-interview")

    def test_sync_prompts_feedback_for_resolved_revision_problem(self):
        now = time.time()
        self.conn.execute(
            "INSERT INTO solved (slug, solved_at, source, last_rating) VALUES ('two-sum', ?, 'backfill', 1)",
            (now - 75 * 86400,),
        )
        self.conn.commit()

        fake_ac = [{"title": "Two Sum", "titleSlug": "two-sum", "timestamp": str(int(now))}]
        with patch.object(leetcode, "fetch_leetcode_recent_ac", return_value=fake_ac), \
             patch("spaced_dsa.notifier.send_telegram_feedback", return_value=True) as mock_tg, \
             patch("spaced_dsa.notifier.send_whatsapp"):
            leetcode.sync_leetcode(self.conn, SAMPLE_CATALOG, dry_run=False)

        mock_tg.assert_called_once_with("two-sum", "Two Sum", dry_run=False)
        row = self.conn.execute("SELECT solved_at, source FROM solved WHERE slug = 'two-sum'").fetchone()
        self.assertEqual(row["source"], "leetcode")
        self.assertGreaterEqual(row["solved_at"], int(now) - 1)

    def test_skipped_problems_enter_cooldown_step_down_and_resurface_after_days(self):
        extra_cat = list(SAMPLE_CATALOG) + [
            {"order": 500, "slug": "hard-special-1", "title": "Hard Special 1", "difficulty": "Hard", "ac_rate": 38.0, "concepts": ["Array", "Dynamic Programming"]},
            {"order": 501, "slug": "med-special-2", "title": "Med Special 2", "difficulty": "Medium", "ac_rate": 58.0, "concepts": ["Array", "Two Pointers"]},
        ]
        db.seed_concepts(self.conn, extra_cat)
        now = time.time()
        for r in self.conn.execute("SELECT name FROM concepts").fetchall():
            self.conn.execute("UPDATE concepts SET last_practiced = ?, stability = 10.0 WHERE name = ?", (now - 86400, r["name"]))
        yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        self.conn.execute(
            "INSERT INTO daily_slate (date, slug, slot_type, status) VALUES (?, 'hard-special-1', 'special', 'pending')",
            (yesterday,),
        )
        self.conn.commit()

        with patch("spaced_dsa.notifier.send_whatsapp"):
            scheduler.generate_daily_slate(self.conn, extra_cat, dry_run=False)
        today = dt.date.today().isoformat()
        today_rows = self.conn.execute("SELECT slug, slot_type FROM daily_slate WHERE date = ?", (today,)).fetchall()
        today_slugs = {r["slug"] for r in today_rows}
        self.assertNotIn("hard-special-1", today_slugs)
        sp_row = next((r for r in today_rows if r["slot_type"] == "special"), None)
        self.assertIsNotNone(sp_row)
        self.assertNotEqual(sp_row["slug"], "hard-special-1")
        sp_prob = next(p for p in extra_cat if p["slug"] == sp_row["slug"])
        self.assertEqual(sp_prob["difficulty"], "Medium")

        # After 5 days (> 4-day cooldown), the skipped problem exits cooldown and is eligible again
        five_days_ago = (dt.date.today() - dt.timedelta(days=5)).isoformat()
        self.conn.execute("UPDATE daily_slate SET date = ? WHERE slug = 'hard-special-1'", (five_days_ago,))
        self.conn.execute("DELETE FROM daily_slate WHERE date = ?", (today,))
        self.conn.commit()
        with patch("spaced_dsa.notifier.send_whatsapp"):
            scheduler.generate_daily_slate(self.conn, extra_cat, dry_run=False)
        today_slugs_after = {r["slug"] for r in self.conn.execute("SELECT slug FROM daily_slate WHERE date = ?", (today,)).fetchall()}
        self.assertIn("hard-special-1", today_slugs_after)


if __name__ == "__main__":
    unittest.main()
