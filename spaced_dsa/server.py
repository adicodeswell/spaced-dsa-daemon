"""Lightweight HTTP server for 1-tap feedback links and Twilio WhatsApp webhooks."""

import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from spaced_dsa import catalog, config, db, leetcode, scheduler


def make_handler(probs):
    class FeedbackHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path != "/rate":
                self.send_response(404)
                self.end_headers()
                return
            qs = parse_qs(parsed.query)
            slug = (qs.get("s") or [""])[0].strip()
            try:
                rating = int((qs.get("r") or ["0"])[0])
            except ValueError:
                rating = 0
            if not slug or rating not in (1, 2, 3, 4, 5):
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Invalid slug or rating (1-5).")
                return
            conn = db.get_db()
            scheduler.rate_problem(conn, probs, slug, rating)
            conn.close()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"<h3>Recorded rating {rating}/5 for {slug}.</h3>".encode("utf-8"))

        def do_POST(self):
            if urlparse(self.path).path != "/twilio-webhook":
                self.send_response(404)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            form = parse_qs(body)
            text = (form.get("ButtonPayload") or form.get("Body") or [""])[0].strip()
            replied_sid = (form.get("OriginalRepliedMessageSid") or [""])[0].strip()
            reply = "Reply 1-5 to rate your solve."
            if text in ("1", "2", "3", "4", "5"):
                conn = db.get_db()
                target_slug = None
                if replied_sid:
                    prompt_row = conn.execute(
                        "SELECT slug FROM feedback_prompts WHERE message_sid = ?", (replied_sid,)
                    ).fetchone()
                    if prompt_row:
                        target_slug = prompt_row["slug"]
                if not target_slug:
                    row = conn.execute("SELECT slug FROM solved ORDER BY solved_at DESC LIMIT 1").fetchone()
                    if row:
                        target_slug = row["slug"]
                if target_slug:
                    scheduler.rate_problem(conn, probs, target_slug, int(text))
                    reply = f"Saved {text}/5 for {target_slug}."
                conn.close()
            self.send_response(200)
            self.send_header("Content-Type", "text/xml; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"<Response><Message>{reply}</Message></Response>".encode("utf-8"))

        def log_message(self, format, *args):
            return

    return FeedbackHandler


def _telegram_poll_loop(probs):
    while True:
        try:
            conn = db.get_db()
            leetcode.poll_telegram_callbacks(conn, probs, dry_run=False)
            conn.close()
        except Exception:
            pass
        time.sleep(2)


def run_server(port: int | None = None):
    config.load_env()
    probs = catalog.load_catalog()
    threading.Thread(target=_telegram_poll_loop, args=(probs,), daemon=True).start()
    listen_port = port or int(os.getenv("FEEDBACK_PORT", "8765"))
    srv = HTTPServer(("0.0.0.0", listen_port), make_handler(probs))
    print(f"SpacedDSA feedback server listening on http://0.0.0.0:{listen_port}")
    srv.serve_forever()
