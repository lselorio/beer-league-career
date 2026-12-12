#!/usr/bin/env python3
"""
Exports per-team / per-dashboard-group SQLite databases into compact static JSON
bundles under docs/<group>/data/:
  - core.json
  - players_detail.json
  - opponents_detail.json
  - seasons/<season_id>.json

For grouped dashboards (like 'beginner'), also exports per-member-team sub-bundles
under docs/<group>/data/<team_slug>/ so the frontend team filter chip filters
every tab cleanly and accurately.

Usage:
  python3 scripts/export_team_dashboard.py --group all
  python3 scripts/export_team_dashboard.py --group randy-savages
"""

import argparse
import datetime as dt
import json
import re
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))

from build_team_db import SHARED_NAME_ALIASES, canon_name as _canon_name

CONFIG_PATH = ROOT_DIR / "config" / "teams.json"
TEAMS_DIR = ROOT_DIR / "data" / "teams"
DOCS_DIR = ROOT_DIR / "docs"


def pct(w: int, t: int, otl: int, gp: int) -> float:
    if not gp:
        return 0.0
    return round(((w * 2 + t + otl) / (gp * 2)) * 100.0, 1)


def win_pct(w: int, gp: int) -> float:
    if not gp:
        return 0.0
    return round((w / gp) * 100.0, 1)


def per_game(val: int, gp: int) -> float:
    if not gp:
        return 0.0
    return round(val / gp, 2)


def parse_hour(time_raw: str | None) -> int | None:
    if not time_raw:
        return None
    s = time_raw.strip().upper()
    m = re.match(r"^(\d{1,2}):(\d{2})\s*(AM|PM)?$", s)
    if not m:
        return None
    h = int(m.group(1))
    ampm = m.group(3)
    if ampm == "PM" and h != 12:
        h += 12
    elif ampm == "AM" and h == 12:
        h = 0
    elif ampm is None and 5 <= h <= 11:
        h += 12
    return h


def infer_po_iso(date_raw: str | None, sid: str) -> str:
    """Convert historical playoff date_raw like 'Mar 02 11:00' or 'Feb 29 10:15' into YYYY-MM-DD.
    Winter seasons (sid ending in '09') play Jan–Jun playoffs in year+1; Summer ('05') in year.
    Uses a leap year (2020) when parsing month/day so Feb 29 (e.g. 2012-02-29) parses cleanly."""
    s = (date_raw or "").strip()
    base_yr = int(sid[:4])
    term = sid[4:]
    m = re.search(r"([A-Za-z]{3,9})\s+(\d{1,2})", s)
    if m:
        mon_str, day_str = m.group(1), m.group(2)
        for fmt in ("%Y %b %d", "%Y %B %d"):
            try:
                d = dt.datetime.strptime(f"2020 {mon_str} {day_str}", fmt)
                yr = base_yr + 1 if (term == "09" and d.month <= 6) else base_yr
                return f"{yr:04d}-{d.month:02d}-{d.day:02d}"
            except ValueError:
                pass
    yr = base_yr + 1 if term == "09" else base_yr
    return f"{yr:04d}-12-31"


def time_bucket(time_raw: str | None) -> str | None:
    h = parse_hour(time_raw)
    if h is None:
        return None
    if h < 18:
        return "Afternoon (<6:00 PM)"
    if h < 20:
        return "Early (6:00–7:45 PM)"
    if h < 22:
        return "Prime (8:00–9:45 PM)"
    return "Late (10:00 PM+)"


def determine_playoff_finish(season_row: dict, po_games: list[dict]) -> str:
    sid = season_row["season_id"]
    if season_row["status"] == "in_progress":
        return "In Progress"
    if season_row["status"] in ("not_found", "cancelled_no_games"):
        return "—"
    team_games = [g for g in po_games if g["involves_blue_devils"] and g["home_score"] is not None]
    if sid == "201909" and not team_games:
        return "Cancelled (COVID)"
    if not team_games:
        return "No Playoffs"

    fmt = season_row["playoff_format"]

    if fmt == "round_robin":
        # PlayoffRR.aspx DOM order is visual (Group A -> Semi 1 -> Final -> Semi 2 -> Group B),
        # so inspect stage priority explicitly instead of relying on list order.
        final_games = [
            g for g in team_games
            if "final" in (g["bracket_or_stage"] or "").lower()
            and "semi" not in (g["bracket_or_stage"] or "").lower()
        ]
        if final_games:
            return "Champions" if final_games[-1]["bd_result"] == "W" else "Finalist"
        semi_games = [g for g in team_games if "semi" in (g["bracket_or_stage"] or "").lower()]
        if semi_games:
            return "Semi-Final"
        return "Round Robin"

    if fmt == "lose2":
        def bracket_key(g: dict) -> str:
            st = (g["bracket_or_stage"] or "").lower()
            return "b" if "b division" in st else "a"

        last = team_games[-1]
        bkey = bracket_key(last)
        is_b = (bkey == "b")
        res = last["bd_result"]

        # Compare against the actual final played game in the same bracket
        # (works accurately for 4-team, 6-team, and 8-team double-elimination brackets)
        same_bracket_played = [
            g for g in po_games
            if g["home_score"] is not None and g["away_score"] is not None and bracket_key(g) == bkey
        ]
        bracket_final_game = same_bracket_played[-1] if same_bracket_played else last
        is_final_game = (
            last.get("id") == bracket_final_game.get("id")
            and last.get("game_slot") == bracket_final_game.get("game_slot")
        ) or (
            "final" in (last["bracket_or_stage"] or "").lower()
            and "semi" not in (last["bracket_or_stage"] or "").lower()
        )

        if is_final_game:
            if is_b:
                return "B Div Champs" if res == "W" else "B Div Finalist"
            return "A Div Champs" if res == "W" else "A Div Finalist"

        # Check if eliminated in the semi-final (the single game directly preceding the championship game(s))
        is_semi = "semi" in (last["bracket_or_stage"] or "").lower()
        if not is_semi and same_bracket_played:
            has_if_needed_played = "if needed" in (bracket_final_game.get("bracket_or_stage") or "").lower()
            semi_idx = -3 if has_if_needed_played else -2
            if len(same_bracket_played) >= abs(semi_idx):
                semi_game = same_bracket_played[semi_idx]
                if last.get("id") == semi_game.get("id") and last.get("game_slot") == semi_game.get("game_slot"):
                    is_semi = True
        if is_semi:
            return "B Div Semi-Final" if is_b else "Semi-Final"
        return "B Div Eliminated" if is_b else "Eliminated"

    return "Playoffs"


def make_split_entry(label: str, rows: list[dict]) -> dict:
    gp = len(rows)
    w = sum(1 for r in rows if r["result"] == "W")
    l = sum(1 for r in rows if r["result"] == "L")
    t = sum(1 for r in rows if r["result"] == "T")
    otl = sum(1 for r in rows if r["result"] == "OTL")
    gf = sum(r["gf"] or 0 for r in rows)
    ga = sum(r["ga"] or 0 for r in rows)
    return {
        "label": label,
        "gp": gp, "w": w, "l": l, "t": t, "otl": otl,
        "gf": gf, "ga": ga, "diff": gf - ga,
        "pts_pct": pct(w, t, otl, gp),
        "win_pct": win_pct(w, gp),
        "gf_pg": per_game(gf, gp),
        "ga_pg": per_game(ga, gp),
    }


def _st_parse_period(period_val) -> int | None:
    s = str(period_val or "").strip().upper()
    if s in ("1", "1ST"):
        return 1
    if s in ("2", "2ND"):
        return 2
    if s in ("3", "3RD"):
        return 3
    if "OT" in s or s == "4":
        return 4
    return None


def _st_period_maps(period_lengths: tuple[int, int, int] = (10, 10, 12)) -> tuple[dict[int, int], dict[int, int], int]:
    p1, p2, p3 = [int(x) * 60 for x in period_lengths]
    per_len = {1: p1, 2: p2, 3: p3, 4: 300}
    per_off = {1: 0, 2: p1, 3: p1 + p2, 4: p1 + p2 + p3}
    return per_len, per_off, p1 + p2 + p3


def _st_to_abs_sec(period_val, time_val, per_len: dict[int, int], per_off: dict[int, int], reg_end: int) -> int | None:
    pnum = _st_parse_period(period_val)
    if pnum is None:
        return None
    parts = str(time_val or "").strip().split(":")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return None
    rem = int(parts[0]) * 60 + int(parts[1])
    plen = per_len.get(pnum, per_len[1])
    elapsed_in_p = max(0, min(plen, plen - rem))
    return per_off.get(pnum, reg_end) + elapsed_in_p


def simulate_game_special_teams(
    goal_events: list[dict],
    pen_events: list[dict],
    period_lengths: tuple[int, int, int] = (10, 10, 12),
) -> dict:
    """
    Estimate Special Teams (PP/PK/SH) for a single timestamped True North game
    (supports both 10-10-12 905 clock and 15-15-15 416 Sunday/Monday clock, 2:00 stop-time minors).

    Each goal_event: {'key', 'is_bd' (0|1), 'period', 'time_remaining'}
    Each pen_event:  {'is_bd' (0|1), 'period', 'time_remaining', 'pim'}
    """
    per_len, per_off, reg_end = _st_period_maps(period_lengths)

    goals_at: dict[int, list[dict]] = defaultdict(list)
    for go in goal_events:
        t = _st_to_abs_sec(go.get("period"), go.get("time_remaining"), per_len, per_off, reg_end)
        if t is not None:
            goals_at[t].append(go)

    pens_at: dict[int, list[dict]] = defaultdict(list)
    for pn in pen_events:
        pim = int(pn.get("pim") or 0)
        if pim in (2, 4, 5):
            t = _st_to_abs_sec(pn.get("period"), pn.get("time_remaining"), per_len, per_off, reg_end)
            if t is not None:
                pens_at[t].append(pn)

    all_ts = list(goals_at.keys()) + list(pens_at.keys())
    game_end_t = max([reg_end] + all_ts)

    active: dict[int, list[dict]] = {0: [], 1: []}
    queued: dict[int, list[dict]] = {0: [], 1: []}
    pp_opps = {0: 0, 1: 0}
    in_pp = {0: False, 1: False}
    pp_sec = {0: 0, 1: 0}
    pp_goals = {0: 0, 1: 0}
    sh_goals = {0: 0, 1: 0}
    ev_goals = {0: 0, 1: 0}
    five_on_three = {0: 0, 1: 0}
    in_5v3 = {0: False, 1: False}
    coinc_cancelled = 0
    goal_tags: dict = {}
    last_t = 0

    def acc_toi(new_t: int):
        nonlocal last_t
        clamped = min(new_t, game_end_t)
        if clamped > last_t:
            dt_sec = clamped - last_t
            bd_sk = 5 - len(active[1])
            opp_sk = 5 - len(active[0])
            if bd_sk > opp_sk:
                pp_sec[1] += dt_sec
            elif opp_sk > bd_sk:
                pp_sec[0] += dt_sec
            last_t = clamped

    def update_pp_state(t: int, scored_ppg_team: int | None = None):
        bd_sk = 5 - len(active[1])
        opp_sk = 5 - len(active[0])
        now_pp = {1: bd_sk > opp_sk, 0: opp_sk > bd_sk}
        now_5v3 = {1: (bd_sk == 5 and opp_sk == 3), 0: (opp_sk == 5 and bd_sk == 3)}
        for team in (0, 1):
            if t < game_end_t:
                if now_pp[team] and not in_pp[team]:
                    pp_opps[team] += 1
                elif now_pp[team] and scored_ppg_team == team:
                    pp_opps[team] += 1
                if now_5v3[team] and not in_5v3[team]:
                    five_on_three[team] += 1
            in_pp[team] = now_pp[team]
            in_5v3[team] = now_5v3[team]

    def advance_to(t: int):
        while True:
            earliest_t = earliest_team = earliest_idx = None
            for team in (0, 1):
                for idx, slot in enumerate(active[team]):
                    if slot["end_t"] <= t:
                        if earliest_t is None or slot["end_t"] < earliest_t:
                            earliest_t, earliest_team, earliest_idx = slot["end_t"], team, idx
            if earliest_t is None:
                break
            acc_toi(earliest_t)
            slot = active[earliest_team][earliest_idx]
            slot["rem_segs"].pop(0)
            if slot["rem_segs"]:
                slot["end_t"] = earliest_t + slot["rem_segs"][0]
                # NHL rule: when the 1st 2-min segment of a 4-min double minor expires
                # naturally and the 2nd segment starts with game time remaining, the
                # advantaged team (if currently on a PP) begins a 2nd PP opportunity.
                adv_team = 1 - earliest_team
                if earliest_t < game_end_t and (5 - len(active[adv_team])) > (5 - len(active[earliest_team])):
                    pp_opps[adv_team] += 1
            else:
                active[earliest_team].pop(earliest_idx)
                if queued[earliest_team]:
                    q = queued[earliest_team].pop(0)
                    q["end_t"] = earliest_t + q["rem_segs"][0]
                    active[earliest_team].append(q)
            update_pp_state(earliest_t)
        acc_toi(t)

    for cur_t in sorted(set(goals_at.keys()) | set(pens_at.keys())):
        advance_to(cur_t)
        update_pp_state(cur_t)

        # 1. Process Goals at cur_t BEFORE new penalties at the exact same timestamp
        for go in goals_at.get(cur_t, []):
            team = 1 if go["is_bd"] else 0
            opp = 1 - team
            t_sk = 5 - len(active[team])
            o_sk = 5 - len(active[opp])
            if t_sk > o_sk:
                strength = "PP"
                pp_goals[team] += 1
                exp_cands = [(i, s) for i, s in enumerate(active[opp]) if s["expirable"]]
                if exp_cands:
                    exp_cands.sort(key=lambda x: x[1]["end_t"])
                    idx_e, slot = exp_cands[0]
                    slot["rem_segs"].pop(0)
                    if slot["rem_segs"]:
                        slot["end_t"] = cur_t + slot["rem_segs"][0]
                    else:
                        active[opp].pop(idx_e)
                        if queued[opp]:
                            q = queued[opp].pop(0)
                            q["end_t"] = cur_t + q["rem_segs"][0]
                            active[opp].append(q)
                update_pp_state(cur_t, scored_ppg_team=team)
            elif t_sk < o_sk:
                strength = "SH"
                sh_goals[team] += 1
            else:
                strength = "EV"
                ev_goals[team] += 1
            goal_tags[go["key"]] = (strength, f"{t_sk}v{o_sk}")

        # 2. Process Penalties at cur_t with exact coincidental cancellation
        plist = pens_at.get(cur_t, [])
        if plist:
            units: dict[int, list[int]] = {0: [], 1: []}
            for pn in plist:
                units[1 if pn["is_bd"] else 0].append(int(pn["pim"]))

            for val in (5, 4, 2):
                while val in units[0] and val in units[1]:
                    units[0].remove(val)
                    units[1].remove(val)
                    coinc_cancelled += 1

            for a, b in ((0, 1), (1, 0)):
                while 4 in units[a] and units[b].count(2) >= 2:
                    units[a].remove(4)
                    units[b].remove(2)
                    units[b].remove(2)
                    coinc_cancelled += 2

            for a, b in ((0, 1), (1, 0)):
                while 4 in units[a] and 2 in units[b]:
                    units[a].remove(4)
                    units[b].remove(2)
                    units[a].append(2)
                    coinc_cancelled += 1

            for team in (0, 1):
                for val in units[team]:
                    if val == 2:
                        slot = {"rem_segs": [120], "expirable": True, "end_t": cur_t + 120}
                    elif val == 4:
                        slot = {"rem_segs": [120, 120], "expirable": True, "end_t": cur_t + 120}
                    else:
                        slot = {"rem_segs": [300], "expirable": False, "end_t": cur_t + 300}
                    if len(active[team]) < 2:
                        active[team].append(slot)
                    else:
                        queued[team].append(slot)

            update_pp_state(cur_t)

    advance_to(game_end_t)

    return {
        "bd_ppg": pp_goals[1],
        "bd_ppo": pp_opps[1],
        "bd_shg": sh_goals[1],
        "bd_evg": ev_goals[1],
        "bd_pp_sec": pp_sec[1],
        "bd_5v3": five_on_three[1],
        "opp_ppg": pp_goals[0],
        "opp_ppo": pp_opps[0],
        "opp_shg": sh_goals[0],
        "opp_evg": ev_goals[0],
        "opp_pp_sec": pp_sec[0],
        "opp_5v3": five_on_three[0],
        "coinc_cancelled": coinc_cancelled,
        "goal_tags": goal_tags,
    }


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")


def export_bundle(db_path: Path, out_dir: Path, team_meta: dict, team_cfgs: list[dict]):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()

    name_aliases = dict(SHARED_NAME_ALIASES)
    pure_goalies: set[str] = set()
    for tc in team_cfgs:
        for k, v in (tc.get("name_aliases") or {}).items():
            name_aliases[k.lower()] = v
        for pg in (tc.get("pure_goalies") or []):
            pure_goalies.add(pg)

    # Determine period lengths: 416 Toronto (Sunday Savages, Monday Peter Griffins) = 15-15-15 stop-time;
    # 905 Brampton (Tar Heels, Beginner) = 10-10-12 stop-time.
    first_area = (team_cfgs[0].get("league_area") if team_cfgs else "") or ""
    cfg_pl = team_cfgs[0].get("period_lengths") if team_cfgs else None
    if cfg_pl and len(cfg_pl) == 3:
        period_lengths = (int(cfg_pl[0]), int(cfg_pl[1]), int(cfg_pl[2]))
    elif first_area == "416":
        period_lengths = (15, 15, 15)
    else:
        period_lengths = (10, 10, 12)
    clock_label = f"{period_lengths[0]}–{period_lengths[1]}–{period_lengths[2]}"
    hm_bucket_min = 3 if period_lengths == (15, 15, 15) else 2

    seasons_raw = [dict(r) for r in c.execute("SELECT * FROM seasons ORDER BY season_id").fetchall()]
    all_po_games = [dict(r) for r in c.execute("SELECT * FROM playoff_games ORDER BY season_id, id").fetchall()]
    po_games_by_sid = defaultdict(list)
    for pg in all_po_games:
        po_games_by_sid[pg["season_id"]].append(pg)

    seasons = []
    season_label_map = {}
    season_team_map = {}
    for s in seasons_raw:
        s["playoff_finish"] = determine_playoff_finish(s, po_games_by_sid[s["season_id"]])
        seasons.append(s)
        season_label_map[s["season_id"]] = s["label"]
        season_team_map[s["season_id"]] = s.get("team_name") or team_meta["display_name"]

    reg_games = [dict(r) for r in c.execute(
        "SELECT * FROM games WHERE game_type='regular' AND result IN ('W','L','T') ORDER BY date_iso, id"
    ).fetchall()]
    po_bs_games = [dict(r) for r in c.execute(
        "SELECT * FROM games WHERE game_type='playoff' AND result IN ('W','L','T','OTL') ORDER BY date_iso, id"
    ).fetchall()]

    reg_norm = [{
        "season_id": g["season_id"],
        "game_type": "regular",
        "rink": g["rink"] or "Unknown",
        "is_home": bool(g["is_blue_devils_home"]),
        "opponent": g["opponent_name"],
        "gf": g["bd_score"],
        "ga": g["opp_score"],
        "result": g["result"],
        "date_iso": g["date_iso"] or "",
        "time_raw": g["time_raw"],
        "term": "summer" if g["season_id"].endswith("05") else "winter",
    } for g in reg_games]

    po_bs_by_gid = {g["game_id"]: g for g in po_bs_games if g.get("game_id")}

    po_all_norm = []
    for pg in all_po_games:
        if not pg["involves_blue_devils"] or pg["home_score"] is None or pg["away_score"] is None:
            continue
        bs = po_bs_by_gid.get(pg["game_id"])
        if bs:
            is_home = bool(bs["is_blue_devils_home"])
            opp = bs["opponent_name"]
            gf = bs["bd_score"]
            ga = bs["opp_score"]
            res = bs["result"]
            rink = bs["rink"] or pg["rink"] or "Unknown"
            traw = bs["time_raw"]
            diso = bs["date_iso"] or infer_po_iso(pg["date_raw"], pg["season_id"])
        else:
            is_home = bool(pg.get("is_team_home"))
            opp = pg["away_team"] if is_home else pg["home_team"]
            gf = pg["home_score"] if is_home else pg["away_score"]
            ga = pg["away_score"] if is_home else pg["home_score"]
            res = pg["bd_result"]
            rink = pg["rink"] or "Unknown"
            tm = re.search(r"(\d{1,2}:\d{2})", pg["date_raw"] or "")
            traw = tm.group(1) if tm else None
            diso = infer_po_iso(pg["date_raw"], pg["season_id"])
        po_all_norm.append({
            "season_id": pg["season_id"],
            "game_type": "playoff",
            "rink": rink,
            "is_home": is_home,
            "opponent": opp,
            "gf": gf,
            "ga": ga,
            "result": res,
            "date_iso": diso or "",
            "time_raw": traw,
            "term": "summer" if pg["season_id"].endswith("05") else "winter",
        })

    po_bs_norm = [x for x in po_all_norm if x["season_id"] >= "202405"]

    era_label = team_meta.get("era_label") or ""
    franchise_totals = {
        "regular": make_split_entry("Regular Season", reg_norm),
        "playoffs_all": make_split_entry(f"Playoffs ({era_label})" if era_label else "Playoffs", po_all_norm),
        "playoffs_boxscore_era": make_split_entry("Playoffs (Box Scores)", po_bs_norm),
        "regular_boxscore_era": make_split_entry("Regular Season (2024+)", [x for x in reg_norm if x["season_id"] >= "202405"]),
        "combined": make_split_entry("All Games", reg_norm + po_all_norm),
    }

    banners = {
        "championships": [
            {"season_id": s["season_id"], "label": s["label"], "division": s["division_name"],
             "title": s["playoff_finish"], "team_name": s.get("team_name")}
            for s in seasons if "Champs" in s["playoff_finish"] or s["playoff_finish"] == "Champions"
        ],
        "finalists": [
            {"season_id": s["season_id"], "label": s["label"], "division": s["division_name"],
             "title": s["playoff_finish"], "team_name": s.get("team_name")}
            for s in seasons if "Finalist" in s["playoff_finish"]
        ],
        "first_place_regular": [
            {"season_id": s["season_id"], "label": s["label"], "division": s["division_name"],
             "status": s["status"], "record": f"{s['w']}-{s['l']}-{s['t']}", "team_name": s.get("team_name")}
            for s in seasons if s["standing_pos"] == 1 and s["status"] in ("played", "in_progress")
        ],
    }

    # --- Career Skaters ---
    sk_reg_rows = [dict(r) for r in c.execute("""
        SELECT player_name,
               COUNT(DISTINCT season_id) AS seasons,
               MIN(season_id) AS first_season,
               MAX(season_id) AS last_season,
               SUM(COALESCE(gp,0)) AS gp,
               SUM(COALESCE(g,0)) AS g,
               SUM(COALESCE(a,0)) AS a,
               SUM(COALESCE(pts,0)) AS pts,
               SUM(COALESCE(pim,0)) AS pim
        FROM player_season_stats
        WHERE COALESCE(gp,0) > 0 OR COALESCE(pts,0) > 0 OR COALESCE(pim,0) > 0
        GROUP BY player_name
    """).fetchall()]
    sk_reg_map = {r["player_name"]: r for r in sk_reg_rows}

    sk_reg24_map = {r["player_name"]: dict(r) for r in c.execute("""
        SELECT player_name,
               SUM(COALESCE(gp,0)) AS gp, SUM(COALESCE(g,0)) AS g,
               SUM(COALESCE(a,0)) AS a, SUM(COALESCE(pts,0)) AS pts, SUM(COALESCE(pim,0)) AS pim
        FROM player_season_stats
        WHERE COALESCE(gp,0) > 0 AND season_id >= '202405'
        GROUP BY player_name
    """).fetchall()}

    sk_po_map = {r["player_name"]: dict(r) for r in c.execute("""
        SELECT player_name,
               COUNT(DISTINCT season_id) AS seasons, COUNT(*) AS gp,
               SUM(COALESCE(g,0)) AS g, SUM(COALESCE(a,0)) AS a,
               SUM(COALESCE(pts,0)) AS pts, SUM(COALESCE(pim,0)) AS pim,
               SUM(CASE WHEN g >= 3 THEN 1 ELSE 0 END) AS hat_tricks
        FROM game_player_stats
        WHERE is_blue_devils=1 AND game_type='playoff'
        GROUP BY player_name
    """).fetchall()}

    sk_milestones = {r["player_name"]: dict(r) for r in c.execute("""
        SELECT player_name,
               SUM(CASE WHEN g >= 3 THEN 1 ELSE 0 END) AS hat_tricks,
               SUM(CASE WHEN pts >= 2 THEN 1 ELSE 0 END) AS multi_pt_games,
               MAX(pts) AS max_pts_game,
               MAX(g) AS max_g_game
        FROM game_player_stats
        WHERE is_blue_devils=1 AND game_type='regular'
        GROUP BY player_name
    """).fetchall()}

    # Game-Winning Goals (GWG) from Winter 2012-13+ timestamped box scores
    # Official hockey rule: in any win (bd_score > opp_score), the (opp_score + 1)-th
    # chronological team goal is the GWG.
    def _gwg_parse_per(p):
        s = str(p or "").strip().upper()
        if s in ("1", "1ST"):
            return 1
        if s in ("2", "2ND"):
            return 2
        if s in ("3", "3RD"):
            return 3
        if "OT" in s or s == "4":
            return 4
        return None

    def _gwg_parse_rem(t):
        parts = str(t or "").strip().split(":")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            return int(parts[0]) * 60 + int(parts[1])
        return -1

    bd_goals_for_gwg = defaultdict(list)
    for gr in c.execute("""
        SELECT id, season_id, game_id, period, time_remaining, scorer_name
        FROM game_goals
        WHERE is_blue_devils = 1 AND season_id >= '201209'
        ORDER BY id
    """).fetchall():
        bd_goals_for_gwg[(gr["season_id"], gr["game_id"])].append(gr)

    gwg_goal_ids = set()
    gwg_reg_by_player = defaultdict(int)
    gwg_po_by_player = defaultdict(int)
    gwg_reg_by_player_season = defaultdict(int)

    for gw in c.execute("""
        SELECT game_id, season_id, game_type, bd_score, opp_score
        FROM games
        WHERE has_gamesheet = 1 AND season_id >= '201209' AND result = 'W'
    """).fetchall():
        glist = bd_goals_for_gwg[(gw["season_id"], gw["game_id"])]
        evs = []
        for x in glist:
            p = _gwg_parse_per(x["period"])
            if p is None:
                continue
            evs.append((p, -_gwg_parse_rem(x["time_remaining"]), x["id"], x["scorer_name"]))
        if len(evs) != (gw["bd_score"] or 0):
            continue
        evs.sort(key=lambda e: (e[0], e[1], e[2]))
        idx = gw["opp_score"] or 0
        if idx >= len(evs):
            continue
        _, _, gid_row, scorer = evs[idx]
        gwg_goal_ids.add(gid_row)
        if scorer:
            if gw["game_type"] == "playoff":
                gwg_po_by_player[scorer] += 1
            else:
                gwg_reg_by_player[scorer] += 1
                gwg_reg_by_player_season[(gw["season_id"], scorer)] += 1

    all_player_names = sorted(set(sk_reg_map.keys()) | set(sk_po_map.keys()))
    skaters_career = []
    for name in all_player_names:
        reg = sk_reg_map.get(name, {})
        reg24 = sk_reg24_map.get(name, {})
        po = sk_po_map.get(name, {})
        ms = sk_milestones.get(name, {})
        rgp = reg.get("gp", 0) or 0
        rpts = reg.get("pts", 0) or 0
        pgp = po.get("gp", 0) or 0
        ppts = po.get("pts", 0) or 0
        r24gp = reg24.get("gp", 0) or 0
        r24pts = reg24.get("pts", 0) or 0
        skaters_career.append({
            "player_name": name,
            "seasons": reg.get("seasons", 0) or 0,
            "first_season": reg.get("first_season"),
            "last_season": reg.get("last_season"),
            "gp": rgp, "g": reg.get("g", 0) or 0, "a": reg.get("a", 0) or 0,
            "pts": rpts, "pim": reg.get("pim", 0) or 0,
            "ppg": round(rpts / rgp, 2) if rgp else 0.0,
            "gpg": round((reg.get("g", 0) or 0) / rgp, 2) if rgp else 0.0,
            "gwg": gwg_reg_by_player.get(name, 0),
            "hat_tricks": ms.get("hat_tricks", 0) or 0,
            "multi_pt_games": ms.get("multi_pt_games", 0) or 0,
            "max_pts_game": ms.get("max_pts_game", 0) or 0,
            "po_seasons": po.get("seasons", 0) or 0,
            "po_gp": pgp, "po_g": po.get("g", 0) or 0, "po_a": po.get("a", 0) or 0,
            "po_pts": ppts, "po_pim": po.get("pim", 0) or 0,
            "po_ppg": round(ppts / pgp, 2) if pgp else 0.0,
            "po_gwg": gwg_po_by_player.get(name, 0),
            "po_hat_tricks": po.get("hat_tricks", 0) or 0,
            "reg24_gp": r24gp, "reg24_pts": r24pts,
            "reg24_ppg": round(r24pts / r24gp, 2) if r24gp else 0.0,
        })
    skaters_career.sort(key=lambda x: (-x["pts"], -x["g"], x["player_name"]))

    # --- Career Goalies ---
    g_wlt_reg = {r["bd_goalie"]: dict(r) for r in c.execute("""
        SELECT bd_goalie,
               COUNT(*) AS bs_gp,
               SUM(CASE WHEN result='W' THEN 1 ELSE 0 END) AS w,
               SUM(CASE WHEN result='L' THEN 1 ELSE 0 END) AS l,
               SUM(CASE WHEN result='T' THEN 1 ELSE 0 END) AS t,
               SUM(CASE WHEN opp_score=0 THEN 1 ELSE 0 END) AS bs_sho
        FROM games
        WHERE game_type='regular' AND bd_goalie IS NOT NULL AND bd_goalie != '' AND result IN ('W','L','T')
        GROUP BY bd_goalie
    """).fetchall()}

    g_po_bs = {r["bd_goalie"]: dict(r) for r in c.execute("""
        SELECT bd_goalie,
               COUNT(DISTINCT season_id) AS seasons,
               COUNT(*) AS gp,
               SUM(CASE WHEN result='W' THEN 1 ELSE 0 END) AS w,
               SUM(CASE WHEN result='L' THEN 1 ELSE 0 END) AS l,
               SUM(CASE WHEN result='OTL' THEN 1 ELSE 0 END) AS otl,
               SUM(COALESCE(opp_score,0)) AS ga,
               SUM(CASE WHEN opp_score=0 THEN 1 ELSE 0 END) AS sho
        FROM games
        WHERE game_type='playoff' AND bd_goalie IS NOT NULL AND bd_goalie != '' AND result IN ('W','L','T','OTL')
        GROUP BY bd_goalie
    """).fetchall()}

    goalies_career = []
    g_official_rows = [dict(r) for r in c.execute("SELECT * FROM v_goalie_career_stats").fetchall()]
    seen_goalies = set()
    for r in g_official_rows:
        name = r["player_name"]
        seen_goalies.add(name)
        wlt = g_wlt_reg.get(name, {})
        po = g_po_bs.get(name, {})
        pgp = po.get("gp", 0) or 0
        goalies_career.append({
            "player_name": name,
            "seasons": r["seasons"],
            "po_seasons": po.get("seasons", 0) or 0,
            "first_season": r["first_season"],
            "last_season": r["last_season"],
            "gp": r["gp"], "w": wlt.get("w", 0), "l": wlt.get("l", 0), "t": wlt.get("t", 0),
            "ga": r["ga"], "gaa": round(r["gaa"] or 0.0, 2), "sho": r["sho"],
            "po_gp": pgp, "po_w": po.get("w", 0), "po_l": po.get("l", 0), "po_otl": po.get("otl", 0),
            "po_ga": po.get("ga", 0), "po_gaa": round((po.get("ga", 0) / pgp), 2) if pgp else None,
            "po_sho": po.get("sho", 0),
        })
    for name, wlt in g_wlt_reg.items():
        if name not in seen_goalies:
            po = g_po_bs.get(name, {})
            pgp = po.get("gp", 0) or 0
            ga_row = c.execute("SELECT SUM(opp_score) FROM games WHERE game_type='regular' AND bd_goalie=?", (name,)).fetchone()[0] or 0
            s_row = c.execute("SELECT COUNT(DISTINCT season_id), MIN(season_id), MAX(season_id) FROM games WHERE game_type='regular' AND bd_goalie=?", (name,)).fetchone()
            goalies_career.append({
                "player_name": name, "seasons": s_row[0] or 1, "po_seasons": po.get("seasons", 0) or 0,
                "first_season": s_row[1], "last_season": s_row[2],
                "gp": wlt["bs_gp"], "w": wlt["w"], "l": wlt["l"], "t": wlt["t"],
                "ga": ga_row, "gaa": round(ga_row / wlt["bs_gp"], 2) if wlt["bs_gp"] else 0.0,
                "sho": wlt["bs_sho"],
                "po_gp": pgp, "po_w": po.get("w", 0), "po_l": po.get("l", 0), "po_otl": po.get("otl", 0),
                "po_ga": po.get("ga", 0), "po_gaa": round((po.get("ga", 0) / pgp), 2) if pgp else None,
                "po_sho": po.get("sho", 0),
            })

    # Pre-2024 historical playoff goalie aggregate
    pre24_po_rows = c.execute("""
        SELECT pg.season_id, pg.date_raw, pg.rink, pg.bracket_or_stage,
               pg.home_team, pg.away_team, pg.home_score, pg.away_score, pg.is_ot,
               pg.is_team_home, pg.bd_result
        FROM playoff_games pg
        WHERE pg.involves_blue_devils = 1
          AND pg.home_score IS NOT NULL AND pg.away_score IS NOT NULL
          AND pg.season_id < '202405'
        ORDER BY pg.season_id DESC, pg.id DESC
    """).fetchall()
    if pre24_po_rows:
        pre_sids = {r["season_id"] for r in pre24_po_rows}
        pre_gp = len(pre24_po_rows)
        pre_w = sum(1 for r in pre24_po_rows if r["bd_result"] == "W")
        pre_l = sum(1 for r in pre24_po_rows if r["bd_result"] == "L")
        pre_otl = sum(1 for r in pre24_po_rows if r["bd_result"] in ("OTL", "T"))
        pre_ga = 0
        pre_sho = 0
        for r in pre24_po_rows:
            opp_sc = r["away_score"] if r["is_team_home"] else r["home_score"]
            pre_ga += opp_sc
            if opp_sc == 0:
                pre_sho += 1
        goalies_career.append({
            "player_name": "Playoff Goalie",
            "is_pre2024_po": True,
            "seasons": 0,
            "po_seasons": len(pre_sids),
            "first_season": min(pre_sids),
            "last_season": max(pre_sids),
            "gp": 0, "w": 0, "l": 0, "t": 0, "ga": 0, "gaa": 0.0, "sho": 0,
            "po_gp": pre_gp, "po_w": pre_w, "po_l": pre_l, "po_otl": pre_otl,
            "po_ga": pre_ga, "po_gaa": round(pre_ga / pre_gp, 2), "po_sho": pre_sho,
        })
    goalies_career.sort(key=lambda x: (-x["gp"], -x["po_gp"], x["gaa"]))

    # --- Single-Season Records ---
    def build_single_season(term_filter: str | None) -> dict:
        where_term = f"AND s.term = '{term_filter}'" if term_filter else ""
        def q_ss(order_sql: str, extra_where: str = "", limit: int = 20) -> list[dict]:
            return [dict(r) for r in c.execute(f"""
                SELECT p.season_id, s.label AS season_label, s.division_name, s.term, s.team_name,
                       p.player_name, p.jersey, p.gp, p.g, p.a, p.pts, p.pim,
                       ROUND(CAST(p.pts AS REAL)/NULLIF(p.gp,0), 2) AS ppg
                FROM player_season_stats p
                JOIN seasons s ON s.season_id = p.season_id
                WHERE (COALESCE(p.gp,0) > 0 OR COALESCE(p.pts,0) > 0 OR COALESCE(p.pim,0) > 0) {where_term} {extra_where}
                ORDER BY {order_sql}, p.season_id DESC
                LIMIT {limit}
            """).fetchall()]
        # Single-season GWG leaders (Winter 2012-13+)
        ss_gwg_rows = []
        season_meta_map = {s["season_id"]: s for s in seasons}
        pss_lookup = {
            (r["season_id"], r["player_name"]): dict(r)
            for r in c.execute(
                "SELECT season_id, player_name, jersey, gp, g, a, pts, pim FROM player_season_stats WHERE COALESCE(gp,0) > 0 OR COALESCE(pts,0) > 0"
            ).fetchall()
        }
        for (sid_k, pname), gwg_cnt in gwg_reg_by_player_season.items():
            smeta = season_meta_map.get(sid_k)
            if not smeta or (term_filter and smeta["term"] != term_filter):
                continue
            pr = pss_lookup.get((sid_k, pname), {})
            ss_gwg_rows.append({
                "season_id": sid_k,
                "season_label": smeta["label"],
                "division_name": smeta["division_name"],
                "term": smeta["term"],
                "player_name": pname,
                "jersey": pr.get("jersey"),
                "gp": pr.get("gp", 0),
                "g": pr.get("g", 0),
                "a": pr.get("a", 0),
                "pts": pr.get("pts", 0),
                "pim": pr.get("pim", 0),
                "gwg": gwg_cnt,
            })
        ss_gwg_rows.sort(key=lambda r: (-r["gwg"], -r["g"], -r["pts"], r["season_id"]), reverse=False)
        return {
            "points": q_ss("p.pts DESC, p.g DESC", "AND p.pts > 0"),
            "goals": q_ss("p.g DESC, p.pts DESC", "AND p.g > 0"),
            "assists": q_ss("p.a DESC, p.pts DESC", "AND p.a > 0"),
            "pim": q_ss("p.pim DESC, p.gp ASC", "AND p.pim > 0"),
            "gwg": ss_gwg_rows[:20],
        }

    single_season_records = {
        "winter": build_single_season("winter"),
        "summer": build_single_season("summer"),
        "all": build_single_season(None),
    }

    playoff_boxscore_games = [{
        "game_id": g["game_id"],
        "season_id": g["season_id"],
        "season_label": season_label_map.get(g["season_id"], g["season_id"]),
        "date_iso": g["date_iso"],
        "bracket_or_stage": g["bracket_or_stage"],
        "rink": g["rink"],
        "is_home": bool(g["is_blue_devils_home"]),
        "opponent": g["opponent_name"],
        "bd_score": g["bd_score"],
        "opp_score": g["opp_score"],
        "result": g["result"],
        "is_ot": bool(g["is_ot"]),
        "bd_goalie": g["bd_goalie"],
    } for g in po_bs_games]

    # --- Rivalries ---
    opp_buckets = defaultdict(lambda: {"regular": [], "playoffs": []})
    for x in reg_norm:
        opp_buckets[x["opponent"]]["regular"].append(x)
    for x in po_all_norm:
        opp_buckets[x["opponent"]]["playoffs"].append(x)

    rivalries = []
    for opp, data in opp_buckets.items():
        if not opp:
            continue
        rivalries.append({
            "opponent": opp,
            "all": make_split_entry(opp, data["regular"] + data["playoffs"]),
            "regular": make_split_entry(opp, data["regular"]),
            "playoffs": make_split_entry(opp, data["playoffs"]),
        })
    rivalries.sort(key=lambda x: (-x["all"]["gp"], -x["all"]["w"]))

    # --- Opponent Players ---
    opp_player_rows = [dict(r) for r in c.execute("""
        SELECT gps.player_name, gps.game_type, gps.season_id, gps.game_id, gps.date_iso,
               gps.team_name, gps.g, gps.a, gps.pts, gps.pim, g.bd_score, g.opp_score, g.result
        FROM game_player_stats gps
        JOIN games g ON g.game_id = gps.game_id AND g.season_id = gps.season_id
        WHERE gps.is_blue_devils = 0
        ORDER BY gps.date_iso, gps.game_id
    """).fetchall()]

    opp_by_name = defaultdict(lambda: {"regular": [], "playoffs": [], "teams": set(), "seasons": set()})
    for r in opp_player_rows:
        name = (r["player_name"] or "").strip()
        if not name or name.lower().startswith("default "):
            continue
        bucket = "playoffs" if r["game_type"] == "playoff" else "regular"
        opp_by_name[name][bucket].append(r)
        if r["team_name"]:
            opp_by_name[name]["teams"].add(r["team_name"])
        opp_by_name[name]["seasons"].add(r["season_id"])

    def agg_opp_player(rows: list[dict]) -> dict:
        gp = len(rows)
        g = sum(r["g"] or 0 for r in rows)
        a = sum(r["a"] or 0 for r in rows)
        pts = sum(r["pts"] or 0 for r in rows)
        pim = sum(r["pim"] or 0 for r in rows)
        ht = sum(1 for r in rows if (r["g"] or 0) >= 3)
        return {"gp": gp, "g": g, "a": a, "pts": pts, "pim": pim,
                "ppg": round(pts / gp, 2) if gp else 0.0, "hat_tricks": ht}

    opponent_players = []
    for name, d in opp_by_name.items():
        all_rows = d["regular"] + d["playoffs"]
        opponent_players.append({
            "player_name": name,
            "teams": sorted(d["teams"]),
            "seasons": len(d["seasons"]),
            "first_season": min(d["seasons"]),
            "last_season": max(d["seasons"]),
            "all": agg_opp_player(all_rows),
            "regular": agg_opp_player(d["regular"]),
            "playoffs": agg_opp_player(d["playoffs"]),
        })
    opponent_players.sort(key=lambda x: (-x["all"]["pts"], -x["all"]["g"], -x["all"]["gp"]))

    # --- Opponent Goalies ---
    opp_goalie_rows = [dict(r) for r in c.execute("""
        SELECT
            CASE WHEN is_blue_devils_home=1 THEN away_goalie ELSE home_goalie END AS opp_goalie,
            game_id, season_id, game_type, date_iso, opponent_name,
            bd_score, opp_score, result, rink, bracket_or_stage
        FROM games
        WHERE has_gamesheet = 1 AND result IN ('W','L','T','OTL')
        ORDER BY date_iso DESC, game_id DESC
    """).fetchall()]

    og_by_key = defaultdict(lambda: {"names": defaultdict(int), "regular": [], "playoffs": [], "teams": set(), "seasons": set()})
    for r in opp_goalie_rows:
        raw_name = (r["opp_goalie"] or "").strip()
        if not raw_name or "default goal" in raw_name.lower():
            continue
        key = raw_name.lower()
        og_by_key[key]["names"][raw_name] += 1
        bucket = "playoffs" if r["game_type"] == "playoff" else "regular"
        og_by_key[key][bucket].append(r)
        if r["opponent_name"]:
            og_by_key[key]["teams"].add(r["opponent_name"])
        og_by_key[key]["seasons"].add(r["season_id"])

    def pick_display_name(counts: dict[str, int]) -> str:
        def score(nv):
            n, cnt = nv
            is_mixed = (not n.islower()) and (not n.isupper())
            return (1 if is_mixed else 0, cnt)
        best = max(counts.items(), key=score)[0]
        if best.islower() or best.isupper():
            best = best.title()
        return best

    def agg_opp_goalie(rows: list[dict]) -> dict:
        gp = len(rows)
        bd_w = sum(1 for r in rows if r["result"] == "W")
        bd_l = sum(1 for r in rows if r["result"] in ("L", "OTL"))
        bd_t = sum(1 for r in rows if r["result"] == "T")
        ga = sum(r["bd_score"] or 0 for r in rows)
        sho = sum(1 for r in rows if (r["bd_score"] or 0) == 0)
        return {
            "gp": gp,
            "opp_w": bd_l, "opp_l": bd_w, "opp_t": bd_t,
            "bd_w": bd_w, "bd_l": bd_l, "bd_t": bd_t,
            "ga": ga, "gaa": round(ga / gp, 2) if gp else 0.0, "sho": sho,
        }

    opponent_goalies = []
    og_key_to_display = {}
    for key, d in og_by_key.items():
        disp = pick_display_name(d["names"])
        og_key_to_display[key] = disp
        all_rows = d["regular"] + d["playoffs"]
        opponent_goalies.append({
            "player_name": disp,
            "teams": sorted(d["teams"]),
            "seasons": len(d["seasons"]),
            "first_season": min(d["seasons"]),
            "last_season": max(d["seasons"]),
            "all": agg_opp_goalie(all_rows),
            "regular": agg_opp_goalie(d["regular"]),
            "playoffs": agg_opp_goalie(d["playoffs"]),
        })
    opponent_goalies.sort(key=lambda x: (-x["all"]["gp"], x["all"]["gaa"], x["player_name"]))

    # --- Splits ---
    def home_away_pair(rows: list[dict]) -> dict:
        return {
            "home": make_split_entry("Home", [r for r in rows if r["is_home"]]),
            "away": make_split_entry("Away", [r for r in rows if not r["is_home"]]),
        }

    def group_splits(rows: list[dict], key_fn) -> list[dict]:
        grouped = defaultdict(list)
        for r in rows:
            k = key_fn(r)
            if k:
                grouped[k].append(r)
        out = [make_split_entry(k, v) for k, v in grouped.items()]
        out.sort(key=lambda x: -x["gp"])
        return out

    period_rows = [dict(r) for r in c.execute("""
        SELECT game_type, period, is_blue_devils, COUNT(*) AS goals
        FROM game_goals
        GROUP BY game_type, period, is_blue_devils
    """).fetchall()]

    def build_period_split(gtype_filter: set[str]) -> list[dict]:
        p_map = defaultdict(lambda: {"gf": 0, "ga": 0})
        for r in period_rows:
            if r["game_type"] not in gtype_filter:
                continue
            per = (r["period"] or "").strip().upper()
            if per in ("1", "2", "3"):
                key = f"Period {per}"
            elif "OT" in per or per == "4":
                key = "OT"
            else:
                continue
            if r["is_blue_devils"]:
                p_map[key]["gf"] += r["goals"]
            else:
                p_map[key]["ga"] += r["goals"]
        order = ["Period 1", "Period 2", "Period 3", "OT"]
        return [
            {"period": k, "gf": p_map[k]["gf"], "ga": p_map[k]["ga"], "diff": p_map[k]["gf"] - p_map[k]["ga"]}
            for k in order if p_map[k]["gf"] or p_map[k]["ga"]
        ]

    def parse_time_parts(time_raw: str | None) -> tuple[int | None, str | None, int | None, str | None]:
        if not time_raw:
            return None, None, None, None
        s = time_raw.strip().upper()
        m = re.match(r"^(\d{1,2}):(\d{2})\s*(AM|PM)?$", s)
        if not m:
            return None, None, None, None
        h, mn = int(m.group(1)), int(m.group(2))
        ampm = m.group(3)
        if ampm == "PM" and h != 12:
            h24 = h + 12
        elif ampm == "AM" and h == 12:
            h24 = 0
        elif ampm is None and 5 <= h <= 11:
            h24 = h + 12
        else:
            h24 = h
        h12 = h24 - 12 if h24 > 12 else (12 if h24 == 0 else h24)
        suf = "PM" if h24 >= 12 else "AM"
        return h24 * 60 + mn, f"{h12}:{mn:02d} {suf}", h24, f"{h12}:00–{h12}:59 {suf}"

    def group_time_splits(rows: list[dict], by_exact: bool) -> list[dict]:
        grouped = defaultdict(list)
        sort_keys = {}
        for r in rows:
            mins, exact_lbl, hr24, hr_lbl = parse_time_parts(r["time_raw"])
            if mins is None:
                continue
            k = exact_lbl if by_exact else hr_lbl
            sort_keys[k] = mins if by_exact else hr24
            grouped[k].append(r)
        out = [make_split_entry(k, v) for k, v in grouped.items()]
        out.sort(key=lambda x: sort_keys[x["label"]])
        return out

    MONTH_NAMES = [
        "", "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    ]

    def group_month_splits(rows: list[dict]) -> list[dict]:
        grouped = defaultdict(list)
        for r in rows:
            diso = r.get("date_iso") or ""
            if len(diso) >= 7 and diso[5:7].isdigit():
                mnum = int(diso[5:7])
                if 1 <= mnum <= 12:
                    grouped[mnum].append(r)
        out = []
        for mnum in sorted(grouped.keys()):
            e = make_split_entry(MONTH_NAMES[mnum], grouped[mnum])
            e["month_num"] = mnum
            e["short"] = MONTH_NAMES[mnum][:3]
            out.append(e)
        return out

    def group_margin_splits(rows: list[dict]) -> list[dict]:
        buckets = [
            ("1-Goal Games", "1G", lambda d: d == 1),
            ("2-Goal Games", "2G", lambda d: d == 2),
            ("3-Goal Games", "3G", lambda d: d == 3),
            ("4-Goal Games", "4G", lambda d: d == 4),
            ("5+ Goal Games (Mercy)", "5+G", lambda d: d >= 5),
            ("Tie Games (0-Goal)", "Tie", lambda d: d == 0),
        ]
        total_gp = len(rows)
        out = []
        for lbl, short_lbl, pred in buckets:
            sub = [r for r in rows if r["gf"] is not None and r["ga"] is not None and pred(abs(r["gf"] - r["ga"]))]
            if not sub:
                continue
            e = make_split_entry(lbl, sub)
            e["short"] = short_lbl
            e["share_pct"] = round(100.0 * len(sub) / total_gp, 1) if total_gp else 0.0
            out.append(e)
        return out

    splits = {
        "home_away": {
            "all": home_away_pair(reg_norm + po_all_norm),
            "regular": home_away_pair(reg_norm),
            "playoffs_all": home_away_pair(po_all_norm),
            "playoffs_boxscore": home_away_pair(po_bs_norm),
        },
        "by_month": {
            "all": group_month_splits(reg_norm + po_all_norm),
            "regular": group_month_splits(reg_norm),
            "playoffs_all": group_month_splits(po_all_norm),
            "playoffs_boxscore": group_month_splits(po_bs_norm),
        },
        "by_margin": {
            "all": group_margin_splits(reg_norm + po_all_norm),
            "regular": group_margin_splits(reg_norm),
            "playoffs_all": group_margin_splits(po_all_norm),
            "playoffs_boxscore": group_margin_splits(po_bs_norm),
        },
        "by_rink": {
            "all": group_splits(reg_norm + po_all_norm, lambda r: r["rink"]),
            "regular": group_splits(reg_norm, lambda r: r["rink"]),
            "playoffs_all": group_splits(po_all_norm, lambda r: r["rink"]),
            "playoffs_boxscore": group_splits(po_bs_norm, lambda r: r["rink"]),
        },
        "by_hour": {
            "all": group_time_splits(reg_norm + po_all_norm, by_exact=False),
            "regular": group_time_splits(reg_norm, by_exact=False),
            "playoffs_all": group_time_splits(po_all_norm, by_exact=False),
            "playoffs_boxscore": group_time_splits(po_bs_norm, by_exact=False),
        },
        "by_exact_time": {
            "all": group_time_splits(reg_norm + po_all_norm, by_exact=True),
            "regular": group_time_splits(reg_norm, by_exact=True),
            "playoffs_all": group_time_splits(po_all_norm, by_exact=True),
            "playoffs_boxscore": group_time_splits(po_bs_norm, by_exact=True),
        },
        "by_term": {
            "regular": group_splits(reg_norm, lambda r: "Summer" if r["term"] == "summer" else "Winter"),
            "playoffs_all": group_splits(po_all_norm, lambda r: "Summer" if r["term"] == "summer" else "Winter"),
        },
        "by_start_time": {
            "all": group_splits(reg_norm + po_all_norm, lambda r: time_bucket(r["time_raw"])),
            "regular": group_splits(reg_norm, lambda r: time_bucket(r["time_raw"])),
            "playoffs_all": group_splits(po_all_norm, lambda r: time_bucket(r["time_raw"])),
            "playoffs_boxscore": group_splits(po_bs_norm, lambda r: time_bucket(r["time_raw"])),
        },
        "by_period": {
            "all": build_period_split({"regular", "playoff"}),
            "regular": build_period_split({"regular"}),
            "playoffs": build_period_split({"playoff"}),
        },
    }

    # --- Period Situational Splits (2012-13+) ---
    goals_by_gid = defaultdict(list)
    for gr in c.execute("""
        SELECT season_id, game_id, is_blue_devils, period, time_remaining, scorer_name
        FROM game_goals
        ORDER BY id
    """).fetchall():
        goals_by_gid[(gr["season_id"], gr["game_id"])].append(gr)

    def _parse_per(p):
        if not p:
            return None
        s = str(p).strip().upper()
        if s in ("1", "1ST"): return 1
        if s in ("2", "2ND"): return 2
        if s in ("3", "3RD"): return 3
        if "OT" in s or s == "4": return 4
        return None

    def _parse_rem_sec(t):
        if not t:
            return -1
        parts = str(t).strip().split(":")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            return int(parts[0]) * 60 + int(parts[1])
        return -1

    # --- Goal-Timing Heatmap (2-min buckets for 10-10-12, 3-min buckets for 15-15-15, 2012-13+) ---
    hm_buckets = {
        m: defaultdict(lambda: [0, 0])
        for m in ("all", "regular", "playoffs")
    }
    hm_games = {"all": 0, "regular": 0, "playoffs": 0}
    hm_bucket_sec = hm_bucket_min * 60
    for gm in (reg_games + po_bs_games):
        if gm["season_id"] < "201209" or not gm["has_gamesheet"]:
            continue
        scopes = ["playoffs", "all"] if gm["game_type"] == "playoff" else ["regular", "all"]
        for sc in scopes:
            hm_games[sc] += 1
        for gr in goals_by_gid[(gm["season_id"], gm["game_id"])]:
            p = _parse_per(gr["period"])
            if p not in (1, 2, 3):
                continue
            rem = _parse_rem_sec(gr["time_remaining"])
            if rem < 0:
                continue
            plen = period_lengths[p - 1] * 60
            elapsed = max(0, min(plen - 1, plen - rem))
            slot = elapsed // hm_bucket_sec
            idx_side = 0 if gr["is_blue_devils"] else 1
            for sc in scopes:
                hm_buckets[sc][(p, slot)][idx_side] += 1

    splits["goal_heatmap"] = {}
    for m in ("all", "regular", "playoffs"):
        rows_hm = []
        tot_gf = tot_ga = 0
        for p in (1, 2, 3):
            plen_m = period_lengths[p - 1]
            nb = plen_m // hm_bucket_min
            for slot in range(nb):
                gf_v, ga_v = hm_buckets[m][(p, slot)]
                tot_gf += gf_v
                tot_ga += ga_v
                hi_m = plen_m - slot * hm_bucket_min
                lo_m = plen_m - (slot + 1) * hm_bucket_min
                rows_hm.append({
                    "period": p,
                    "slot": slot,
                    "label": f"P{p} {slot * hm_bucket_min}–{(slot + 1) * hm_bucket_min}m",
                    "clock": f"{hi_m}:00–{lo_m}:00",
                    "gf": gf_v,
                    "ga": ga_v,
                    "diff": gf_v - ga_v,
                    "total": gf_v + ga_v,
                })
        splits["goal_heatmap"][m] = {
            "games": hm_games[m],
            "total_gf": tot_gf,
            "total_ga": tot_ga,
            "period_lengths": list(period_lengths),
            "clock_label": clock_label,
            "bucket_min": hm_bucket_min,
            "buckets": rows_hm,
        }

    sit_buckets = {
        m: {
            "after_1": defaultdict(list),
            "after_2": defaultdict(list),
            "first_goal": defaultdict(list),
            "games_count": 0,
        }
        for m in ("all", "regular", "playoffs")
    }
    for gm in (reg_games + po_bs_games):
        if gm["season_id"] < "201209" or not gm["has_gamesheet"]:
            continue
        if gm["result"] not in ("W", "L", "T", "OTL"):
            continue
        glist = goals_by_gid[(gm["season_id"], gm["game_id"])]
        pers = [_parse_per(x["period"]) for x in glist]
        bd_cnt = sum(1 for x in glist if x["is_blue_devils"])
        op_cnt = sum(1 for x in glist if not x["is_blue_devils"])
        if bd_cnt != gm["bd_score"] or op_cnt != gm["opp_score"] or any(p is None for p in pers):
            continue

        bd_p1 = sum(1 for x, p in zip(glist, pers) if x["is_blue_devils"] and p == 1)
        op_p1 = sum(1 for x, p in zip(glist, pers) if not x["is_blue_devils"] and p == 1)
        bd_p2 = sum(1 for x, p in zip(glist, pers) if x["is_blue_devils"] and p <= 2)
        op_p2 = sum(1 for x, p in zip(glist, pers) if not x["is_blue_devils"] and p <= 2)

        s1 = "Leading" if bd_p1 > op_p1 else ("Trailing" if bd_p1 < op_p1 else "Tied")
        s2 = "Leading" if bd_p2 > op_p2 else ("Trailing" if bd_p2 < op_p2 else "Tied")
        if glist:
            first_ev = min(zip(glist, pers), key=lambda xp: (xp[1], -_parse_rem_sec(xp[0]["time_remaining"])))[0]
            fg = "Scored First" if first_ev["is_blue_devils"] else "Allowed First"
        else:
            fg = None

        norm_row = {"result": gm["result"], "gf": gm["bd_score"] or 0, "ga": gm["opp_score"] or 0}
        for m in ("all", "playoffs" if gm["game_type"] == "playoff" else "regular"):
            sit_buckets[m]["games_count"] += 1
            sit_buckets[m]["after_1"][s1].append(norm_row)
            sit_buckets[m]["after_2"][s2].append(norm_row)
            if fg:
                sit_buckets[m]["first_goal"][fg].append(norm_row)

    splits["period_situational"] = {
        m: {
            "games_count": sit_buckets[m]["games_count"],
            "after_1": [make_split_entry(lbl, sit_buckets[m]["after_1"][lbl]) for lbl in ("Leading", "Tied", "Trailing")],
            "after_2": [make_split_entry(lbl, sit_buckets[m]["after_2"][lbl]) for lbl in ("Leading", "Tied", "Trailing")],
            "first_goal": [make_split_entry(lbl, sit_buckets[m]["first_goal"][lbl]) for lbl in ("Scored First", "Allowed First")],
        }
        for m in ("all", "regular", "playoffs")
    }

    # --- Division Splits ---
    div_by_sid = {s["season_id"]: s["division_name"] for s in seasons if s["division_name"]}
    reg_pim_by_div = defaultdict(int)
    for s in seasons:
        if s["status"] in ("played", "in_progress") and s["division_name"]:
            reg_pim_by_div[s["division_name"]] += (s["pim"] or 0)

    po_pim_by_div = defaultdict(int)
    for r in c.execute("""
        SELECT g.season_id, COALESCE(SUM(gps.pim), 0) AS pim
        FROM games g
        LEFT JOIN game_player_stats gps ON gps.game_id = g.game_id AND gps.season_id = g.season_id AND gps.is_blue_devils = 1
        WHERE g.game_type = 'playoff' AND g.result IN ('W','L','T','OTL')
        GROUP BY g.season_id
    """).fetchall():
        dname = div_by_sid.get(r["season_id"])
        if dname:
            po_pim_by_div[dname] += (r["pim"] or 0)

    def build_division_splits(rows: list[dict], pim_mode: str) -> list[dict]:
        grouped = defaultdict(list)
        sids_by_div = defaultdict(set)
        for r in rows:
            dname = div_by_sid.get(r["season_id"])
            if not dname:
                continue
            grouped[dname].append(r)
            sids_by_div[dname].add(r["season_id"])
        out = []
        for dname, grp in grouped.items():
            entry = make_split_entry(dname, grp)
            entry["seasons"] = len(sids_by_div[dname])
            entry["first_season"] = min(sids_by_div[dname])
            entry["last_season"] = max(sids_by_div[dname])
            if pim_mode == "regular":
                pim_val = reg_pim_by_div[dname]
                entry["pim"] = pim_val
                entry["pim_pg"] = per_game(pim_val, entry["gp"])
            elif pim_mode == "playoffs_boxscore":
                pim_val = po_pim_by_div[dname]
                entry["pim"] = pim_val
                entry["pim_pg"] = per_game(pim_val, entry["gp"])
            elif pim_mode == "all":
                pim_val = reg_pim_by_div[dname] + po_pim_by_div[dname]
                pim_gp = sum(1 for x in grp if x["game_type"] == "regular" or x["season_id"] >= "202405")
                entry["pim"] = pim_val
                entry["pim_pg"] = per_game(pim_val, pim_gp)
            else:
                entry["pim"] = None
                entry["pim_pg"] = None
            out.append(entry)
        out.sort(key=lambda x: (-x["gp"], -x["pts_pct"], x["label"]))
        return out

    splits["by_division"] = {
        "all": build_division_splits(reg_norm + po_all_norm, "all"),
        "regular": build_division_splits(reg_norm, "regular"),
        "playoffs_all": build_division_splits(po_all_norm, "playoffs_all"),
        "playoffs_boxscore": build_division_splits(po_bs_norm, "playoffs_boxscore"),
    }

    # --- Record & PIM by Referee (deduplicating ref1 == ref2 per game, skipping '-' placeholders) ---
    pim_by_game = defaultdict(lambda: [0, 0])  # (sid, gid) -> [team_pim, opp_pim]
    for pr in c.execute("""
        SELECT season_id, game_id, is_blue_devils, COALESCE(SUM(pim), 0) AS pim
        FROM game_penalties
        GROUP BY season_id, game_id, is_blue_devils
    """).fetchall():
        if pr["is_blue_devils"]:
            pim_by_game[(pr["season_id"], pr["game_id"])][0] += pr["pim"] or 0
        else:
            pim_by_game[(pr["season_id"], pr["game_id"])][1] += pr["pim"] or 0

    def clean_ref(val: str | None) -> str | None:
        s = (val or "").strip()
        if not s or s == "-":
            return None
        if s.isdigit():
            return str(int(s))
        return s

    ref_games_by_mode = {m: defaultdict(list) for m in ("all", "regular", "playoffs")}
    ref_detail_games = defaultdict(list)

    for gm in (reg_games + po_bs_games):
        if not gm["has_gamesheet"] or gm["result"] not in ("W", "L", "T", "OTL"):
            continue
        r1 = clean_ref(gm["ref1"])
        r2 = clean_ref(gm["ref2"])
        refs = sorted({r for r in (r1, r2) if r}, key=lambda x: (int(x) if x.isdigit() else 999999, x))
        if not refs:
            continue
        bd_pim, opp_pim = pim_by_game[(gm["season_id"], gm["game_id"])]
        entry_game = {
            "season_id": gm["season_id"],
            "result": gm["result"],
            "gf": gm["bd_score"] or 0,
            "ga": gm["opp_score"] or 0,
            "bd_pim": bd_pim,
            "opp_pim": opp_pim,
        }
        gmode = "playoffs" if gm["game_type"] == "playoff" else "regular"
        for rf in refs:
            ref_games_by_mode["all"][rf].append(entry_game)
            ref_games_by_mode[gmode][rf].append(entry_game)
            partner = [x for x in refs if x != rf]
            ref_detail_games[rf].append({
                "sid": gm["season_id"],
                "gid": gm["game_id"],
                "gt": "P" if gm["game_type"] == "playoff" else "R",
                "d": gm["date_iso"] or "",
                "opp": gm["opponent_name"] or "",
                "sc": f"{gm['bd_score']}-{gm['opp_score']}",
                "res": gm["result"] or "",
                "rk": gm["rink"] or "",
                "bd_pim": bd_pim,
                "opp_pim": opp_pim,
                "partner": partner[0] if partner else "",
            })

    def build_referee_splits(ref_map: dict) -> list[dict]:
        out = []
        for rf, grp in ref_map.items():
            entry = make_split_entry(f"Ref #{rf}", grp)
            entry["ref"] = rf
            sids = [x["season_id"] for x in grp]
            entry["first_season"] = min(sids)
            entry["last_season"] = max(sids)
            bd_p = sum(x["bd_pim"] for x in grp)
            op_p = sum(x["opp_pim"] for x in grp)
            entry["bd_pim"] = bd_p
            entry["opp_pim"] = op_p
            entry["bd_pim_pg"] = per_game(bd_p, entry["gp"])
            entry["opp_pim_pg"] = per_game(op_p, entry["gp"])
            entry["pim_diff"] = op_p - bd_p  # positive = opponents penalized more than team
            out.append(entry)
        out.sort(key=lambda x: (-x["gp"], -x["pts_pct"], int(x["ref"]) if x["ref"].isdigit() else 999999))
        return out

    splits["by_referee"] = {
        "all": build_referee_splits(ref_games_by_mode["all"]),
        "regular": build_referee_splits(ref_games_by_mode["regular"]),
        "playoffs": build_referee_splits(ref_games_by_mode["playoffs"]),
    }

    # --- Chemistry ---
    duo_counts = defaultdict(lambda: {"total": 0, "primary": 0, "secondary": 0})
    player_chem = defaultdict(lambda: defaultdict(int))
    for g in c.execute("""
        SELECT scorer_name, assist1_name, assist2_name
        FROM game_goals
        WHERE is_blue_devils = 1 AND scorer_name IS NOT NULL
    """).fetchall():
        sc = g["scorer_name"]
        for idx, ast in enumerate([g["assist1_name"], g["assist2_name"]]):
            if ast and ast != sc:
                pair = tuple(sorted([sc, ast]))
                duo_counts[pair]["total"] += 1
                if idx == 0:
                    duo_counts[pair]["primary"] += 1
                else:
                    duo_counts[pair]["secondary"] += 1
                player_chem[sc][ast] += 1
                player_chem[ast][sc] += 1

    top_duos = [
        {"p1": k[0], "p2": k[1], **v}
        for k, v in sorted(duo_counts.items(), key=lambda kv: -kv[1]["total"])[:25]
    ]

    # --- Best Games ---
    def build_best_games(gtype_where: str) -> dict:
        def q_ind(order_sql: str, extra_where: str = "", limit: int = 15) -> list[dict]:
            sql = f"""
                SELECT gps.player_name, gps.g, gps.a, gps.pts, gps.pim,
                       g.game_id, g.season_id, g.game_type, g.date_iso, g.opponent_name,
                       g.bd_score, g.opp_score, g.result, g.rink, g.bracket_or_stage
                FROM game_player_stats gps
                JOIN games g ON g.game_id = gps.game_id AND g.season_id = gps.season_id
                WHERE gps.is_blue_devils = 1 AND {gtype_where} {extra_where}
                ORDER BY {order_sql}, g.date_iso DESC
                LIMIT {limit}
            """
            return [{
                "player_name": r["player_name"],
                "g": r["g"], "a": r["a"], "pts": r["pts"], "pim": r["pim"],
                "game_id": r["game_id"], "season_id": r["season_id"],
                "season_label": season_label_map.get(r["season_id"], r["season_id"]),
                "game_type": r["game_type"], "date_iso": r["date_iso"],
                "opponent": r["opponent_name"],
                "score": f"{r['bd_score']}-{r['opp_score']}",
                "result": r["result"], "rink": r["rink"],
            } for r in c.execute(sql).fetchall()]

        def q_team(order_sql: str, extra_where: str = "", limit: int = 15) -> list[dict]:
            sql = f"""
                SELECT g.game_id, g.season_id, g.game_type, g.date_iso, g.opponent_name,
                       g.bd_score, g.opp_score, (g.bd_score - g.opp_score) AS margin,
                       (g.bd_score + g.opp_score) AS total_goals,
                       g.result, g.rink, g.bd_goalie, g.is_blue_devils_home,
                       COALESCE((SELECT SUM(pim) FROM game_player_stats gps
                                 WHERE gps.game_id = g.game_id AND gps.season_id = g.season_id
                                   AND gps.is_blue_devils = 1), 0) AS team_pim
                FROM games g
                WHERE g.has_gamesheet = 1 AND g.result IN ('W','L','T','OTL') AND {gtype_where} {extra_where}
                ORDER BY {order_sql}, g.date_iso DESC
                LIMIT {limit}
            """
            return [{
                "game_id": r["game_id"], "season_id": r["season_id"],
                "season_label": season_label_map.get(r["season_id"], r["season_id"]),
                "game_type": r["game_type"], "date_iso": r["date_iso"],
                "opponent": r["opponent_name"],
                "bd_score": r["bd_score"], "opp_score": r["opp_score"],
                "margin": r["margin"], "total_goals": r["total_goals"],
                "team_pim": r["team_pim"],
                "result": r["result"], "rink": r["rink"],
                "bd_goalie": r["bd_goalie"],
                "is_home": bool(r["is_blue_devils_home"]),
            } for r in c.execute(sql).fetchall()]

        shutouts = []
        if "playoff" not in gtype_where or "1=1" in gtype_where:
            for r in c.execute("""
                SELECT g.game_id, g.season_id, g.game_type, g.date_iso, g.opponent_name,
                       g.bd_score, g.opp_score, g.result, g.rink, g.bd_goalie,
                       (SELECT COUNT(*) FROM game_goals gg WHERE gg.game_id=g.game_id AND gg.season_id=g.season_id) AS goal_events
                FROM games g
                WHERE g.has_gamesheet = 1 AND g.game_type = 'regular' AND g.opp_score = 0 AND g.result = 'W'
                ORDER BY g.date_iso DESC
            """).fetchall():
                gl = r["bd_goalie"] or ""
                is_forfeit = (r["bd_score"] == 5 and r["goal_events"] == 0)
                is_rental = ("default" in gl.lower()) and not is_forfeit
                shutouts.append({
                    "game_id": r["game_id"], "season_id": r["season_id"],
                    "season_label": season_label_map.get(r["season_id"], r["season_id"]),
                    "game_type": "regular", "date_iso": r["date_iso"],
                    "opponent": r["opponent_name"],
                    "bd_score": r["bd_score"], "opp_score": 0,
                    "result": r["result"], "rink": r["rink"],
                    "bd_goalie": "Forfeit" if is_forfeit else ("Sub / Rental Goalie" if is_rental else gl),
                    "is_forfeit": is_forfeit, "is_rental": is_rental,
                    "has_gamesheet": True, "stage": "",
                })
        if "regular" not in gtype_where or "1=1" in gtype_where:
            for pg in all_po_games:
                if not pg["involves_blue_devils"] or pg["bd_result"] != "W":
                    continue
                is_home = bool(pg.get("is_team_home"))
                opp_sc = pg["away_score"] if is_home else pg["home_score"]
                bd_sc = pg["home_score"] if is_home else pg["away_score"]
                if opp_sc != 0:
                    continue
                bs = po_bs_by_gid.get(pg["game_id"])
                opp = bs["opponent_name"] if bs else (pg["away_team"] if is_home else pg["home_team"])
                gl = bs["bd_goalie"] if bs else ""
                if not gl:
                    gs_rows = c.execute("SELECT player_name FROM goalie_season_stats WHERE season_id=? ORDER BY gp DESC", (pg["season_id"],)).fetchall()
                    if gs_rows:
                        gl = gs_rows[0]["player_name"]
                shutouts.append({
                    "game_id": pg["game_id"], "season_id": pg["season_id"],
                    "season_label": season_label_map.get(pg["season_id"], pg["season_id"]),
                    "game_type": "playoff",
                    "date_iso": (bs["date_iso"] if bs and bs["date_iso"] else infer_po_iso(pg["date_raw"], pg["season_id"])),
                    "opponent": opp, "bd_score": bd_sc, "opp_score": 0,
                    "result": "W", "rink": (bs["rink"] if bs else pg["rink"]) or "",
                    "bd_goalie": gl, "is_forfeit": False, "has_gamesheet": bool(bs),
                    "stage": pg["bracket_or_stage"] or "Playoffs",
                })
        shutouts.sort(key=lambda x: (x["date_iso"] or "", x["season_id"]), reverse=True)

        comebacks, blown_leads, latest_comebacks, latest_blown_leads = [], [], [], []
        for gm in (reg_games + po_bs_games):
            if gm["season_id"] < "201209" or not gm["has_gamesheet"]:
                continue
            if gm["result"] not in ("W", "L", "OTL"):
                continue
            if "regular" in gtype_where and gm["game_type"] != "regular":
                continue
            if "playoff" in gtype_where and gm["game_type"] != "playoff":
                continue
            glist = goals_by_gid[(gm["season_id"], gm["game_id"])]
            events = []
            for x in glist:
                p = _parse_per(x["period"])
                if p is None:
                    continue
                rem_s = _parse_rem_sec(x["time_remaining"])
                events.append((p, -rem_s, rem_s, x["is_blue_devils"], x["time_remaining"] or "", x["scorer_name"] or ""))
            if len(events) != (gm["bd_score"] or 0) + (gm["opp_score"] or 0):
                continue
            events.sort(key=lambda e: (e[0], e[1]))
            bd = op = 0
            max_def = max_lead = 0
            max_def_state = max_lead_state = None
            last_tie_from_behind = last_bd_gwg = last_tie_from_ahead = last_opp_gwg = None
            for p, neg_s, rem_s, is_bd, tr, sc in events:
                prev_diff = bd - op
                prev_score = (bd, op)
                if is_bd:
                    bd += 1
                else:
                    op += 1
                diff = bd - op
                if -diff >= max_def and -diff > 0:
                    max_def = -diff
                    max_def_state = (bd, op, p, tr)
                if diff >= max_lead and diff > 0:
                    max_lead = diff
                    max_lead_state = (bd, op, p, tr)
                if prev_diff < 0 and diff >= 0:
                    last_tie_from_behind = (p, neg_s, tr, prev_score)
                if prev_diff <= 0 and diff > 0:
                    last_bd_gwg = (p, tr, sc)
                if prev_diff > 0 and diff <= 0:
                    last_tie_from_ahead = (p, neg_s, tr, prev_score)
                if prev_diff >= 0 and diff < 0:
                    last_opp_gwg = (p, tr, sc)

            if gm["result"] == "W" and max_def >= 1 and max_def_state:
                bd_s, op_s, per_s, tr_s = max_def_state
                comebacks.append({
                    "deficit": max_def, "peak_score": f"{bd_s}-{op_s}",
                    "peak_when": f"P{per_s} {tr_s}".strip(), "peak_per": per_s,
                    "swing": max_def + (gm["bd_score"] - gm["opp_score"]),
                    "game_id": gm["game_id"], "season_id": gm["season_id"],
                    "season_label": season_label_map.get(gm["season_id"], gm["season_id"]),
                    "game_type": gm["game_type"], "date_iso": gm["date_iso"],
                    "opponent": gm["opponent_name"],
                    "bd_score": gm["bd_score"], "opp_score": gm["opp_score"],
                    "result": gm["result"], "rink": gm["rink"],
                })
            if gm["result"] == "W" and last_tie_from_behind and last_bd_gwg:
                tp, tneg, ttr, (pbd, pop) = last_tie_from_behind
                gp, gtr, gsc = last_bd_gwg
                gp_lbl = "OT" if gp == 4 else f"P{gp}"
                tp_lbl = "OT" if tp == 4 else f"P{tp}"
                latest_comebacks.append({
                    "sort_per": tp, "sort_neg_rem": tneg,
                    "trailed_score": f"{pbd}-{pop}",
                    "until_when": f"{tp_lbl} {ttr}".strip(),
                    "gwg_when": f"{gp_lbl} {gtr}".strip(), "gwg_scorer": gsc,
                    "game_id": gm["game_id"], "season_id": gm["season_id"],
                    "season_label": season_label_map.get(gm["season_id"], gm["season_id"]),
                    "game_type": gm["game_type"], "date_iso": gm["date_iso"],
                    "opponent": gm["opponent_name"],
                    "bd_score": gm["bd_score"], "opp_score": gm["opp_score"],
                    "result": gm["result"], "rink": gm["rink"],
                })
            if gm["result"] in ("L", "OTL") and max_lead >= 1 and max_lead_state:
                bd_s, op_s, per_s, tr_s = max_lead_state
                blown_leads.append({
                    "lead": max_lead, "peak_score": f"{bd_s}-{op_s}",
                    "peak_when": f"P{per_s} {tr_s}".strip(), "peak_per": per_s,
                    "swing": max_lead + (gm["opp_score"] - gm["bd_score"]),
                    "game_id": gm["game_id"], "season_id": gm["season_id"],
                    "season_label": season_label_map.get(gm["season_id"], gm["season_id"]),
                    "game_type": gm["game_type"], "date_iso": gm["date_iso"],
                    "opponent": gm["opponent_name"],
                    "bd_score": gm["bd_score"], "opp_score": gm["opp_score"],
                    "result": gm["result"], "rink": gm["rink"],
                })
            if gm["result"] in ("L", "OTL") and last_tie_from_ahead and last_opp_gwg:
                tp, tneg, ttr, (pbd, pop) = last_tie_from_ahead
                gp, gtr, gsc = last_opp_gwg
                gp_lbl = "OT" if gp == 4 else f"P{gp}"
                tp_lbl = "OT" if tp == 4 else f"P{tp}"
                latest_blown_leads.append({
                    "sort_per": tp, "sort_neg_rem": tneg,
                    "led_score": f"{pbd}-{pop}",
                    "until_when": f"{tp_lbl} {ttr}".strip(),
                    "opp_gwg_when": f"{gp_lbl} {gtr}".strip(), "opp_gwg_scorer": gsc,
                    "game_id": gm["game_id"], "season_id": gm["season_id"],
                    "season_label": season_label_map.get(gm["season_id"], gm["season_id"]),
                    "game_type": gm["game_type"], "date_iso": gm["date_iso"],
                    "opponent": gm["opponent_name"],
                    "bd_score": gm["bd_score"], "opp_score": gm["opp_score"],
                    "result": gm["result"], "rink": gm["rink"],
                })
        comebacks.sort(key=lambda r: (-r["deficit"], -r["swing"], -r["peak_per"], r["date_iso"] or ""))
        blown_leads.sort(key=lambda r: (-r["lead"], -r["swing"], -r["peak_per"], r["date_iso"] or ""))
        latest_comebacks.sort(key=lambda r: (-r["sort_per"], -r["sort_neg_rem"], r["date_iso"] or ""))
        latest_blown_leads.sort(key=lambda r: (-r["sort_per"], -r["sort_neg_rem"], r["date_iso"] or ""))

        return {
            "ind_points": q_ind("gps.pts DESC, gps.g DESC", "AND gps.pts > 0"),
            "ind_goals": q_ind("gps.g DESC, gps.pts DESC", "AND gps.g > 0"),
            "ind_assists": q_ind("gps.a DESC, gps.pts DESC", "AND gps.a > 0"),
            "ind_pim": q_ind("gps.pim DESC, gps.pts DESC", "AND gps.pim > 0"),
            "team_gf": q_team("g.bd_score DESC, margin DESC"),
            "team_ga": q_team("g.opp_score DESC, margin ASC"),
            "team_blowouts": q_team("margin DESC, g.bd_score DESC", "AND g.result = 'W'"),
            "team_shootouts": q_team("total_goals DESC, g.bd_score DESC"),
            "team_pim": q_team("team_pim DESC, g.bd_score DESC", "AND team_pim > 0"),
            "shutouts": shutouts,
            "comebacks": comebacks[:10],
            "blown_leads": blown_leads[:10],
            "latest_comebacks": latest_comebacks[:5],
            "latest_blown_leads": latest_blown_leads[:5],
        }

    best_games = {
        "all": build_best_games("1=1"),
        "regular": build_best_games("g.game_type = 'regular'"),
        "playoffs": build_best_games("g.game_type = 'playoff'"),
    }

    # --- Goalie Histograms ---
    goalie_histograms = {}
    g_names_hist = [r[0] for r in c.execute("""
        SELECT DISTINCT bd_goalie FROM games
        WHERE has_gamesheet=1 AND bd_goalie IS NOT NULL
          AND lower(bd_goalie) NOT LIKE '%default%' AND bd_goalie != ''
    """).fetchall()]

    for gname in g_names_hist:
        hist_modes = {}
        for mkey, mwhere in [("all", "1=1"), ("regular", "game_type='regular'"), ("playoffs", "game_type='playoff'")]:
            rows = c.execute(f"""
                SELECT opp_score AS ga,
                       COUNT(*) AS gp,
                       SUM(CASE WHEN result='W' THEN 1 ELSE 0 END) AS w,
                       SUM(CASE WHEN result='L' THEN 1 ELSE 0 END) AS l,
                       SUM(CASE WHEN result IN ('T','OTL') THEN 1 ELSE 0 END) AS t
                FROM games
                WHERE has_gamesheet=1 AND bd_goalie=? AND result IN ('W','L','T','OTL') AND {mwhere}
                GROUP BY opp_score ORDER BY opp_score ASC
            """, (gname,)).fetchall()
            if not rows:
                hist_modes[mkey] = {"total_gp": 0, "buckets": [], "le3": None, "ge4": None}
                continue
            by_ga = {r["ga"]: dict(r) for r in rows}
            max_ga = max(by_ga.keys())
            buckets = [
                {"ga": k, "gp": by_ga[k]["gp"], "w": by_ga[k]["w"], "l": by_ga[k]["l"], "t": by_ga[k]["t"]}
                if k in by_ga else {"ga": k, "gp": 0, "w": 0, "l": 0, "t": 0}
                for k in range(0, max_ga + 1)
            ]
            def _sum_b(blist):
                gp = sum(x["gp"] for x in blist)
                w = sum(x["w"] for x in blist)
                l = sum(x["l"] for x in blist)
                t = sum(x["t"] for x in blist)
                return {"gp": gp, "w": w, "l": l, "t": t, "pts_pct": pct(w, t, 0, gp)}
            hist_modes[mkey] = {
                "total_gp": sum(b["gp"] for b in buckets),
                "buckets": buckets,
                "le3": _sum_b([b for b in buckets if b["ga"] <= 3]),
                "ge4": _sum_b([b for b in buckets if b["ga"] >= 4]),
            }
        goalie_histograms[gname] = hist_modes

    if pre24_po_rows:
        pre_by_ga = defaultdict(lambda: {"gp": 0, "w": 0, "l": 0, "t": 0})
        for r in pre24_po_rows:
            opp_sc = r["away_score"] if r["is_team_home"] else r["home_score"]
            pre_by_ga[opp_sc]["gp"] += 1
            if r["bd_result"] == "W":
                pre_by_ga[opp_sc]["w"] += 1
            elif r["bd_result"] == "L":
                pre_by_ga[opp_sc]["l"] += 1
            else:
                pre_by_ga[opp_sc]["t"] += 1
        max_ga = max(pre_by_ga.keys())
        pre_buckets = [
            {"ga": k, **pre_by_ga[k]} if k in pre_by_ga else {"ga": k, "gp": 0, "w": 0, "l": 0, "t": 0}
            for k in range(0, max_ga + 1)
        ]
        def _sum_pre(blist):
            gp = sum(x["gp"] for x in blist)
            w = sum(x["w"] for x in blist)
            l = sum(x["l"] for x in blist)
            t = sum(x["t"] for x in blist)
            return {"gp": gp, "w": w, "l": l, "t": t, "pts_pct": pct(w, t, 0, gp)}
        pre_hist = {
            "total_gp": sum(b["gp"] for b in pre_buckets),
            "buckets": pre_buckets,
            "le3": _sum_pre([b for b in pre_buckets if b["ga"] <= 3]),
            "ge4": _sum_pre([b for b in pre_buckets if b["ga"] >= 4]),
        }
        goalie_histograms["Playoff Goalie"] = {
            "all": pre_hist,
            "regular": {"total_gp": 0, "buckets": [], "le3": None, "ge4": None},
            "playoffs": pre_hist,
        }

    goalie_season_history = [dict(r) for r in c.execute("""
        SELECT g.season_id, s.label AS season_label, s.division_name, s.term, s.team_name,
               g.player_name, g.gp, g.ga, ROUND(g.gaa, 2) AS gaa, g.sho
        FROM goalie_season_stats g
        JOIN seasons s ON s.season_id = g.season_id
        WHERE COALESCE(g.gp, 0) > 0
        ORDER BY g.season_id DESC, g.gp DESC
    """).fetchall()]

    # --- Mercy Rule ---
    mercy_wins, mercy_losses = [], []
    for r in c.execute("""
        SELECT g.game_id, g.season_id, g.game_type, g.date_iso, g.opponent_name,
               g.bd_score, g.opp_score, (g.bd_score - g.opp_score) AS margin,
               g.result, g.rink, g.bd_goalie, g.is_blue_devils_home, g.bracket_or_stage,
               (SELECT COUNT(*) FROM game_goals gg WHERE gg.game_id=g.game_id AND gg.season_id=g.season_id) AS goal_events
        FROM games g
        WHERE g.has_gamesheet = 1 AND g.result IN ('W','L')
          AND ABS(g.bd_score - g.opp_score) >= 5
        ORDER BY g.date_iso DESC, g.game_id DESC
    """).fetchall():
        is_forfeit = ((r["bd_score"] == 5 and r["opp_score"] == 0) or (r["bd_score"] == 0 and r["opp_score"] == 5)) and (r["goal_events"] == 0)
        entry = {
            "game_id": r["game_id"], "season_id": r["season_id"],
            "season_label": season_label_map.get(r["season_id"], r["season_id"]),
            "game_type": r["game_type"], "date_iso": r["date_iso"],
            "opponent": r["opponent_name"],
            "bd_score": r["bd_score"], "opp_score": r["opp_score"],
            "margin": r["margin"], "rink": r["rink"] or "",
            "bd_goalie": "Forfeit (Default)" if is_forfeit else (r["bd_goalie"] or ""),
            "is_home": bool(r["is_blue_devils_home"]),
            "is_forfeit": is_forfeit, "has_gamesheet": True,
            "stage": r["bracket_or_stage"] or "",
        }
        if r["margin"] >= 5:
            mercy_wins.append(entry)
        else:
            mercy_losses.append(entry)

    for pg in all_po_games:
        if not pg["involves_blue_devils"] or pg["has_gamesheet"] or pg["home_score"] is None or pg["away_score"] is None:
            continue
        is_home = bool(pg.get("is_team_home"))
        bd_sc = pg["home_score"] if is_home else pg["away_score"]
        opp_sc = pg["away_score"] if is_home else pg["home_score"]
        margin = bd_sc - opp_sc
        if abs(margin) < 5:
            continue
        opp = pg["away_team"] if is_home else pg["home_team"]
        entry = {
            "game_id": pg["game_id"], "season_id": pg["season_id"],
            "season_label": season_label_map.get(pg["season_id"], pg["season_id"]),
            "game_type": "playoff",
            "date_iso": infer_po_iso(pg["date_raw"], pg["season_id"]),
            "opponent": opp, "bd_score": bd_sc, "opp_score": opp_sc,
            "margin": margin, "rink": pg["rink"] or "",
            "bd_goalie": "", "is_home": is_home, "is_forfeit": False,
            "has_gamesheet": False, "stage": pg["bracket_or_stage"] or "Playoffs",
        }
        if margin >= 5:
            mercy_wins.append(entry)
        else:
            mercy_losses.append(entry)

    mercy_wins.sort(key=lambda x: (x["date_iso"] or "", x["season_id"]), reverse=True)
    mercy_losses.sort(key=lambda x: (x["date_iso"] or "", x["season_id"]), reverse=True)

    mercy_opp = defaultdict(lambda: {"wins": 0, "losses": 0})
    for g in mercy_wins:
        if not g["is_forfeit"]:
            mercy_opp[g["opponent"]]["wins"] += 1
    for g in mercy_losses:
        if not g["is_forfeit"]:
            mercy_opp[g["opponent"]]["losses"] += 1
    mercy_by_opp = [
        {"opponent": opp, "wins": v["wins"], "losses": v["losses"], "total": v["wins"] + v["losses"]}
        for opp, v in sorted(mercy_opp.items(), key=lambda kv: (-(kv[1]["wins"] + kv[1]["losses"]), -kv[1]["wins"]))
    ]

    # --- Streaks ---
    reg_chrono = [{
        "season_id": g["season_id"],
        "season_label": season_label_map.get(g["season_id"], g["season_id"]),
        "date_iso": g["date_iso"] or "",
        "game_id": g["game_id"] or 0,
        "game_type": "regular",
        "opponent": g["opponent_name"] or "",
        "rink": g["rink"] or "",
        "bd_goalie": g["bd_goalie"] or "",
        "has_gamesheet": bool(g["has_gamesheet"]),
        "bd_score": g["bd_score"] or 0,
        "opp_score": g["opp_score"] or 0,
        "result": g["result"],
    } for g in reg_games]
    reg_chrono.sort(key=lambda x: (x["date_iso"], x["game_id"]))

    po_chrono = []
    for pg in all_po_games:
        if not pg["involves_blue_devils"] or pg["home_score"] is None or pg["away_score"] is None:
            continue
        bs = po_bs_by_gid.get(pg["game_id"])
        if bs:
            d_iso = bs["date_iso"] or infer_po_iso(pg["date_raw"], pg["season_id"])
            bd_sc, opp_sc, res = bs["bd_score"] or 0, bs["opp_score"] or 0, bs["result"]
            opp_nm = bs["opponent_name"] or ""
            rk = bs["rink"] or pg["rink"] or ""
            gl = bs["bd_goalie"] or ""
            has_bs = True
        else:
            is_h = bool(pg.get("is_team_home"))
            d_iso = infer_po_iso(pg["date_raw"], pg["season_id"])
            bd_sc = (pg["home_score"] if is_h else pg["away_score"]) or 0
            opp_sc = (pg["away_score"] if is_h else pg["home_score"]) or 0
            res = pg["bd_result"]
            opp_nm = (pg["away_team"] if is_h else pg["home_team"]) or ""
            rk = pg["rink"] or ""
            gl = ""
            has_bs = False
        po_chrono.append({
            "season_id": pg["season_id"],
            "season_label": season_label_map.get(pg["season_id"], pg["season_id"]),
            "date_iso": d_iso,
            "game_id": pg["game_id"] or pg["id"],
            "game_type": "playoff",
            "opponent": opp_nm,
            "rink": rk,
            "bd_goalie": gl,
            "has_gamesheet": has_bs,
            "bd_score": bd_sc,
            "opp_score": opp_sc,
            "result": res,
        })

    all_chrono = sorted(reg_chrono + po_chrono, key=lambda x: (x["date_iso"], 1 if x["game_type"] == "playoff" else 0, x["game_id"]))

    def compute_streak_bundle(glist: list[dict]) -> dict:
        def top_streaks(pred):
            runs, cur = [], []
            for g in glist:
                if pred(g["result"]):
                    cur.append(g)
                else:
                    if cur:
                        runs.append(cur)
                        cur = []
            if cur:
                runs.append(cur)
            out = []
            for st in runs:
                is_active = False  # historical archived teams are completed
                w = sum(1 for x in st if x["result"] == "W")
                l = sum(1 for x in st if x["result"] == "L")
                t = sum(1 for x in st if x["result"] in ("T", "OTL"))
                gf = sum(x["bd_score"] for x in st)
                ga = sum(x["opp_score"] for x in st)
                out.append({
                    "len": len(st), "w": w, "l": l, "t": t,
                    "gf": gf, "ga": ga, "diff": gf - ga,
                    "start_date": st[0]["date_iso"], "end_date": st[-1]["date_iso"],
                    "start_season_id": st[0]["season_id"], "end_season_id": st[-1]["season_id"],
                    "start_season": st[0]["season_label"], "end_season": st[-1]["season_label"],
                    "active": is_active,
                    "games": [{
                        "sid": x["season_id"],
                        "slbl": x["season_label"],
                        "gid": x["game_id"],
                        "gt": "P" if x["game_type"] == "playoff" else "R",
                        "d": x["date_iso"],
                        "opp": x["opponent"],
                        "sc": f"{x['bd_score']}-{x['opp_score']}",
                        "res": x["result"],
                        "rk": x["rink"],
                        "gl": x["bd_goalie"],
                        "bs": 1 if x["has_gamesheet"] else 0,
                    } for x in st],
                })
            out.sort(key=lambda x: (-x["len"], -int((x["end_date"] or "0").replace("-", "") or "0")))
            return out[:5]

        cur_streak = {"type": "—", "len": 0}
        if glist:
            last_res = glist[-1]["result"]
            cnt = 0
            for g in reversed(glist):
                if g["result"] == last_res:
                    cnt += 1
                else:
                    break
            cur_streak = {"type": last_res, "len": cnt}

        return {
            "current": cur_streak,
            "win": top_streaks(lambda r: r == "W"),
            "unbeaten": top_streaks(lambda r: r in ("W", "T")),
            "losing": top_streaks(lambda r: r in ("L", "OTL")),
            "winless": top_streaks(lambda r: r in ("L", "T", "OTL")),
        }

    streaks = {
        "regular": compute_streak_bundle(reg_chrono),
        "all": compute_streak_bundle(all_chrono),
    }

    # --- Sin Bin / Penalties ---
    all_pen_rows = [dict(r) for r in c.execute("""
        SELECT gp.season_id, gp.game_id, gp.game_type, gp.is_blue_devils,
               gp.period, gp.time_remaining, gp.player_jersey, gp.player_name,
               gp.pim, gp.infraction, g.date_iso, g.opponent_name, g.bd_score, g.opp_score, g.result
        FROM game_penalties gp
        JOIN games g ON g.game_id = gp.game_id AND g.season_id = gp.season_id
        ORDER BY g.date_iso DESC, gp.game_id DESC, gp.id DESC
    """).fetchall()]

    def build_penalties_bundle(rows: list[dict], gp_count: int) -> dict:
        bd_rows = [r for r in rows if r["is_blue_devils"]]
        opp_rows = [r for r in rows if not r["is_blue_devils"]]

        inf_map = defaultdict(lambda: {"bd_calls": 0, "bd_pim": 0, "opp_calls": 0, "opp_pim": 0, "bd_players": defaultdict(int)})
        pl_map = defaultdict(lambda: {"calls": 0, "pim": 0, "ejections": 0, "misconducts": 0, "infs": defaultdict(int)})

        for r in bd_rows:
            inf = (r["infraction"] or "Unknown").strip()
            pim = r["pim"] or 0
            pname = (r["player_name"] or "").strip()
            inf_map[inf]["bd_calls"] += 1
            inf_map[inf]["bd_pim"] += pim
            if pname:
                inf_map[inf]["bd_players"][pname] += 1
                pl_map[pname]["calls"] += 1
                pl_map[pname]["pim"] += pim
                pl_map[pname]["infs"][inf] += 1
                if "ejection" in inf.lower():
                    pl_map[pname]["ejections"] += 1
                if "misconduct" in inf.lower():
                    pl_map[pname]["misconducts"] += 1

        for r in opp_rows:
            inf = (r["infraction"] or "Unknown").strip()
            pim = r["pim"] or 0
            inf_map[inf]["opp_calls"] += 1
            inf_map[inf]["opp_pim"] += pim

        by_infraction = []
        for inf, d in inf_map.items():
            top_p, top_c = max(d["bd_players"].items(), key=lambda kv: (kv[1], kv[0])) if d["bd_players"] else ("", 0)
            by_infraction.append({
                "infraction": inf,
                "bd_calls": d["bd_calls"], "bd_pim": d["bd_pim"],
                "opp_calls": d["opp_calls"], "opp_pim": d["opp_pim"],
                "king": top_p, "king_calls": top_c,
            })
        by_infraction.sort(key=lambda x: (-x["bd_calls"], -x["bd_pim"], x["infraction"]))

        sin_bin_leaders = []
        for pname, d in pl_map.items():
            sig_inf, sig_cnt = max(d["infs"].items(), key=lambda kv: (kv[1], kv[0])) if d["infs"] else ("", 0)
            sin_bin_leaders.append({
                "player_name": pname,
                "calls": d["calls"], "pim": d["pim"],
                "ejections": d["ejections"], "misconducts": d["misconducts"],
                "sig_infraction": sig_inf, "sig_calls": sig_cnt,
            })
        sin_bin_leaders.sort(key=lambda x: (-x["pim"], -x["calls"], x["player_name"]))

        majors = [{
            "season_id": r["season_id"],
            "season_label": season_label_map.get(r["season_id"], r["season_id"]),
            "game_id": r["game_id"],
            "game_type": r["game_type"],
            "date_iso": r["date_iso"] or "",
            "player_name": r["player_name"] or f"#{r['player_jersey']}",
            "infraction": r["infraction"] or "",
            "pim": r["pim"] or 0,
            "period": r["period"] or "",
            "time": r["time_remaining"] or "",
            "opponent": r["opponent_name"] or "",
            "score": f"{r['bd_score']}-{r['opp_score']}",
            "result": r["result"] or "",
        } for r in bd_rows if (r["pim"] or 0) >= 4 or "ejection" in (r["infraction"] or "").lower() or "misconduct" in (r["infraction"] or "").lower()]

        bd_pim_tot = sum(r["pim"] or 0 for r in bd_rows)
        opp_pim_tot = sum(r["pim"] or 0 for r in opp_rows)
        return {
            "summary": {
                "gp": gp_count,
                "bd_calls": len(bd_rows), "bd_pim": bd_pim_tot,
                "bd_pim_pg": round(bd_pim_tot / gp_count, 2) if gp_count else 0.0,
                "opp_calls": len(opp_rows), "opp_pim": opp_pim_tot,
                "opp_pim_pg": round(opp_pim_tot / gp_count, 2) if gp_count else 0.0,
                "ejections": sum(1 for r in bd_rows if "ejection" in (r["infraction"] or "").lower()),
                "misconducts": sum(1 for r in bd_rows if "misconduct" in (r["infraction"] or "").lower()),
            },
            "by_infraction": by_infraction,
            "leaders": sin_bin_leaders[:30],
            "majors": majors,
        }

    penalties = {
        "all": build_penalties_bundle(all_pen_rows, len(reg_games) + len(po_bs_games)),
        "regular": build_penalties_bundle([r for r in all_pen_rows if r["game_type"] == "regular"], len(reg_games)),
        "playoffs": build_penalties_bundle([r for r in all_pen_rows if r["game_type"] == "playoff"], len(po_bs_games)),
    }

    # --- Estimated Special Teams (Winter 2012-13+ timestamped box scores) ---
    st_games_rows = [dict(r) for r in c.execute("""
        SELECT game_id, season_id, game_type, date_iso, opponent_name, bd_score, opp_score, result, rink
        FROM games
        WHERE season_id >= '201209' AND has_gamesheet = 1
        ORDER BY date_iso, game_id
    """).fetchall()]

    st_goals_by_game = defaultdict(list)
    for gr in c.execute("""
        SELECT id, game_id, season_id, is_blue_devils, period, time_remaining,
               scorer_name, assist1_name, assist2_name
        FROM game_goals
        WHERE season_id >= '201209'
        ORDER BY id
    """).fetchall():
        st_goals_by_game[(gr["season_id"], gr["game_id"])].append(dict(gr))

    st_pens_by_game = defaultdict(list)
    for pr in c.execute("""
        SELECT id, game_id, season_id, is_blue_devils, period, time_remaining, pim
        FROM game_penalties
        WHERE season_id >= '201209'
        ORDER BY id
    """).fetchall():
        st_pens_by_game[(pr["season_id"], pr["game_id"])].append(dict(pr))

    goal_strength_by_id: dict[int, str] = {}
    st_game_results = []
    for g in st_games_rows:
        gkey = (g["season_id"], g["game_id"])
        g_ev = [{
            "key": r["id"], "is_bd": r["is_blue_devils"],
            "period": r["period"], "time_remaining": r["time_remaining"],
        } for r in st_goals_by_game[gkey]]
        p_ev = [{
            "is_bd": r["is_blue_devils"], "period": r["period"],
            "time_remaining": r["time_remaining"], "pim": r["pim"],
        } for r in st_pens_by_game[gkey]]
        sim = simulate_game_special_teams(g_ev, p_ev, period_lengths)
        for gid_row, (strength, _mp) in sim["goal_tags"].items():
            goal_strength_by_id[gid_row] = strength
        st_game_results.append((g, sim, st_goals_by_game[gkey]))

    season_meta_map = {s["season_id"]: s for s in seasons}

    def build_special_teams_bundle(scope_filter: str | None) -> dict:
        gp = 0
        bd_ppg = bd_ppo = bd_shg = bd_evg = bd_pp_sec = bd_5v3 = 0
        opp_ppg = opp_ppo = opp_shg = opp_evg = opp_pp_sec = opp_5v3 = 0
        coinc = 0
        by_sid = defaultdict(lambda: {
            "gp": 0, "ppg": 0, "ppo": 0, "ppga": 0, "pko": 0, "shg": 0, "shga": 0,
            "pp_sec": 0, "pk_sec": 0,
        })
        sk_map = defaultdict(lambda: {"ppg": 0, "ppa": 0, "shg": 0, "sha": 0})
        ss_ppg_map = defaultdict(int)
        ss_shg_map = defaultdict(int)
        best_pp_games = []
        best_sh_games = []

        for g, sim, g_goals in st_game_results:
            if scope_filter and g["game_type"] != scope_filter:
                continue
            gp += 1
            bd_ppg += sim["bd_ppg"]; bd_ppo += sim["bd_ppo"]; bd_shg += sim["bd_shg"]
            bd_evg += sim["bd_evg"]; bd_pp_sec += sim["bd_pp_sec"]; bd_5v3 += sim["bd_5v3"]
            opp_ppg += sim["opp_ppg"]; opp_ppo += sim["opp_ppo"]; opp_shg += sim["opp_shg"]
            opp_evg += sim["opp_evg"]; opp_pp_sec += sim["opp_pp_sec"]; opp_5v3 += sim["opp_5v3"]
            coinc += sim["coinc_cancelled"]

            sd = by_sid[g["season_id"]]
            sd["gp"] += 1
            sd["ppg"] += sim["bd_ppg"]; sd["ppo"] += sim["bd_ppo"]
            sd["ppga"] += sim["opp_ppg"]; sd["pko"] += sim["opp_ppo"]
            sd["shg"] += sim["bd_shg"]; sd["shga"] += sim["opp_shg"]
            sd["pp_sec"] += sim["bd_pp_sec"]; sd["pk_sec"] += sim["opp_pp_sec"]

            base_game = {
                "season_id": g["season_id"],
                "season_label": season_label_map.get(g["season_id"], g["season_id"]),
                "game_id": g["game_id"],
                "game_type": g["game_type"],
                "date_iso": g["date_iso"] or "",
                "opponent": g["opponent_name"] or "",
                "score": f"{g['bd_score']}-{g['opp_score']}",
                "result": g["result"] or "",
            }
            if sim["bd_ppg"] >= 2 or (scope_filter == "playoff" and sim["bd_ppg"] >= 1):
                best_pp_games.append({
                    **base_game,
                    "ppg": sim["bd_ppg"], "ppo": sim["bd_ppo"],
                    "pp_pct": round(100.0 * sim["bd_ppg"] / sim["bd_ppo"], 1) if sim["bd_ppo"] else 0.0,
                })
            if sim["bd_shg"] >= 1:
                best_sh_games.append({
                    **base_game,
                    "shg": sim["bd_shg"],
                    "kills": max(0, sim["opp_ppo"] - sim["opp_ppg"]),
                    "pko": sim["opp_ppo"],
                })

            for gl in g_goals:
                if not gl["is_blue_devils"]:
                    continue
                strength = goal_strength_by_id.get(gl["id"], "EV")
                if strength not in ("PP", "SH"):
                    continue
                sc = gl["scorer_name"]
                if sc:
                    if strength == "PP":
                        sk_map[sc]["ppg"] += 1
                        ss_ppg_map[(g["season_id"], sc)] += 1
                    else:
                        sk_map[sc]["shg"] += 1
                        ss_shg_map[(g["season_id"], sc)] += 1
                for ak in ("assist1_name", "assist2_name"):
                    an = gl[ak]
                    if an:
                        sk_map[an]["ppa" if strength == "PP" else "sha"] += 1

        bd_kills = max(0, opp_ppo - opp_ppg)
        pp_pct = round(100.0 * bd_ppg / bd_ppo, 1) if bd_ppo else 0.0
        pk_pct = round(100.0 * bd_kills / opp_ppo, 1) if opp_ppo else 0.0
        net_st = (bd_ppg + bd_shg) - (opp_ppg + opp_shg)

        by_season = []
        for sid in sorted(by_sid.keys()):
            sd = by_sid[sid]
            smeta = season_meta_map.get(sid, {})
            s_kills = max(0, sd["pko"] - sd["ppga"])
            by_season.append({
                "season_id": sid,
                "label": season_label_map.get(sid, sid),
                "term": smeta.get("term") or "",
                "division": smeta.get("division_name") or "",
                "gp": sd["gp"],
                "ppg": sd["ppg"], "ppo": sd["ppo"],
                "pp_pct": round(100.0 * sd["ppg"] / sd["ppo"], 1) if sd["ppo"] else 0.0,
                "kills": s_kills, "pko": sd["pko"], "ppga": sd["ppga"],
                "pk_pct": round(100.0 * s_kills / sd["pko"], 1) if sd["pko"] else 0.0,
                "shg": sd["shg"], "shga": sd["shga"],
                "net_st": (sd["ppg"] + sd["shg"]) - (sd["ppga"] + sd["shga"]),
                "pp_min": round(sd["pp_sec"] / 60.0, 1),
                "pk_min": round(sd["pk_sec"] / 60.0, 1),
            })

        skater_leaders = []
        for pname, d in sk_map.items():
            ppp = d["ppg"] + d["ppa"]
            shp = d["shg"] + d["sha"]
            skater_leaders.append({
                "player_name": pname,
                "ppg": d["ppg"], "ppa": d["ppa"], "ppp": ppp,
                "shg": d["shg"], "sha": d["sha"], "shp": shp,
                "st_pts": ppp + shp,
            })
        skater_leaders.sort(key=lambda x: (-x["st_pts"], -x["ppg"], -x["shg"], x["player_name"]))

        def _ss_rows(m, key):
            rows = [{
                "season_id": sid,
                "season_label": season_label_map.get(sid, sid),
                "term": (season_meta_map.get(sid) or {}).get("term") or "",
                "player_name": nm,
                key: cnt,
            } for (sid, nm), cnt in m.items()]
            rows.sort(key=lambda x: (-x[key], -int(x["season_id"]), x["player_name"]))
            return rows[:12]

        best_pp_games.sort(key=lambda x: (-x["ppg"], -x["pp_pct"], x["ppo"], -int(x["season_id"]), x["date_iso"]))
        best_sh_games.sort(key=lambda x: (-x["shg"], -int(x["season_id"]), x["date_iso"]))

        return {
            "summary": {
                "gp": gp,
                "bd_ppg": bd_ppg, "bd_ppo": bd_ppo, "pp_pct": pp_pct,
                "bd_pp_min": round(bd_pp_sec / 60.0, 1),
                "bd_shga": opp_shg,
                "opp_ppg": opp_ppg, "opp_ppo": opp_ppo, "bd_kills": bd_kills, "pk_pct": pk_pct,
                "bd_pk_min": round(opp_pp_sec / 60.0, 1),
                "bd_shg": bd_shg,
                "net_st": net_st,
                "bd_evg": bd_evg, "opp_evg": opp_evg,
                "five_on_three": bd_5v3, "three_on_five": opp_5v3,
                "coinc_cancelled": coinc,
                "clock_label": clock_label,
            },
            "by_season": by_season,
            "skater_leaders": skater_leaders,
            "single_season_ppg": _ss_rows(ss_ppg_map, "ppg"),
            "single_season_shg": _ss_rows(ss_shg_map, "shg"),
            "best_pp_games": best_pp_games[:12],
            "best_sh_games": best_sh_games[:12],
        }

    special_teams = {
        "regular": build_special_teams_bundle("regular"),
        "playoffs": build_special_teams_bundle("playoff"),
        "all": build_special_teams_bundle(None),
    }

    st_reg_by_sid = {r["season_id"]: r for r in special_teams["regular"]["by_season"]}
    st_po_by_sid = {r["season_id"]: r for r in special_teams["playoffs"]["by_season"]}

    def _st_brief(r):
        return {
            "gp": r["gp"], "ppg": r["ppg"], "ppo": r["ppo"], "pp_pct": r["pp_pct"],
            "kills": r["kills"], "pko": r["pko"], "ppga": r["ppga"], "pk_pct": r["pk_pct"],
            "shg": r["shg"], "shga": r["shga"], "net_st": r["net_st"],
        } if r else None

    for s in seasons:
        s["st_reg"] = _st_brief(st_reg_by_sid.get(s["season_id"]))
        s["st_po"] = _st_brief(st_po_by_sid.get(s["season_id"]))

    st_reg_sk = {r["player_name"]: r for r in special_teams["regular"]["skater_leaders"]}
    st_po_sk = {r["player_name"]: r for r in special_teams["playoffs"]["skater_leaders"]}
    for sk in skaters_career:
        nm = sk["player_name"]
        rs, ps = st_reg_sk.get(nm), st_po_sk.get(nm)
        sk["pp_g"] = rs["ppg"] if rs else 0
        sk["sh_g"] = rs["shg"] if rs else 0
        sk["po_pp_g"] = ps["ppg"] if ps else 0
        sk["po_sh_g"] = ps["shg"] if ps else 0

    # --- Milestone Watch (final / latest roster) ---
    latest_active_season = next(
        (s for s in reversed(seasons) if s["status"] == "in_progress"),
        next((s for s in reversed(seasons) if s["status"] == "played"), None),
    )
    team_is_active = bool(latest_active_season and latest_active_season["status"] == "in_progress")
    milestones_watch = {"season_id": None, "season_label": "", "items": [], "is_active": team_is_active}
    if latest_active_season:
        lsid = latest_active_season["season_id"]
        active_roster_names = {
            r["player_name"] for r in c.execute(
                "SELECT DISTINCT player_name FROM player_season_stats WHERE season_id = ? AND COALESCE(gp, 0) > 0",
                (lsid,),
            ).fetchall()
        }
        sk_by_name = {sk["player_name"]: sk for sk in skaters_career}

        def _next_ms(val: int, steps: list[int]):
            for m in steps:
                if val < m:
                    return m, m - val
            return None, None

        ms_specs = [
            ("GP", "gp", [50, 100, 150, 200, 250, 300, 350, 400, 450, 500, 600], 15, 0),
            ("Goals", "g", [25, 50, 75, 100, 125, 150, 200, 250, 300], 10, 1),
            ("Assists", "a", [25, 50, 75, 100, 125, 150, 200, 250, 300], 12, 1),
            ("Points", "pts", [50, 100, 150, 200, 250, 300, 350, 400, 500], 15, 0),
            ("PIM", "pim", [50, 100, 150, 200, 250], 10, 2),
        ]
        ms_items = []
        for nm in sorted(active_roster_names):
            sk = sk_by_name.get(nm)
            if not sk:
                continue
            for label, col, steps, max_rem, prio in ms_specs:
                cur = sk.get(col) or 0
                if cur <= 0:
                    continue
                tgt, rem = _next_ms(cur, steps)
                if tgt and rem <= max_rem:
                    ms_items.append({
                        "player_name": nm, "stat": label, "current": cur, "target": tgt,
                        "remaining": rem, "pct": round(100.0 * cur / tgt, 1), "_prio": prio,
                    })
        ms_items.sort(key=lambda x: (x["remaining"], x["_prio"], -x["target"], x["player_name"]))
        for it in ms_items:
            it.pop("_prio", None)
        milestones_watch.update({
            "season_id": lsid, "season_label": latest_active_season["label"], "items": ms_items,
        })

    # --- Individual Point / Goal / Assist Streaks & Ironman (Regular Season Boxscores) ---
    reg_bs_ordered = [dict(r) for r in c.execute("""
        SELECT game_id, season_id, date_iso, opponent_name, bd_score, opp_score, result
        FROM games
        WHERE game_type = 'regular' AND has_gamesheet = 1 AND result IN ('W','L','T')
        ORDER BY date_iso ASC, game_id ASC
    """).fetchall()]
    reg_game_idx = {(g["season_id"], g["game_id"]): i for i, g in enumerate(reg_bs_ordered)}
    last_team_game_idx = len(reg_bs_ordered) - 1

    gps_reg_ordered = [dict(r) for r in c.execute("""
        SELECT gps.player_name, gps.season_id, gps.game_id, gps.g, gps.a, gps.pts,
               g.date_iso, g.opponent_name, g.bd_score, g.opp_score, g.result
        FROM game_player_stats gps
        JOIN games g ON g.game_id = gps.game_id AND g.season_id = gps.season_id
        WHERE gps.is_blue_devils = 1 AND g.game_type = 'regular' AND g.has_gamesheet = 1 AND g.result IN ('W','L','T')
        ORDER BY g.date_iso ASC, g.game_id ASC
    """).fetchall()]
    gps_by_player_reg = defaultdict(list)
    for r in gps_reg_ordered:
        gps_by_player_reg[r["player_name"]].append(r)

    def _pack_pstreak(nm: str, seq: list[dict], is_active: bool) -> dict:
        return {
            "player_name": nm, "length": len(seq), "active": is_active,
            "start_date": seq[0]["date_iso"] or "", "end_date": seq[-1]["date_iso"] or "",
            "start_season": season_label_map.get(seq[0]["season_id"], seq[0]["season_id"]),
            "end_season": season_label_map.get(seq[-1]["season_id"], seq[-1]["season_id"]),
            "g": sum(x["g"] or 0 for x in seq), "a": sum(x["a"] or 0 for x in seq),
            "pts": sum(x["pts"] or 0 for x in seq),
            "games": [{
                "sid": x["season_id"], "gid": x["game_id"], "d": x["date_iso"] or "",
                "opp": x["opponent_name"] or "", "sc": f"{x['bd_score']}-{x['opp_score']}",
                "res": x["result"] or "", "g": x["g"] or 0, "a": x["a"] or 0, "p": x["pts"] or 0,
            } for x in seq],
        }

    all_pt_streaks, all_g_streaks, all_a_streaks, all_ironman = [], [], [], []
    for nm, glist in gps_by_player_reg.items():
        cur, prev_i = [], None
        for gm in glist:
            idx = reg_game_idx[(gm["season_id"], gm["game_id"])]
            if prev_i is not None and idx == prev_i + 1:
                cur.append(gm)
            else:
                if len(cur) >= 15:
                    all_ironman.append(_pack_pstreak(nm, cur, False))
                cur = [gm]
            prev_i = idx
        if len(cur) >= 15:
            all_ironman.append(_pack_pstreak(nm, cur, team_is_active and prev_i == last_team_game_idx))

        for col, min_len, bucket in (("pts", 4, all_pt_streaks), ("g", 3, all_g_streaks), ("a", 3, all_a_streaks)):
            cur = []
            for gm in glist:
                if (gm[col] or 0) > 0:
                    cur.append(gm)
                else:
                    if len(cur) >= min_len:
                        bucket.append(_pack_pstreak(nm, cur, False))
                    cur = []
            if len(cur) >= min_len:
                last_idx = reg_game_idx[(cur[-1]["season_id"], cur[-1]["game_id"])]
                is_act = bool(team_is_active and cur[-1]["season_id"] == latest_active_season["season_id"] and last_idx >= last_team_game_idx - 2)
                bucket.append(_pack_pstreak(nm, cur, is_act))

    all_pt_streaks.sort(key=lambda x: (-x["length"], -x["pts"], -x["g"], x["end_date"]))
    all_g_streaks.sort(key=lambda x: (-x["length"], -x["g"], -x["pts"], x["end_date"]))
    all_a_streaks.sort(key=lambda x: (-x["length"], -x["a"], -x["pts"], x["end_date"]))
    all_ironman.sort(key=lambda x: (-x["length"], x["end_date"], x["player_name"]))
    player_streaks = {
        "point": all_pt_streaks[:10], "goal": all_g_streaks[:10],
        "assist": all_a_streaks[:10], "ironman": all_ironman[:10],
    }

    # --- Mr. Clutch Breakdown (Winter 2012-13+ timestamped goals) ---
    gtg_goal_ids: set[int] = set()
    last2_goal_ids: set[int] = set()
    first_goal_ids: set[int] = set()
    clutch_counts = {
        k: defaultdict(lambda: {"p3": 0, "last2": 0, "gtg": 0, "first": 0, "gwg": 0})
        for k in ("regular", "playoffs", "all")
    }
    for g in st_games_rows:
        gkey = (g["season_id"], g["game_id"])
        gls = list(st_goals_by_game[gkey])
        if not gls:
            continue
        gls.sort(key=lambda x: (
            _st_parse_period(x["period"]) or 9,
            -(_gwg_parse_rem(x["time_remaining"])),
            x["id"],
        ))
        scopes = ["playoffs", "all"] if g["game_type"] == "playoff" else ["regular", "all"]
        bd_sc = opp_sc = 0
        for idx, go in enumerate(gls):
            sc = go["scorer_name"]
            pn = _st_parse_period(go["period"])
            rs = _gwg_parse_rem(go["time_remaining"])
            if go["is_blue_devils"]:
                was_trailing = (bd_sc < opp_sc)
                bd_sc += 1
                is_first = (idx == 0)
                is_p3 = (pn == 3)
                is_l2 = (pn == 3 and 0 <= rs <= 120)
                is_gtg = (was_trailing and bd_sc == opp_sc)
                is_gwg = (go["id"] in gwg_goal_ids)
                if is_first:
                    first_goal_ids.add(go["id"])
                if is_l2:
                    last2_goal_ids.add(go["id"])
                if is_gtg:
                    gtg_goal_ids.add(go["id"])
                if sc:
                    for sc_key in scopes:
                        d = clutch_counts[sc_key][sc]
                        if is_p3: d["p3"] += 1
                        if is_l2: d["last2"] += 1
                        if is_gtg: d["gtg"] += 1
                        if is_first: d["first"] += 1
                        if is_gwg: d["gwg"] += 1
            else:
                opp_sc += 1

    clutch_leaders = {}
    for sc_key in ("regular", "playoffs", "all"):
        rows_c = [{
            "player_name": nm, "p3": d["p3"], "last2": d["last2"], "gtg": d["gtg"],
            "first": d["first"], "gwg": d["gwg"],
        } for nm, d in clutch_counts[sc_key].items() if (d["p3"] + d["last2"] + d["gtg"] + d["first"] + d["gwg"]) > 0]
        rows_c.sort(key=lambda x: (-x["p3"], -x["gwg"], -x["gtg"], -x["last2"], x["player_name"]))
        clutch_leaders[sc_key] = rows_c

    # --- Team Record WITH vs. WITHOUT Each Player ("Lineup Impact") ---
    reg_games_by_sid = defaultdict(list)
    for g in reg_bs_ordered:
        reg_games_by_sid[g["season_id"]].append(g)
    dressed_in_game = defaultdict(set)
    p_season_gp = defaultdict(lambda: defaultdict(int))
    for r in gps_reg_ordered:
        dressed_in_game[(r["season_id"], r["game_id"])].add(r["player_name"])
        p_season_gp[r["player_name"]][r["season_id"]] += 1

    def _impact_rec(glist: list[dict]) -> dict:
        gp = len(glist)
        w = sum(1 for g in glist if g["result"] == "W")
        l = sum(1 for g in glist if g["result"] == "L")
        t = sum(1 for g in glist if g["result"] == "T")
        gf = sum(g["bd_score"] or 0 for g in glist)
        ga = sum(g["opp_score"] or 0 for g in glist)
        return {
            "gp": gp, "w": w, "l": l, "t": t,
            "pts_pct": round(100.0 * (w * 2 + t) / (gp * 2), 1) if gp else 0.0,
            "diff_pg": round((gf - ga) / gp, 2) if gp else 0.0,
        }

    lineup_impact = []
    impact_by_player = {}
    for nm, s_map in p_season_gp.items():
        qual_sids = [sid for sid, cnt in s_map.items() if cnt >= 2]
        if not qual_sids:
            continue
        w_games, wo_games = [], []
        for sid in qual_sids:
            for g in reg_games_by_sid[sid]:
                (w_games if nm in dressed_in_game[(sid, g["game_id"])] else wo_games).append(g)
        ws, wos = _impact_rec(w_games), _impact_rec(wo_games)
        entry = {
            "player_name": nm, "seasons": len(qual_sids),
            "with_gp": ws["gp"], "with_w": ws["w"], "with_l": ws["l"], "with_t": ws["t"],
            "with_pts_pct": ws["pts_pct"], "with_diff_pg": ws["diff_pg"],
            "wo_gp": wos["gp"], "wo_w": wos["w"], "wo_l": wos["l"], "wo_t": wos["t"],
            "wo_pts_pct": wos["pts_pct"], "wo_diff_pg": wos["diff_pg"],
            "delta_pts_pct": round(ws["pts_pct"] - wos["pts_pct"], 1) if wos["gp"] > 0 else None,
            "delta_diff_pg": round(ws["diff_pg"] - wos["diff_pg"], 2) if wos["gp"] > 0 else None,
        }
        impact_by_player[nm] = entry
        if ws["gp"] >= 10 and wos["gp"] >= 3:
            lineup_impact.append(entry)
    lineup_impact.sort(key=lambda x: (-(x["delta_pts_pct"] if x["delta_pts_pct"] is not None else -999), -x["with_gp"], x["player_name"]))

    core_payload = {
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "team_meta": team_meta,
        "coverage": {
            "seasons_checked": len(seasons),
            "active_seasons": sum(1 for s in seasons if s["status"] in ("played", "in_progress")),
            "regular_boxscores": sum(s["gamesheets_count"] or 0 for s in seasons),
            "playoff_boxscores": sum(s["playoff_gamesheets_count"] or 0 for s in seasons),
            "total_boxscores": sum((s["gamesheets_count"] or 0) + (s["playoff_gamesheets_count"] or 0) for s in seasons),
        },
        "franchise_totals": franchise_totals,
        "banners": banners,
        "seasons": seasons,
        "skaters_career": skaters_career,
        "goalies_career": goalies_career,
        "goalie_season_history": goalie_season_history,
        "single_season_records": single_season_records,
        "best_games": best_games,
        "goalie_histograms": goalie_histograms,
        "chad_ga_tracker": None,
        "mercy": {"wins": mercy_wins, "losses": mercy_losses, "by_opponent": mercy_by_opp},
        "streaks": streaks,
        "player_streaks": player_streaks,
        "clutch_leaders": clutch_leaders,
        "lineup_impact": lineup_impact,
        "milestones_watch": milestones_watch,
        "penalties": penalties,
        "special_teams": special_teams,
        "playoff_boxscore_games": playoff_boxscore_games,
        "rivalries": rivalries,
        "opponent_players": opponent_players,
        "opponent_goalies": opponent_goalies,
        "splits": splits,
        "chemistry": top_duos,
    }
    write_json(out_dir / "core.json", core_payload)

    # --- Per-season lazy bundles ---
    canon_map = {}
    for tbl, cols in [
        ("player_season_stats", ["player_name"]),
        ("goalie_season_stats", ["player_name"]),
        ("division_leaders", ["player_name"]),
        ("game_player_stats", ["player_name"]),
        ("game_goals", ["scorer_name", "assist1_name", "assist2_name"]),
        ("game_penalties", ["player_name"]),
        ("games", ["home_goalie", "away_goalie", "bd_goalie"]),
    ]:
        for col in cols:
            for (nm,) in c.execute(f"SELECT DISTINCT {col} FROM {tbl} WHERE {col} IS NOT NULL AND {col} != ''").fetchall():
                canon_map.setdefault(nm.lower(), nm)
    for alias_low, target in name_aliases.items():
        canon_map[alias_low] = canon_map.get(target.lower(), target)

    def normalize_name(raw: str | None) -> str | None:
        return _canon_name(raw, canon_map, name_aliases)

    def normalize_game_list(games_list: list) -> list:
        for g in games_list:
            for k in ("home_goalie", "away_goalie", "bd_goalie"):
                if g.get(k):
                    g[k] = normalize_name(g[k])
            for side in ("home_roster", "away_roster"):
                for pl in g.get(side, []):
                    if pl.get("player_name"):
                        pl["player_name"] = normalize_name(pl["player_name"])
            if pure_goalies:
                is_home = bool(g.get("is_blue_devils_home"))
                our_roster = g.get("home_roster", []) if is_home else g.get("away_roster", [])
                for pl in our_roster:
                    if pl.get("player_name") in pure_goalies:
                        g["bd_goalie"] = pl["player_name"]
                        if is_home:
                            g["home_goalie"] = pl["player_name"]
                        else:
                            g["away_goalie"] = pl["player_name"]
                        break
            for side in ("home_scoring", "away_scoring"):
                for gl in g.get(side, []):
                    for k in ("scorer_name", "assist1_name", "assist2_name"):
                        if gl.get(k):
                            gl[k] = normalize_name(gl[k])
            # Tag the Game-Winning Goal (Winter 2012-13+ timestamped box scores)
            if (g.get("season_id") or "") >= "201209" and g.get("has_gamesheet"):
                hs, as_ = g.get("home_score"), g.get("away_score")
                if hs is not None and as_ is not None and hs != as_:
                    win_side = "home_scoring" if hs > as_ else "away_scoring"
                    lose_score = min(hs, as_)
                    w_goals = g.get(win_side, [])
                    evs = []
                    for i_g, gl in enumerate(w_goals):
                        p_num = _gwg_parse_per(gl.get("period"))
                        if p_num is not None:
                            evs.append((p_num, -_gwg_parse_rem(gl.get("time_remaining")), i_g, gl))
                    if len(evs) == max(hs, as_) and lose_score < len(evs):
                        evs.sort(key=lambda e: (e[0], e[1], e[2]))
                        evs[lose_score][3]["is_gwg"] = True
            # Estimate Special Teams & tag goal strengths (Winter 2012-13+ timestamped box scores)
            if (g.get("season_id") or "") >= "201209" and g.get("has_gamesheet"):
                is_team_home_flag = bool(g.get("is_blue_devils_home"))
                g_ev = []
                g_refs = {}
                for side_name, side_is_home in (("home_scoring", True), ("away_scoring", False)):
                    side_is_bd = 1 if (side_is_home == is_team_home_flag) else 0
                    for i_g, gl in enumerate(g.get(side_name, [])):
                        ek = (side_name, i_g)
                        g_refs[ek] = gl
                        g_ev.append({
                            "key": ek, "is_bd": side_is_bd,
                            "period": gl.get("period"), "time_remaining": gl.get("time_remaining"),
                        })
                p_ev = []
                for side_name, side_is_home in (("home_penalties", True), ("away_penalties", False)):
                    side_is_bd = 1 if (side_is_home == is_team_home_flag) else 0
                    for pn in g.get(side_name, []):
                        p_ev.append({
                            "is_bd": side_is_bd, "period": pn.get("period"),
                            "time_remaining": pn.get("time_remaining"), "pim": pn.get("pim"),
                        })
                sim = simulate_game_special_teams(g_ev, p_ev, period_lengths)
                for ek, (strength, mp) in sim["goal_tags"].items():
                    g_refs[ek]["strength"] = strength
                    if strength != "EV":
                        g_refs[ek]["manpower"] = mp
                g["st"] = {
                    "bd_ppg": sim["bd_ppg"], "bd_ppo": sim["bd_ppo"],
                    "opp_ppg": sim["opp_ppg"], "opp_ppo": sim["opp_ppo"],
                    "bd_shg": sim["bd_shg"], "opp_shg": sim["opp_shg"],
                }
            for side in ("home_penalties", "away_penalties"):
                for pn in g.get(side, []):
                    if pn.get("player_name"):
                        pn["player_name"] = normalize_name(pn["player_name"])
        return games_list

    seasons_out = out_dir / "seasons"
    seasons_out.mkdir(parents=True, exist_ok=True)
    for s in seasons:
        sid = s["season_id"]
        if not s["dir_name"] or not s.get("team_slug"):
            continue
        sdir = TEAMS_DIR / s["team_slug"] / "seasons" / s["dir_name"]

        # Pull skaters & goalies directly from SQLite so reconciled 2008-09 GP & canonical names match Career Leaderboards 100%
        skaters_list = [
            dict(r) for r in c.execute(
                """SELECT season_id, team_id, jersey, player_name, gp, g, a, pts, pim
                   FROM player_season_stats WHERE season_id = ? ORDER BY pts DESC, g DESC, player_name""",
                (sid,),
            ).fetchall()
        ]
        goalies_list = [
            dict(r) for r in c.execute(
                """SELECT team_id, jersey, player_name, gp, ga, ROUND(gaa, 2) AS gaa, sho
                   FROM goalie_season_stats WHERE season_id = ? ORDER BY gp DESC, player_name""",
                (sid,),
            ).fetchall()
        ]

        div_leaders = json.loads((sdir / "division_leaders.json").read_text(encoding="utf-8"))
        for cat in ("skaters", "goalies", "penalties"):
            for r in div_leaders.get(cat, []):
                if r.get("player_name"):
                    r["player_name"] = normalize_name(r["player_name"])

        game_logs = normalize_game_list(json.loads((sdir / "game_logs.json").read_text(encoding="utf-8")))
        po_game_logs = normalize_game_list(
            json.loads((sdir / "playoff_game_logs.json").read_text(encoding="utf-8"))
            if (sdir / "playoff_game_logs.json").exists() else []
        )

        bundle = {
            "metadata": json.loads((sdir / "metadata.json").read_text(encoding="utf-8")),
            "playoff_finish": s["playoff_finish"],
            "special_teams": {"regular": s.get("st_reg"), "playoffs": s.get("st_po")},
            "standings": json.loads((sdir / "standings.json").read_text(encoding="utf-8")),
            "skaters": skaters_list,
            "goalies": goalies_list,
            "division_leaders": div_leaders,
            "playoff_results": json.loads((sdir / "playoff_results.json").read_text(encoding="utf-8")),
            "game_logs": game_logs,
            "playoff_game_logs": po_game_logs,
        }
        write_json(seasons_out / f"{sid}.json", bundle)

    # --- Players Detail Bundle ---
    bd_seasons_by_player = defaultdict(list)
    for r in c.execute("""
        SELECT p.player_name, p.season_id, s.label AS season_label, s.division_name, s.team_name,
               p.jersey, p.gp, p.g, p.a, p.pts, p.pim
        FROM player_season_stats p
        JOIN seasons s ON s.season_id = p.season_id
        WHERE COALESCE(p.gp, 0) > 0 OR COALESCE(p.pts, 0) > 0 OR COALESCE(p.pim, 0) > 0
        ORDER BY p.season_id DESC
    """).fetchall():
        bd_seasons_by_player[r["player_name"]].append(dict(r))

    bd_logs_by_player = defaultdict(list)
    for r in c.execute("""
        SELECT gps.player_name, gps.season_id, gps.game_id, gps.game_type, gps.date_iso,
               g.opponent_name, g.bd_score, g.opp_score, g.result, g.rink, g.bracket_or_stage,
               gps.jersey, gps.g, gps.a, gps.pts, gps.pim
        FROM game_player_stats gps
        JOIN games g ON g.game_id = gps.game_id AND g.season_id = gps.season_id
        WHERE gps.is_blue_devils = 1
        ORDER BY gps.date_iso DESC, gps.game_id DESC
    """).fetchall():
        bd_logs_by_player[r["player_name"]].append({
            "sid": r["season_id"], "gid": r["game_id"],
            "gt": "P" if r["game_type"] == "playoff" else "R",
            "d": r["date_iso"], "opp": r["opponent_name"],
            "sc": f"{r['bd_score']}-{r['opp_score']}", "res": r["result"],
            "rk": r["rink"], "st": r["bracket_or_stage"],
            "g": r["g"], "a": r["a"], "p": r["pts"], "pim": r["pim"],
        })

    bd_goals_by_player = defaultdict(list)
    for r in c.execute("""
        SELECT gl.id AS goal_row_id, gl.scorer_name, gl.season_id, gl.game_id, gl.game_type, g.date_iso,
               g.opponent_name, g.bd_score, g.opp_score, g.result, g.rink,
               gl.period, gl.time_remaining, gl.assist1_name, gl.assist2_name,
               gl.assist1_jersey, gl.assist2_jersey
        FROM game_goals gl
        JOIN games g ON g.game_id = gl.game_id AND g.season_id = gl.season_id
        WHERE gl.is_blue_devils = 1 AND gl.scorer_name IS NOT NULL
        ORDER BY g.date_iso ASC, gl.game_id ASC, gl.period ASC, gl.time_remaining DESC, gl.id ASC
    """).fetchall():
        a1 = r["assist1_name"] or (f"#{r['assist1_jersey']}" if r["assist1_jersey"] else "")
        a2 = r["assist2_name"] or (f"#{r['assist2_jersey']}" if r["assist2_jersey"] else "")
        g_entry = {
            "sid": r["season_id"], "gid": r["game_id"],
            "gt": "P" if r["game_type"] == "playoff" else "R",
            "d": r["date_iso"] or "", "opp": r["opponent_name"] or "",
            "sc": f"{r['bd_score']}-{r['opp_score']}", "res": r["result"] or "",
            "per": r["period"] or "", "tm": r["time_remaining"] or "",
            "a1": a1, "a2": a2,
        }
        if r["goal_row_id"] in gwg_goal_ids:
            g_entry["gwg"] = 1
        if r["goal_row_id"] in gtg_goal_ids:
            g_entry["gtg"] = 1
        if r["goal_row_id"] in last2_goal_ids:
            g_entry["l2"] = 1
        if r["goal_row_id"] in first_goal_ids:
            g_entry["fg"] = 1
        st_tag = goal_strength_by_id.get(r["goal_row_id"])
        if st_tag in ("PP", "SH"):
            g_entry["st"] = st_tag
        bd_goals_by_player[r["scorer_name"]].append(g_entry)

    bd_pens_by_player = defaultdict(list)
    for r in all_pen_rows:
        if not r["is_blue_devils"] or not r["player_name"]:
            continue
        bd_pens_by_player[r["player_name"]].append({
            "sid": r["season_id"], "gid": r["game_id"],
            "gt": "P" if r["game_type"] == "playoff" else "R",
            "d": r["date_iso"] or "", "opp": r["opponent_name"] or "",
            "sc": f"{r['bd_score']}-{r['opp_score']}", "res": r["result"] or "",
            "per": r["period"] or "", "tm": r["time_remaining"] or "",
            "pim": r["pim"] or 0, "inf": r["infraction"] or "",
        })

    # Per-player Favorite Opponents ("Opponent Killer") across all boxscores
    bd_vs_opps_by_player = defaultdict(list)
    for r in c.execute("""
        SELECT gps.player_name, g.opponent_name,
               COUNT(*) AS gp, SUM(gps.g) AS g, SUM(gps.a) AS a, SUM(gps.pts) AS pts, SUM(gps.pim) AS pim
        FROM game_player_stats gps
        JOIN games g ON g.game_id = gps.game_id AND g.season_id = gps.season_id
        WHERE gps.is_blue_devils = 1 AND g.opponent_name IS NOT NULL
        GROUP BY gps.player_name, g.opponent_name
        ORDER BY gps.player_name, pts DESC, g DESC, gp ASC
    """).fetchall():
        gp_o = r["gp"] or 0
        pts_o = r["pts"] or 0
        bd_vs_opps_by_player[r["player_name"]].append({
            "opp": r["opponent_name"],
            "gp": gp_o, "g": r["g"] or 0, "a": r["a"] or 0, "pts": pts_o,
            "pim": r["pim"] or 0,
            "ppg": round(pts_o / gp_o, 2) if gp_o else 0.0,
        })

    bd_players_detail = {}
    all_detail_names = set(all_player_names) | {g["player_name"] for g in goalies_career if not g.get("is_pre2024_po")}
    for name in sorted(all_detail_names):
        top_mates = [
            {"name": mate, "count": cnt}
            for mate, cnt in sorted(player_chem[name].items(), key=lambda kv: -kv[1])[:8]
        ]
        glist = bd_goals_by_player[name]
        for idx, gl in enumerate(glist, 1):
            gl["n"] = idx
        bd_players_detail[name] = {
            "seasons": bd_seasons_by_player[name],
            "linemates": top_mates,
            "vs_opponents": bd_vs_opps_by_player[name],
            "impact": impact_by_player.get(name),
            "games": bd_logs_by_player[name],
            "goals": list(reversed(glist)),
            "penalties": bd_pens_by_player[name],
        }

    if pre24_po_rows:
        pre_games_detail = []
        for r in pre24_po_rows:
            is_h = bool(r["is_team_home"])
            bd_sc = r["home_score"] if is_h else r["away_score"]
            opp_sc = r["away_score"] if is_h else r["home_score"]
            opp_nm = r["away_team"] if is_h else r["home_team"]
            pre_games_detail.append({
                "sid": r["season_id"], "gid": None, "gt": "P",
                "d": infer_po_iso(r["date_raw"], r["season_id"]),
                "opp": opp_nm or "", "sc": f"{bd_sc}-{opp_sc}",
                "res": r["bd_result"] or "", "rk": r["rink"] or "",
                "st": r["bracket_or_stage"] or "Playoffs",
                "g": 0, "a": 0, "p": 0, "pim": 0,
            })
        pre_games_detail.sort(key=lambda x: x["d"], reverse=True)
        bd_players_detail["Playoff Goalie"] = {
            "seasons": [], "linemates": [], "games": pre_games_detail, "goals": [], "penalties": [],
        }

    opp_detail = {}
    for p in opponent_players:
        name = p["player_name"]
        rows = sorted(opp_by_name[name]["regular"] + opp_by_name[name]["playoffs"],
                      key=lambda x: (x["date_iso"] or "", x["game_id"] or 0), reverse=True)
        opp_detail[name] = [{
            "sid": r["season_id"], "gid": r["game_id"],
            "gt": "P" if r["game_type"] == "playoff" else "R",
            "d": r["date_iso"], "tm": r["team_name"],
            "sc": f"{r['bd_score']}-{r['opp_score']}", "res": r["result"],
            "g": r["g"], "a": r["a"], "p": r["pts"], "pim": r["pim"],
        } for r in rows]

    opp_goalies_detail = {}
    for key, d in og_by_key.items():
        disp = og_key_to_display[key]
        rows = sorted(d["regular"] + d["playoffs"],
                      key=lambda x: (x["date_iso"] or "", x["game_id"] or 0), reverse=True)
        opp_goalies_detail[disp] = [{
            "sid": r["season_id"], "gid": r["game_id"],
            "gt": "P" if r["game_type"] == "playoff" else "R",
            "d": r["date_iso"] or "", "tm": r["opponent_name"] or "",
            "sc": f"{r['bd_score']}-{r['opp_score']}", "ga": r["bd_score"] or 0,
            "res": r["result"] or "", "rk": r["rink"] or "",
        } for r in rows]

    referees_detail = {}
    for rf, glist in ref_detail_games.items():
        referees_detail[rf] = sorted(glist, key=lambda x: (x["d"], x["gid"] or 0), reverse=True)

    write_json(out_dir / "players_detail.json", {
        "blue_devils": bd_players_detail,
        "opponents": opp_detail,
        "opponent_goalies": opp_goalies_detail,
        "referees": referees_detail,
    })

    # --- Opponent Teams Detail ---
    opp_team_games = defaultdict(list)
    for g in reg_games:
        opp = g["opponent_name"]
        if not opp:
            continue
        opp_team_games[opp].append({
            "sid": g["season_id"], "slbl": season_label_map.get(g["season_id"], g["season_id"]),
            "gid": g["game_id"], "gt": "R", "d": g["date_iso"] or g["date_raw"] or "",
            "rk": g["rink"] or "", "ha": "H" if g["is_blue_devils_home"] else "A",
            "sc": f"{g['bd_score']}-{g['opp_score']}", "res": g["result"],
            "ot": 0, "st": "", "gl": g["bd_goalie"] or "", "bs": 1 if g["has_gamesheet"] else 0,
        })

    for pg in all_po_games:
        if not pg["involves_blue_devils"] or pg["home_score"] is None or pg["away_score"] is None:
            continue
        bs = po_bs_by_gid.get(pg["game_id"])
        if bs:
            opp = bs["opponent_name"]
            is_home = bool(bs["is_blue_devils_home"])
            bd_sc, opp_sc = bs["bd_score"], bs["opp_score"]
            res = bs["result"]
            d_str = bs["date_iso"] or infer_po_iso(pg["date_raw"], pg["season_id"])
            rk = bs["rink"] or pg["rink"] or ""
            gl = bs["bd_goalie"] or ""
            has_bs = 1
        else:
            is_home = bool(pg.get("is_team_home"))
            opp = pg["away_team"] if is_home else pg["home_team"]
            bd_sc = pg["home_score"] if is_home else pg["away_score"]
            opp_sc = pg["away_score"] if is_home else pg["home_score"]
            res = pg["bd_result"]
            d_str = infer_po_iso(pg["date_raw"], pg["season_id"])
            rk = pg["rink"] or ""
            gl = ""
            has_bs = 0
        if not opp:
            continue
        opp_team_games[opp].append({
            "sid": pg["season_id"], "slbl": season_label_map.get(pg["season_id"], pg["season_id"]),
            "gid": pg["game_id"], "gt": "P", "d": d_str, "rk": rk,
            "ha": "H" if is_home else "A", "sc": f"{bd_sc}-{opp_sc}",
            "res": res, "ot": 1 if pg["is_ot"] else 0,
            "st": pg["bracket_or_stage"] or "Playoffs", "gl": gl, "bs": has_bs,
        })

    bd_vs_opp = defaultdict(list)
    for r in c.execute("""
        SELECT g.opponent_name, gps.player_name,
               COUNT(*) AS gp, SUM(gps.g) AS g, SUM(gps.a) AS a, SUM(gps.pts) AS pts
        FROM game_player_stats gps
        JOIN games g ON g.game_id = gps.game_id AND g.season_id = gps.season_id
        WHERE gps.is_blue_devils = 1 AND g.opponent_name IS NOT NULL
        GROUP BY g.opponent_name, gps.player_name
        HAVING SUM(gps.pts) > 0
        ORDER BY g.opponent_name, pts DESC, g DESC
    """).fetchall():
        if len(bd_vs_opp[r["opponent_name"]]) < 5:
            bd_vs_opp[r["opponent_name"]].append({
                "name": r["player_name"], "gp": r["gp"], "g": r["g"], "a": r["a"], "pts": r["pts"]
            })

    opp_scorers_by_team = defaultdict(list)
    for r in c.execute("""
        SELECT gps.team_name, gps.player_name,
               COUNT(*) AS gp, SUM(gps.g) AS g, SUM(gps.a) AS a, SUM(gps.pts) AS pts
        FROM game_player_stats gps
        WHERE gps.is_blue_devils = 0 AND gps.team_name IS NOT NULL
        GROUP BY gps.team_name, gps.player_name
        HAVING SUM(gps.pts) > 0
        ORDER BY gps.team_name, pts DESC, g DESC
    """).fetchall():
        if len(opp_scorers_by_team[r["team_name"]]) < 5:
            opp_scorers_by_team[r["team_name"]].append({
                "name": r["player_name"], "gp": r["gp"], "g": r["g"], "a": r["a"], "pts": r["pts"]
            })

    opponents_detail = {}
    for opp, glist in opp_team_games.items():
        glist.sort(key=lambda x: (x["sid"], x["gt"] == "P", x["d"], x["gid"] or 0), reverse=True)
        opponents_detail[opp] = {
            "games": glist,
            "top_bd": bd_vs_opp[opp],
            "top_opp": opp_scorers_by_team[opp],
        }

    write_json(out_dir / "opponents_detail.json", opponents_detail)
    conn.close()

    core_kb = (out_dir / "core.json").stat().st_size / 1024
    pl_kb = (out_dir / "players_detail.json").stat().st_size / 1024
    op_kb = (out_dir / "opponents_detail.json").stat().st_size / 1024
    s_files = list(seasons_out.glob("*.json"))
    s_kb = sum(p.stat().st_size for p in s_files) / 1024
    print(f"Exported {out_dir.relative_to(ROOT_DIR)}: core={core_kb:.1f}KB, players={pl_kb:.1f}KB, opps={op_kb:.1f}KB, seasons({len(s_files)})={s_kb:.1f}KB")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--group", default="all", help="Dashboard group slug (randy-savages, tar-heels, peter-griffins, beginner) or 'all'")
    args = p.parse_args()

    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    hist_by_slug = {t["slug"]: t for t in cfg["historical_teams"]}

    groups = list(cfg["dashboard_groups"].keys()) if args.group == "all" else [args.group]
    for gslug in groups:
        if gslug not in cfg["dashboard_groups"]:
            raise SystemExit(f"Unknown dashboard group '{gslug}'")
        gcfg = cfg["dashboard_groups"][gslug]
        members = [hist_by_slug[s] for s in gcfg["teams"]]
        db_path = TEAMS_DIR / gslug / f"{gslug}.sqlite"
        out_dir = DOCS_DIR / gslug / "data"
        export_bundle(db_path, out_dir, gcfg, members)

        # For grouped dashboards (e.g., beginner), also export per-team sub-bundles for filter chips
        if gcfg.get("is_grouped"):
            for tc in members:
                sub_meta = {
                    "slug": tc["slug"],
                    "display_name": tc["display_name"],
                    "short_name": tc["short_name"],
                    "era_label": tc.get("league_label", ""),
                    "subtitle": f"{tc['display_name']} • {tc.get('league_label', '')}",
                    "is_grouped": False,
                    "teams": [tc["slug"]],
                }
                export_bundle(TEAMS_DIR / tc["slug"] / f"{tc['slug']}.sqlite", out_dir / tc["slug"], sub_meta, [tc])


if __name__ == "__main__":
    main()
