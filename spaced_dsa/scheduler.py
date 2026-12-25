"""FSRS-inspired decay, avoidance scoring, prerequisite readiness, and daily slate selection."""

import datetime as dt
import math
import time

from spaced_dsa import config, db, leetcode, llm, notifier


def concept_need(row, now: float) -> tuple[float, float]:
    days_since = 30.0 if row["last_practiced"] <= 0 else max(0.0, (now - row["last_practiced"]) / 86400.0)
    retrievability = math.exp(-days_since / max(1.0, row["stability"]))
    staleness_bonus = min(0.5, days_since / 120.0) if (row["last_practiced"] > 0 and days_since >= 30.0) else 0.0
    need = (1.0 - retrievability) + 0.65 * row["skips"] + staleness_bonus
    return need, retrievability


def compute_unlocked_tier(conn) -> int:
    """Unlock higher topic tiers strictly via concept mastery & stability (no raw solve-count shortcuts)."""
    rows = conn.execute("SELECT name, last_practiced, stability FROM concepts").fetchall()
    tier_total = {0: 0, 1: 0, 2: 0, 3: 0, 4: 0}
    tier_mastered = {0: 0, 1: 0, 2: 0, 3: 0, 4: 0}
    for r in rows:
        t = config.CONCEPT_TIERS.get(r["name"], 1)
        tier_total[t] += 1
        if r["last_practiced"] > 0 and r["stability"] >= 7.0:
            tier_mastered[t] += 1

    def mastery(t: int) -> float:
        return 1.0 if tier_total[t] == 0 else tier_mastered[t] / tier_total[t]

    unlocked = 1
    if mastery(1) >= 0.40:
        unlocked = 2
    if unlocked >= 2 and mastery(2) >= 0.40:
        unlocked = 3
    if unlocked >= 3 and mastery(3) >= 0.45:
        unlocked = 4
    return unlocked


def problem_tier(prob: dict) -> int:
    tags = prob.get("concepts", [])
    return max((config.CONCEPT_TIERS.get(c, 3) for c in tags), default=3)


def is_problem_allowed(prob: dict, unlocked_tier: int) -> bool:
    if problem_tier(prob) > unlocked_tier:
        return False
    if unlocked_tier < 2 and prob["difficulty"] == "Hard":
        return False
    return True


def score_problem(prob, need_map, retr_map=None, skip_map=None, prefer_medium=True, step_down=False):
    tags = prob.get("concepts", [])
    if not tags:
        return 0.0
    max_need = max(need_map.get(c, 0.5) for c in tags)
    avg_need = sum(need_map.get(c, 0.5) for c in tags) / len(tags)
    diff = prob["difficulty"]
    if step_down:
        diff_bonus = {"Easy": 2.5, "Medium": 2.0, "Hard": 0.5}.get(diff, 1.0)
    elif prefer_medium:
        diff_bonus = config.DIFF_WEIGHT.get(diff, 1.0)
    else:
        diff_bonus = 1.0

    # Rewarding pacing: boost doable Mediums (ac_rate >= 45%) unless stepping down, and soften brutal traps (< 35%)
    ac = prob.get("ac_rate", 50.0)
    if step_down:
        ac_mult = 1.0
    elif diff == "Medium" and ac >= 45.0:
        ac_mult = 1.25
    elif ac < 35.0:
        ac_mult = 0.75
    else:
        ac_mult = 1.0

    readiness = 1.0
    if retr_map is not None:
        for c in tags:
            for prereq in config.PREREQUISITES.get(c, []):
                if retr_map.get(prereq, 0.0) < 0.50 or (skip_map and skip_map.get(prereq, 0) >= 2):
                    readiness = 0.65
                    break

    curriculum_bias = max(0.0, 1.0 - prob["order"] / 2000.0)
    core_bonus = 0.35 if prob.get("slug") in config.CORE_INTERVIEW_150 else 0.0
    return ((0.7 * max_need + 0.3 * avg_need) * diff_bonus * ac_mult * readiness) + curriculum_bias + core_bonus


def _pick_revision_problem(conn, catalog, solved_slugs, decaying, chosen_slugs, now: float):
    """Select a previously solved problem for revision, prioritizing struggled & high-frequency interview problems."""
    if not solved_slugs:
        return None
    solved_rows = conn.execute("SELECT slug, last_rating, solved_at FROM solved").fetchall()
    solved_meta = {r["slug"]: (r["last_rating"] or 1, r["solved_at"] or 0.0) for r in solved_rows}

    def rev_key(p):
        slug = p["slug"]
        rating, solved_at = solved_meta.get(slug, (1, 0.0))
        is_struggled = 1 if rating >= 4 else 0
        is_core = 1 if slug in config.CORE_INTERVIEW_150 else 0
        diff_w = config.DIFF_WEIGHT.get(p["difficulty"], 1.0)
        days_old = min(90.0, max(0.0, (now - solved_at) / 86400.0))
        return (is_struggled, is_core, rating, diff_w, days_old)

    # 1. Decaying concept revision (prioritizing core interview & struggled problems)
    if decaying:
        decaying.sort(key=lambda x: x[1])
        weak_concept = decaying[0][0]
        rev_pool = [
            p for p in catalog
            if p["slug"] in solved_slugs and p["slug"] not in chosen_slugs and weak_concept in p["concepts"]
        ]
        if rev_pool:
            rev_pool.sort(key=rev_key, reverse=True)
            return f"revise:{weak_concept}", rev_pool[0]

    # 2. Struggled solved problems (rating >= 4, >= 3 days old)
    struggled_pool = [
        p for p in catalog
        if p["slug"] in solved_slugs
        and p["slug"] not in chosen_slugs
        and solved_meta.get(p["slug"], (1, 0.0))[0] >= 4
        and solved_meta.get(p["slug"], (1, 0.0))[1] <= now - 3 * 86400
    ]
    if struggled_pool:
        struggled_pool.sort(key=rev_key, reverse=True)
        return "revise:struggled", struggled_pool[0]

    # 3. Always-on high-frequency solved revision (for problems solved >= 3 days ago)
    eligible = [
        p for p in catalog
        if p["slug"] in solved_slugs
        and p["slug"] not in chosen_slugs
        and solved_meta.get(p["slug"], (1, 0.0))[1] <= now - 3 * 86400
    ]
    if eligible:
        eligible.sort(key=rev_key, reverse=True)
        best = eligible[0]
        tag = "revise:core-interview" if best["slug"] in config.CORE_INTERVIEW_150 else "revise:spaced"
        return tag, best
    return None


def pick_special_problem(unsolved, need_map, conn, step_down_special: bool = False):
    """Pick a 4th stretch problem (Hard-prioritized normally, or stepped down to doable Medium after a skipped special)."""
    if not unsolved:
        return None
    if step_down_special:
        pool = [p for p in unsolved if p["difficulty"] in ("Medium", "Easy")] or unsolved
    else:
        pool = [p for p in unsolved if p["difficulty"] in ("Hard", "Medium")] or unsolved
    weak_rows = conn.execute(
        "SELECT name FROM concepts WHERE stability <= 7.0 OR skips > 0"
    ).fetchall()
    weak_set = {r["name"] for r in weak_rows}
    strong_rows = conn.execute(
        "SELECT name FROM concepts WHERE stability >= 15.0 AND skips = 0"
    ).fetchall()
    strong_set = {r["name"] for r in strong_rows}

    def special_score(p):
        if step_down_special:
            diff_w = {"Medium": 3.5, "Hard": 1.2, "Easy": 1.0}.get(p["difficulty"], 1.0)
            ac_bonus = 0.8 if p.get("ac_rate", 50.0) >= 45.0 else 0.0
        else:
            diff_w = {"Hard": 3.5, "Medium": 2.0, "Easy": 0.5}.get(p["difficulty"], 1.0)
            ac_bonus = 0.0
        tags = set(p.get("concepts", []))
        multi_bonus = min(len(tags), 4) * 0.6
        bridge_bonus = 1.6 if (tags.intersection(weak_set) and tags.intersection(strong_set)) else (1.0 if tags.intersection(weak_set) else 0.0)
        need_avg = sum(need_map.get(c, 0.5) for c in tags) / max(1, len(tags))
        return diff_w * (1.0 + need_avg) + multi_bonus + bridge_bonus + ac_bonus

    pool.sort(key=special_score, reverse=True)
    return pool[0]


def generate_daily_slate(conn, catalog, dry_run: bool = False):
    today = dt.date.today().isoformat()
    existing = conn.execute("SELECT * FROM daily_slate WHERE date = ?", (today,)).fetchall()
    if existing:
        print(f"Slate for {today} already exists ({len(existing)} problems).")
        if not dry_run:
            return

    db.rollup_previous_skips(conn, catalog, today)
    now = time.time()
    cooldown_cutoff = (dt.date.fromisoformat(today) - dt.timedelta(days=4)).isoformat()
    yesterday = (dt.date.fromisoformat(today) - dt.timedelta(days=1)).isoformat()
    recent_skipped = conn.execute(
        "SELECT date, slug, slot_type FROM daily_slate WHERE status = 'skipped' AND date >= ? AND date < ?",
        (cooldown_cutoff, today),
    ).fetchall()
    recent_skipped_slugs = {r["slug"] for r in recent_skipped}
    skipped_yesterday = [r for r in recent_skipped if r["date"] == yesterday]
    step_down_special = any(r["slot_type"] == "special" for r in skipped_yesterday)
    yesterday_skip_count = len(skipped_yesterday)

    solved_slugs = {r["slug"] for r in conn.execute("SELECT slug FROM solved").fetchall()}
    by_slug = {p["slug"]: p for p in catalog}

    concept_rows = conn.execute("SELECT * FROM concepts").fetchall()
    need_map, retr_map, skip_map = {}, {}, {}
    for r in concept_rows:
        need, retr = concept_need(r, now)
        need_map[r["name"]] = need
        retr_map[r["name"]] = retr
        skip_map[r["name"]] = r["skips"]

    unsolved_all = [p for p in catalog if p["slug"] not in solved_slugs]
    unlocked_tier = compute_unlocked_tier(conn)
    unsolved_allowed = [p for p in unsolved_all if is_problem_allowed(p, unlocked_tier)] or unsolved_all
    unsolved = [p for p in unsolved_allowed if p["slug"] not in recent_skipped_slugs] or unsolved_allowed
    chosen = []
    chosen_slugs = set()

    # Slot 1: Progressive follow-up chain (from Groq queue if precursor was solved, else concept match)
    q_row = conn.execute("SELECT value FROM meta WHERE key = 'followup_queue'").fetchone()
    queue = [s for s in (q_row["value"].split(",") if q_row and q_row["value"] else []) if s and s in by_slug and s not in solved_slugs]
    unsolved_set = {p["slug"] for p in unsolved}
    while queue:
        nxt_slug = queue.pop(0)
        if nxt_slug in unsolved_set:
            chosen.append(("follow-up", by_slug[nxt_slug]))
            chosen_slugs.add(nxt_slug)
            break
    if not dry_run:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('followup_queue', ?)", (",".join(queue),))

    if not chosen:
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
                        len(last_tags.intersection(p["concepts"])) * config.DIFF_WEIGHT.get(p["difficulty"], 1.0),
                        -abs(p["order"] - last_prob["order"]),
                    ),
                    reverse=True,
                )
                p1 = followups[0]
                chosen.append(("follow-up", p1))
                chosen_slugs.add(p1["slug"])

    # Slot 2: Highest-need / most-skipped concepts
    top_skipped = sorted(skip_map.items(), key=lambda x: x[1], reverse=True)
    forced_concept = top_skipped[0][0] if top_skipped and top_skipped[0][1] >= 2 else None
    step_down = bool(forced_concept and skip_map[forced_concept] >= 3) or yesterday_skip_count >= 2

    candidates = [p for p in unsolved if p["slug"] not in chosen_slugs]
    if forced_concept:
        forced_pool = [p for p in candidates if forced_concept in p["concepts"]]
        if forced_pool:
            forced_pool.sort(key=lambda p: score_problem(p, need_map, retr_map, skip_map, True, step_down), reverse=True)
            p2 = forced_pool[0]
            chosen.append((f"focus:{forced_concept}", p2))
            chosen_slugs.add(p2["slug"])

    # Dynamic Revision slot: decaying concept, struggled solve, or high-frequency core interview solved problem
    decaying = [
        (c, retr_map[c])
        for c in retr_map
        if retr_map[c] < config.DECAY_THRESHOLD
        and conn.execute("SELECT last_practiced FROM concepts WHERE name = ?", (c,)).fetchone()["last_practiced"] > 0
    ]
    rev_pick = _pick_revision_problem(conn, catalog, solved_slugs, decaying, chosen_slugs, now)
    if rev_pick:
        rev_tag, rev_prob = rev_pick
        chosen.append((rev_tag, rev_prob))
        chosen_slugs.add(rev_prob["slug"])

    # Fill remaining slots up to 3 with progressive Medium-prioritized problems
    while len(chosen) < 3:
        rem = [p for p in unsolved if p["slug"] not in chosen_slugs]
        if not rem:
            break
        if forced_concept and len(chosen) < 2:
            pool = [p for p in rem if forced_concept in p["concepts"]] or rem
        else:
            pool = rem
        pool.sort(key=lambda p: score_problem(p, need_map, retr_map, skip_map, True, step_down), reverse=True)
        pick = pool[0]
        chosen.append(("progressive", pick))
        chosen_slugs.add(pick["slug"])

    # Slot 4: 1 Special Problem (Harder stretch / multi-concept blind challenge, or stepped down if skipped yesterday)
    rem_special = [p for p in unsolved if p["slug"] not in chosen_slugs]
    special = pick_special_problem(rem_special, need_map, conn, step_down_special=step_down_special)
    if special:
        chosen.append(("special", special))
        chosen_slugs.add(special["slug"])

    if not dry_run:
        for slot_type, p in chosen:
            conn.execute(
                "INSERT OR IGNORE INTO daily_slate (date, slug, slot_type, status) VALUES (?, ?, ?, 'pending')",
                (today, p["slug"], slot_type),
            )
        conn.commit()

    missed = [c for c, s in top_skipped[:3] if s > 0]
    st_r = conn.execute("SELECT value FROM meta WHERE key = 'streak'").fetchone()
    xp_r = conn.execute("SELECT value FROM meta WHERE key = 'xp'").fetchone()
    streak_txt = f"  |  {st_r['value']}d streak · {xp_r['value'] if xp_r else 0} XP" if st_r else ""
    lines = [f"*SpacedDSA · {today}*{streak_txt}"]
    short_diff = {"Easy": "Easy", "Medium": "Med", "Hard": "Hard"}
    for i, (slot_type, p) in enumerate(chosen, 1):
        d = short_diff.get(p["difficulty"], p["difficulty"])
        url = p.get("leetcode_url") or f"https://leetcode.com/problems/{p['slug']}/"
        badge = " ★" if slot_type == "special" else (" _(revise)_" if slot_type.startswith("revise:") else (" _(focus)_" if slot_type.startswith("focus:") else ""))
        lines.append(f"{i}. [{p['title']}]({url}) · `{d}`{badge}")

    if missed:
        ctx = llm.build_llm_context(conn, catalog)
        refresher = llm.call_groq(
            f"{ctx}\nSkipped concepts: {', '.join(missed)}. "
            "Give a 2-sentence ultra-concise pattern reminder to help them start today's problem.",
            conn=conn,
            ttl_hours=168.0,
        )
        lines.append(f"\n_Focus:_ {', '.join(missed)}" + (f" — {refresher}" if refresher else ""))

    notifier.send_whatsapp("\n".join(lines), dry_run=dry_run)


def check_and_replenish_slate(conn, catalog, dry_run: bool = False):
    """Auto-queue 2 bonus problems if all 3+ regular dailies are solved, and 1 new special if special is solved."""
    today = dt.date.today().isoformat()
    rows = conn.execute("SELECT slug, slot_type, status FROM daily_slate WHERE date = ?", (today,)).fetchall()
    if not rows:
        return

    now = time.time()
    solved_slugs = {r["slug"] for r in conn.execute("SELECT slug FROM solved").fetchall()}
    slate_slugs = {r["slug"] for r in rows}
    unsolved = [p for p in catalog if p["slug"] not in solved_slugs and p["slug"] not in slate_slugs]
    if not unsolved:
        return

    concept_rows = conn.execute("SELECT * FROM concepts").fetchall()
    need_map, retr_map, skip_map = {}, {}, {}
    for r in concept_rows:
        need, retr = concept_need(r, now)
        need_map[r["name"]] = need
        retr_map[r["name"]] = retr
        skip_map[r["name"]] = r["skips"]

    added = []
    regular = [r for r in rows if r["slot_type"] != "special"]
    # Partitioned 3 + 2: unlock 2 bonus once the initial 3 regular problems are all solved (max 5/day)
    # Bonus 2 must be equal or harder than the initial 3 (higher/equal difficulty rank & <= avg ac_rate)
    if len(regular) == 3 and all(r["status"] == "solved" for r in regular):
        by_slug = {p["slug"]: p for p in catalog}
        init_probs = [by_slug[r["slug"]] for r in regular if r["slug"] in by_slug]
        max_init_rank = max((config.DIFF_RANK.get(p["difficulty"], 2) for p in init_probs), default=2)
        avg_init_ac = sum(p.get("ac_rate", 50.0) for p in init_probs) / max(1, len(init_probs))
        unlocked_tier = compute_unlocked_tier(conn)
        eligible = [
            p for p in unsolved
            if is_problem_allowed(p, unlocked_tier)
            and config.DIFF_RANK.get(p["difficulty"], 2) >= max_init_rank
            and p.get("ac_rate", 50.0) <= avg_init_ac + 5.0
        ] or unsolved
        pool = sorted(eligible, key=lambda p: score_problem(p, need_map, retr_map, skip_map, True, False), reverse=True)
        for pick in pool[:2]:
            added.append(("bonus", pick))
            slate_slugs.add(pick["slug"])

    specials = [r for r in rows if r["slot_type"] == "special"]
    # Max 2 special problems per day, served 1 at a time
    if len(specials) == 1 and specials[0]["status"] == "solved":
        rem = [p for p in unsolved if p["slug"] not in slate_slugs]
        nxt = pick_special_problem(rem, need_map, conn)
        if nxt:
            added.append(("special", nxt))

    if not added:
        return
    if not dry_run:
        for slot_type, p in added:
            conn.execute(
                "INSERT OR IGNORE INTO daily_slate (date, slug, slot_type, status) VALUES (?, ?, ?, 'pending')",
                (today, p["slug"], slot_type),
            )
        conn.commit()

    lines = [f"*SpacedDSA Bonus Unlock ({today})*"]
    for i, (slot_type, p) in enumerate(added, 1):
        tags = ", ".join(p["concepts"][:3])
        label = "special — stretch challenge" if slot_type == "special" else "bonus"
        url = p.get("leetcode_url") or f"https://leetcode.com/problems/{p['slug']}/"
        lines.append(f"\n{i}. *{p['title']}* [{p['difficulty']}] ({label})\n   Topics: {tags}\n   {url}")
    notifier.send_whatsapp("\n".join(lines), dry_run=dry_run)


def send_reminder(conn, catalog, dry_run: bool = False):
    leetcode.sync_leetcode(conn, catalog, dry_run=dry_run)
    today = dt.date.today().isoformat()
    rows = conn.execute("SELECT slug, slot_type, status FROM daily_slate WHERE date = ?", (today,)).fetchall()
    if not rows:
        print(f"No slate found for {today}.")
        return
    pending = [r for r in rows if r["status"] != "solved"]
    if not pending:
        print("All daily problems solved; skipping reminder.")
        return
    by_slug = {p["slug"]: p for p in catalog}
    lines = [f"*SpacedDSA Reminder ({today})*", "Remaining problems from today's slate:"]
    for i, r in enumerate(pending, 1):
        p = by_slug.get(r["slug"])
        if p:
            lines.append(f"{i}. *{p['title']}* [{p['difficulty']}] - {p['leetcode_url']}")
    notifier.send_whatsapp("\n".join(lines), dry_run=dry_run)


def check_and_replenish_slate(conn, catalog, dry_run: bool = False):
    """Auto-queue 2 bonus problems if all 3+ regular dailies are solved, and 1 new special if special is solved."""
    today = dt.date.today().isoformat()
    rows = conn.execute("SELECT slug, slot_type, status FROM daily_slate WHERE date = ?", (today,)).fetchall()
    if not rows:
        return

    now = time.time()
    solved_slugs = {r["slug"] for r in conn.execute("SELECT slug FROM solved").fetchall()}
    slate_slugs = {r["slug"] for r in rows}
    unsolved = [p for p in catalog if p["slug"] not in solved_slugs and p["slug"] not in slate_slugs]
    if not unsolved:
        return

    concept_rows = conn.execute("SELECT * FROM concepts").fetchall()
    need_map, retr_map, skip_map = {}, {}, {}
    for r in concept_rows:
        need, retr = concept_need(r, now)
        need_map[r["name"]] = need
        retr_map[r["name"]] = retr
        skip_map[r["name"]] = r["skips"]

    added = []
    regular = [r for r in rows if r["slot_type"] != "special"]
    # Partitioned 3 + 2: unlock 2 bonus once the initial 3 regular problems are all solved (max 5/day)
    # Bonus 2 must be equal or harder than the initial 3 (higher/equal difficulty rank & <= avg ac_rate)
    if len(regular) == 3 and all(r["status"] == "solved" for r in regular):
        by_slug = {p["slug"]: p for p in catalog}
        init_probs = [by_slug[r["slug"]] for r in regular if r["slug"] in by_slug]
        max_init_rank = max((config.DIFF_RANK.get(p["difficulty"], 2) for p in init_probs), default=2)
        avg_init_ac = sum(p.get("ac_rate", 50.0) for p in init_probs) / max(1, len(init_probs))
        unlocked_tier = compute_unlocked_tier(conn)
        eligible = [
            p for p in unsolved
            if is_problem_allowed(p, unlocked_tier)
            and config.DIFF_RANK.get(p["difficulty"], 2) >= max_init_rank
            and p.get("ac_rate", 50.0) <= avg_init_ac + 5.0
        ] or unsolved
        pool = sorted(eligible, key=lambda p: score_problem(p, need_map, retr_map, skip_map, True, False), reverse=True)
        for pick in pool[:2]:
            added.append(("bonus", pick))
            slate_slugs.add(pick["slug"])

    specials = [r for r in rows if r["slot_type"] == "special"]
    # Max 2 special problems per day, served 1 at a time
    if len(specials) == 1 and specials[0]["status"] == "solved":
        rem = [p for p in unsolved if p["slug"] not in slate_slugs]
        nxt = pick_special_problem(rem, need_map, conn)
        if nxt:
            added.append(("special", nxt))

    if not added:
        return
    if not dry_run:
        for slot_type, p in added:
            conn.execute(
                "INSERT OR IGNORE INTO daily_slate (date, slug, slot_type, status) VALUES (?, ?, ?, 'pending')",
                (today, p["slug"], slot_type),
            )
        conn.commit()

    lines = [f"*SpacedDSA Bonus Unlock ({today})*"]
    for i, (slot_type, p) in enumerate(added, 1):
        tags = ", ".join(p["concepts"][:3])
        label = "special — stretch challenge" if slot_type == "special" else "bonus"
        url = p.get("leetcode_url") or f"https://leetcode.com/problems/{p['slug']}/"
        lines.append(f"\n{i}. *{p['title']}* [{p['difficulty']}] ({label})\n   Topics: {tags}\n   {url}")
    notifier.send_whatsapp("\n".join(lines), dry_run=dry_run)


def rate_problem(conn, catalog, slug: str, rating: int):
    """Apply 5-level post-solve mindset feedback to calibrate concept stability and revision priority."""
    scale = {
        1: ("Effortless / Instant", 2.2, 7.0),
        2: ("Solid / Minor Debug", 1.6, 5.0),
        3: ("Struggled / Independent", 1.1, 4.0),
        4: ("Needed Hint", 0.75, 3.0),
        5: ("Looked at Solution", 0.45, 2.0),
    }
    if rating not in scale:
        raise ValueError("Rating must be 1..5 (1=Effortless, 2=Solid, 3=Struggled, 4=Needed Hint, 5=Looked at Solution).")
    label, mult, floor = scale[rating]
    by_slug = {p["slug"]: p for p in catalog}
    today = dt.date.today().isoformat()

    conn.execute("UPDATE daily_slate SET rating = ? WHERE date = ? AND slug = ?", (rating, today, slug))
    conn.execute("UPDATE solved SET last_rating = ? WHERE slug = ?", (rating, slug))
    if slug in by_slug:
        for c in by_slug[slug]["concepts"]:
            row = conn.execute("SELECT stability FROM concepts WHERE name = ?", (c,)).fetchone()
            if row:
                new_stab = max(floor, min(180.0, row["stability"] * mult))
                conn.execute("UPDATE concepts SET stability = ? WHERE name = ?", (new_stab, c))
    conn.commit()
    print(f"Rated '{slug}' as {rating} ({label}); concept stability updated.")


def pick_next_problem_for_user(
    conn,
    catalog,
    topics: list[str] | None = None,
    difficulty: str | None = None,
    include_solved: bool = False,
):
    """Pick 1 problem deterministically matching optional topics/difficulty/solved constraints."""
    now = time.time()
    today = dt.date.today().isoformat()
    solved_slugs = {r["slug"] for r in conn.execute("SELECT slug FROM solved").fetchall()}
    slate_slugs = {r["slug"] for r in conn.execute("SELECT slug FROM daily_slate WHERE date = ?", (today,)).fetchall()}

    if include_solved:
        base_pool = [p for p in catalog if p["slug"] in solved_slugs and p["slug"] not in slate_slugs]
    else:
        base_pool = [p for p in catalog if p["slug"] not in solved_slugs and p["slug"] not in slate_slugs]

    if topics:
        topic_set = set(topics)
        base_pool = [p for p in base_pool if topic_set.intersection(p.get("concepts", []))]
    if difficulty:
        base_pool = [p for p in base_pool if p["difficulty"] == difficulty]

    if not base_pool:
        return None

    unlocked_tier = compute_unlocked_tier(conn)
    pool = [p for p in base_pool if is_problem_allowed(p, unlocked_tier)] or base_pool

    need_map, retr_map, skip_map = {}, {}, {}
    for r in conn.execute("SELECT * FROM concepts").fetchall():
        need, retr = concept_need(r, now)
        need_map[r["name"]] = need
        retr_map[r["name"]] = retr
        skip_map[r["name"]] = r["skips"]

    if include_solved:
        pool.sort(
            key=lambda p: (
                1 if p["slug"] in config.CORE_INTERVIEW_150 else 0,
                score_problem(p, need_map, retr_map, skip_map, prefer_medium=(difficulty is None), step_down=False),
            ),
            reverse=True,
        )
    else:
        pool.sort(key=lambda p: score_problem(p, need_map, retr_map, skip_map, prefer_medium=(difficulty is None), step_down=False), reverse=True)
    pick = pool[0]
    conn.execute(
        "INSERT OR IGNORE INTO daily_slate (date, slug, slot_type, status) VALUES (?, ?, 'extra', 'pending')",
        (today, pick["slug"]),
    )
    conn.commit()
    return pick


def award_streak_and_xp(conn, prob: dict, today: str | None = None) -> tuple[int, int]:
    """Update daily streak and award XP for a solved problem. Returns (streak, total_xp)."""
    day = today or dt.date.today().isoformat()
    xp_gain = {"Easy": 10, "Medium": 25, "Hard": 50}.get(prob.get("difficulty", "Medium"), 20)

    def _get_int(key: str, default: int = 0) -> int:
        r = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return int(r["value"]) if r and r["value"] else default

    total_xp = _get_int("xp", 0) + xp_gain
    streak = _get_int("streak", 0)
    best = _get_int("best_streak", 0)
    last_row = conn.execute("SELECT value FROM meta WHERE key = 'last_streak_date'").fetchone()
    last_day = last_row["value"] if last_row else ""

    if last_day != day:
        yesterday = (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()
        streak = (streak + 1) if last_day == yesterday else 1
        best = max(best, streak)
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('last_streak_date', ?)", (day,))
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('streak', ?)", (str(streak),))
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('best_streak', ?)", (str(best),))

    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('xp', ?)", (str(total_xp),))
    conn.commit()
    return streak, total_xp


def print_stats(conn):
    now = time.time()
    xp_r = conn.execute("SELECT value FROM meta WHERE key = 'xp'").fetchone()
    st_r = conn.execute("SELECT value FROM meta WHERE key = 'streak'").fetchone()
    best_r = conn.execute("SELECT value FROM meta WHERE key = 'best_streak'").fetchone()
    print(f"Streak: {st_r['value'] if st_r else 0}d (Best: {best_r['value'] if best_r else 0}d) | XP: {xp_r['value'] if xp_r else 0}")
    rows = conn.execute("SELECT * FROM concepts").fetchall()
    scored = []
    for r in rows:
        need, retr = concept_need(r, now)
        scored.append((need, retr, r["skips"], r["stability"], r["name"]))
    scored.sort(reverse=True)
    print("Top 10 Highest-Need Concepts:")
    for need, retr, skips, stab, name in scored[:10]:
        print(f"  {name:25s} | need={need:.2f} | retr={retr:.2f} | skips={skips} | stab={stab:.1f}d")
