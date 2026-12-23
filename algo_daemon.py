#!/usr/bin/env python3
"""CLI entrypoint for SpacedDSA Progressive Daemon."""

import argparse
import datetime as dt

from spaced_dsa import catalog, config, db, leetcode, llm, scheduler, server


def main():
    config.load_env()
    parser = argparse.ArgumentParser(description="SpacedDSA Progressive Daemon")
    parser.add_argument("--sync", action="store_true", help="Sync recent LeetCode AC submissions")
    parser.add_argument("--backfill", action="store_true", help="Backfill full LeetCode solved history (uses LEETCODE_SESSION if set)")
    parser.add_argument("--daily", action="store_true", help="Generate and send today's 3-problem slate")
    parser.add_argument("--remind", action="store_true", help="Remind via WhatsApp if no daily problem is solved yet")
    parser.add_argument("--stuck", type=str, help="Log where you are stuck on today's slate")
    parser.add_argument("--rate", nargs=2, metavar=("SLUG", "RATING"), help="Rate solved problem (1=Effortless .. 5=Looked at Solution)")
    parser.add_argument("--serve", action="store_true", help="Run 1-tap HTTP feedback & Twilio webhook server")
    parser.add_argument("--stats", action="store_true", help="Show top avoided/decaying concepts")
    parser.add_argument("--dry-run", action="store_true", help="Preview without sending WhatsApp or saving slate")
    args = parser.parse_args()

    probs = catalog.load_catalog()
    conn = db.get_db()
    db.seed_concepts(conn, probs)

    if args.backfill:
        leetcode.backfill_leetcode(conn, probs)
    if args.sync:
        leetcode.sync_leetcode(conn, probs, dry_run=args.dry_run)
        if not args.dry_run and dt.datetime.now().hour >= 5:
            today = dt.date.today().isoformat()
            if not conn.execute("SELECT 1 FROM daily_slate WHERE date = ?", (today,)).fetchone():
                scheduler.generate_daily_slate(conn, probs, dry_run=False)
    if args.daily:
        scheduler.generate_daily_slate(conn, probs, dry_run=args.dry_run)
    if args.remind:
        scheduler.send_reminder(conn, probs, dry_run=args.dry_run)
    if args.stuck:
        llm.log_stuck(conn, probs, args.stuck)
    if args.rate:
        scheduler.rate_problem(conn, probs, args.rate[0], int(args.rate[1]))
    if args.serve:
        server.run_server()
    if args.stats:
        scheduler.print_stats(conn)
    if not any([args.sync, args.backfill, args.daily, args.remind, args.stuck, args.rate, args.serve, args.stats]):
        parser.print_help()


if __name__ == "__main__":
    main()
