#!/usr/bin/env python3
"""
Exports data/career.sqlite into docs/data/career.json for the unified
7-team personal Career Hub dashboard (docs/index.html).

Regular Season and 2024+ Playoff Box Score stats are cleanly separated
throughout so totals match each standalone team dashboard (e.g. Blue Devils
Regular Season = 357 GP, 44G, 149A, 193 Pts; 2024+ Playoffs = 14 GP, 2G, 5A, 7 Pts).

Usage:
  python3 scripts/export_career_dashboard.py
"""

import datetime as dt
import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config" / "teams.json"
CAREER_DB_PATH = ROOT_DIR / "data" / "career.sqlite"
OUT_PATH = ROOT_DIR / "docs" / "data" / "career.json"


def pct(w: int, t: int, otl: int, gp: int) -> float:
    if not gp:
        return 0.0
    return round(((w * 2 + t + otl) / (gp * 2)) * 100.0, 1)


def win_pct(w: int, gp: int) -> float:
    if not gp:
        return 0.0
    return round((w / gp) * 100.0, 1)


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


def hour_label(time_raw: str | None) -> tuple[int | None, str | None]:
    h24 = parse_hour(time_raw)
    if h24 is None:
        return None, None
    h12 = h24 - 12 if h24 > 12 else (12 if h24 == 0 else h24)
    suf = "PM" if h24 >= 12 else "AM"
    return h24, f"{h12}:00–{h12}:59 {suf}"


def make_player_split(label: str, rows: list[dict], extra: dict | None = None) -> dict:
    gp = len(rows)
    g = sum(r["g"] for r in rows)
    a = sum(r["a"] for r in rows)
    pts = sum(r["pts"] for r in rows)
    pim = sum(r["pim"] for r in rows)
    w = sum(1 for r in rows if r["result"] == "W")
    l = sum(1 for r in rows if r["result"] == "L")
    t = sum(1 for r in rows if r["result"] == "T")
    otl = sum(1 for r in rows if r["result"] == "OTL")
    decided = w + l + t + otl
    out = {
        "label": label,
        "gp": gp, "g": g, "a": a, "pts": pts, "pim": pim,
        "ppg": round(pts / gp, 2) if gp else 0.0,
        "gpg": round(g / gp, 2) if gp else 0.0,
        "apg": round(a / gp, 2) if gp else 0.0,
        "w": w, "l": l, "t": t, "otl": otl,
        "win_pct": win_pct(w, decided),
        "pts_pct": pct(w, t, otl, decided),
    }
    if extra:
        out.update(extra)
    return out


def compute_personal_streaks(games_chrono: list[dict], metric: str) -> list[dict]:
    runs, cur = [], []
    for g in games_chrono:
        if (g.get(metric) or 0) > 0:
            cur.append(g)
        else:
            if cur:
                runs.append(cur)
                cur = []
    if cur:
        runs.append(cur)

    out = []
    for st in runs:
        if len(st) < 2:
            continue
        tot_g = sum(x["g"] for x in st)
        tot_a = sum(x["a"] for x in st)
        tot_pts = sum(x["pts"] for x in st)
        teams = sorted({x["team_name"] for x in st})
        out.append({
            "len": len(st),
            "g": tot_g, "a": tot_a, "pts": tot_pts,
            "start_date": st[0]["date_iso"] or "",
            "end_date": st[-1]["date_iso"] or "",
            "start_season": st[0]["season_label"],
            "end_season": st[-1]["season_label"],
            "teams": teams,
            "active": (st[-1] is games_chrono[-1]) if games_chrono else False,
            "games": [fmt_game_highlight(x) for x in st],
        })
    out.sort(key=lambda x: (-x["len"], -x["pts"], -(int((x["end_date"] or "0").replace("-", "") or "0"))))
    return out[:6]


def fmt_game_highlight(g: dict) -> dict:
    return {
        "team_slug": g["team_slug"],
        "team_name": g["team_name"],
        "badge_color": g["badge_color"],
        "season_id": g["season_id"],
        "season_label": g["season_label"],
        "game_id": g["game_id"],
        "game_type": g["game_type"],
        "date_iso": g["date_iso"] or "",
        "opponent": g["opponent_name"] or "",
        "score": f"{g['team_score']}-{g['opp_score']}",
        "result": g["result"] or "",
        "rink": g["rink"] or "",
        "g": g["g"], "a": g["a"], "pts": g["pts"], "pim": g["pim"],
    }


def build_splits_bundle(rows: list[dict]) -> dict:
    day_order = {"Monday": 1, "Tuesday": 2, "Wednesday": 3, "Thursday": 4, "Friday": 5, "Saturday": 6, "Sunday": 7}
    bucket_order = {"Afternoon (<6:00 PM)": 1, "Early (6:00–7:45 PM)": 2, "Prime (8:00–9:45 PM)": 3, "Late (10:00 PM+)": 4}

    def group_games(key_fn, sort_key=None) -> list[dict]:
        grouped = defaultdict(list)
        for r in rows:
            k = key_fn(r)
            if k:
                grouped[k].append(r)
        out = [make_player_split(k, v) for k, v in grouped.items()]
        if sort_key:
            out.sort(key=sort_key)
        else:
            out.sort(key=lambda x: (-x["gp"], -x["pts"]))
        return out

    hr_grouped = defaultdict(list)
    hr_order = {}
    for g in rows:
        h24, hlbl = hour_label(g["time_raw"])
        if hlbl:
            hr_grouped[hlbl].append(g)
            hr_order[hlbl] = h24
    by_hour = [make_player_split(k, v) for k, v in hr_grouped.items()]
    by_hour.sort(key=lambda x: hr_order[x["label"]])

    return {
        "games_count": len(rows),
        "by_era": [
            make_player_split("Regular League (4 Teams)", [g for g in rows if g["era"] == "regular"]),
            make_player_split("Beginner League (3 Teams)", [g for g in rows if g["era"] == "beginner"]),
        ],
        "by_league_area": [
            make_player_split("905 Brampton (Mon/Wed/Thu)", [g for g in rows if g["league_area"] == "905"]),
            make_player_split("416 Toronto (Sun)", [g for g in rows if g["league_area"] == "416"]),
        ],
        "by_day": group_games(lambda g: g["day_of_week"], sort_key=lambda x: day_order.get(x["label"], 99)),
        "by_term": group_games(lambda g: "Winter" if g["term"] == "winter" else "Summer", sort_key=lambda x: 0 if x["label"] == "Winter" else 1),
        "by_home_away": [
            make_player_split("Home", [g for g in rows if g["is_home"]]),
            make_player_split("Away", [g for g in rows if not g["is_home"]]),
        ],
        "by_rink": group_games(lambda g: g["rink"]),
        "by_time_slot": group_games(lambda g: time_bucket(g["time_raw"]), sort_key=lambda x: bucket_order.get(x["label"], 99)),
        "by_hour": by_hour,
    }


def build_best_games_bundle(rows: list[dict]) -> dict:
    return {
        "top_points": [fmt_game_highlight(g) for g in sorted(rows, key=lambda x: (-x["pts"], -x["g"], x["date_iso"] or ""))[:15] if g["pts"] > 0],
        "top_goals": [fmt_game_highlight(g) for g in sorted(rows, key=lambda x: (-x["g"], -x["pts"], x["date_iso"] or ""))[:15] if g["g"] > 0],
        "top_assists": [fmt_game_highlight(g) for g in sorted(rows, key=lambda x: (-x["a"], -x["pts"], x["date_iso"] or ""))[:15] if g["a"] > 0],
        "top_pim": [fmt_game_highlight(g) for g in sorted(rows, key=lambda x: (-x["pim"], x["date_iso"] or ""))[:15] if g["pim"] > 0],
        "hat_tricks": [fmt_game_highlight(g) for g in reversed([g for g in rows if g["g"] >= 3])],
        "multi_pt_count": sum(1 for g in rows if g["pts"] >= 2),
        "three_pt_count": sum(1 for g in rows if g["pts"] >= 3),
        "multi_g_count": sum(1 for g in rows if g["g"] >= 2),
        "multi_a_count": sum(1 for g in rows if g["a"] >= 2),
        "hat_tricks_count": sum(1 for g in rows if g["g"] >= 3),
        "point_streaks": compute_personal_streaks(rows, "pts"),
        "goal_streaks": compute_personal_streaks(rows, "g"),
    }


def build_opponents_bundle(rows: list[dict]) -> dict:
    opp_team_buckets = defaultdict(list)
    opp_team_meta = defaultdict(lambda: {"areas": set(), "my_teams": set()})
    for g in rows:
        opp = (g["opponent_name"] or "").strip()
        if not opp:
            continue
        opp_team_buckets[opp].append(g)
        if g["league_area"]:
            opp_team_meta[opp]["areas"].add(g["league_area"])
        opp_team_meta[opp]["my_teams"].add(g["team_name"])

    opp_teams = [
        make_player_split(opp, grp, {
            "areas": sorted(opp_team_meta[opp]["areas"]),
            "my_teams": sorted(opp_team_meta[opp]["my_teams"]),
        })
        for opp, grp in opp_team_buckets.items()
    ]
    opp_teams.sort(key=lambda x: (-x["pts"], -x["g"], -x["gp"], x["label"]))

    opp_goalie_games = defaultdict(list)
    opp_goalie_meta = defaultdict(lambda: {"teams": set(), "areas": set()})
    for g in rows:
        og = (g["opp_goalie"] or "").strip()
        if not og:
            continue
        opp_goalie_games[og].append(g)
        if g["opponent_name"]:
            opp_goalie_meta[og]["teams"].add(g["opponent_name"])
        if g["league_area"]:
            opp_goalie_meta[og]["areas"].add(g["league_area"])

    opp_goalies = [
        make_player_split(og, grp, {
            "opp_teams": sorted(opp_goalie_meta[og]["teams"]),
            "areas": sorted(opp_goalie_meta[og]["areas"]),
        })
        for og, grp in opp_goalie_games.items()
    ]
    opp_goalies.sort(key=lambda x: (-x["g"], -x["pts"], -x["gp"], x["label"]))
    return {"teams": opp_teams, "goalies": opp_goalies}


def main():
    if not CAREER_DB_PATH.exists():
        raise SystemExit(f"Run scripts/build_career_db.py first ({CAREER_DB_PATH} missing).")

    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    conn = sqlite3.connect(CAREER_DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()

    teams_raw = [dict(r) for r in c.execute("SELECT * FROM career_teams").fetchall()]
    team_order = ["blue-devils", "randy-savages", "tar-heels", "peter-griffins", "predators", "ice-dogs", "knights"]
    teams_by_slug = {t["slug"]: t for t in teams_raw}
    teams = [teams_by_slug[s] for s in team_order if s in teams_by_slug]

    seasons = [dict(r) for r in c.execute(
        "SELECT * FROM career_seasons ORDER BY season_id DESC, team_name ASC"
    ).fetchall()]

    teams_per_sid = defaultdict(list)
    for s in seasons:
        teams_per_sid[s["season_id"]].append(s["team_name"])
    for s in seasons:
        s["simultaneous_teams"] = len(teams_per_sid[s["season_id"]])
        s["ppg"] = round(s["pts"] / s["gp"], 2) if s["gp"] else 0.0
        s["po_ppg"] = round(s["po_pts"] / s["po_gp"], 2) if s["po_gp"] else 0.0
        tgp = s["team_gp"] if s.get("team_gp") is not None else ((s.get("team_w") or 0) + (s.get("team_l") or 0) + (s.get("team_t") or 0))
        s["team_gp"] = tgp
        s["att_pct"] = round((s["gp"] / tgp) * 100.0, 1) if tgp else 0.0
        tinfo = teams_by_slug.get(s["team_slug"], {})
        s["dashboard_url"] = tinfo.get("dashboard_url", "")
        s["is_external"] = tinfo.get("is_external", 0)

    games_all = [dict(r) for r in c.execute(
        "SELECT * FROM career_games ORDER BY date_iso ASC, game_id ASC"
    ).fetchall()]
    games_reg = [g for g in games_all if g["game_type"] == "regular"]
    games_po = [g for g in games_all if g["game_type"] == "playoff"]

    goals_all = [dict(r) for r in c.execute(
        "SELECT * FROM career_goals ORDER BY date_iso ASC, game_id ASC, id ASC"
    ).fetchall()]
    penalties_all = [dict(r) for r in c.execute(
        "SELECT * FROM career_penalties ORDER BY date_iso DESC, game_id DESC, id DESC"
    ).fetchall()]

    # --- Overview Totals (Regular Season vs. 2024+ Playoff Box Scores separated!) ---
    def rec_summary(rows: list[dict]) -> dict:
        w = sum(1 for g in rows if g["result"] == "W")
        l = sum(1 for g in rows if g["result"] == "L")
        t = sum(1 for g in rows if g["result"] == "T")
        otl = sum(1 for g in rows if g["result"] == "OTL")
        dec = w + l + t + otl
        return {
            "w": w, "l": l, "t": t, "otl": otl,
            "win_pct": win_pct(w, dec),
            "pts_pct": pct(w, t, otl, dec),
            "boxscore_gp": len(rows),
            "hat_tricks_count": sum(1 for g in rows if g["g"] >= 3),
            "multi_pt_games_count": sum(1 for g in rows if g["pts"] >= 2),
            "three_pt_games_count": sum(1 for g in rows if g["pts"] >= 3),
            "multi_g_games_count": sum(1 for g in rows if g["g"] >= 2),
            "multi_a_games_count": sum(1 for g in rows if g["a"] >= 2),
        }

    reg_gp = sum(s["gp"] for s in seasons)
    reg_team_gp = sum(s["team_gp"] or 0 for s in seasons)
    reg_g = sum(s["g"] for s in seasons)
    reg_a = sum(s["a"] for s in seasons)
    reg_pts = sum(s["pts"] for s in seasons)
    reg_pim = sum(s["pim"] for s in seasons)

    po_gp = sum(s["po_gp"] for s in seasons)
    po_g = sum(s["po_g"] for s in seasons)
    po_a = sum(s["po_a"] for s in seasons)
    po_pts = sum(s["po_pts"] for s in seasons)
    po_pim = sum(s["po_pim"] for s in seasons)

    tot_gp = reg_gp + po_gp
    tot_g = reg_g + po_g
    tot_a = reg_a + po_a
    tot_pts = reg_pts + po_pts
    tot_pim = reg_pim + po_pim

    champs_list = [
        {
            "team_slug": s["team_slug"],
            "team_name": s["team_name"],
            "badge_color": s["badge_color"],
            "season_id": s["season_id"],
            "label": s["label"],
            "division_name": s["division_name"],
            "title": s["playoff_finish"],
            "dashboard_url": s["dashboard_url"],
            "is_external": s["is_external"],
        }
        for s in seasons if s["playoff_finish"] and ("Champs" in s["playoff_finish"] or s["playoff_finish"] == "Champions")
    ]
    finalists_list = [
        {
            "team_slug": s["team_slug"],
            "team_name": s["team_name"],
            "badge_color": s["badge_color"],
            "season_id": s["season_id"],
            "label": s["label"],
            "division_name": s["division_name"],
            "title": s["playoff_finish"],
            "dashboard_url": s["dashboard_url"],
            "is_external": s["is_external"],
        }
        for s in seasons if s["playoff_finish"] and "Finalist" in s["playoff_finish"]
    ]
    first_place_list = [
        {
            "team_slug": s["team_slug"],
            "team_name": s["team_name"],
            "badge_color": s["badge_color"],
            "season_id": s["season_id"],
            "label": s["label"],
            "division_name": s["division_name"],
            "status": s["status"],
            "record": f"{s['team_w']}-{s['team_l']}-{s['team_t']}" if s["team_w"] is not None else "",
            "dashboard_url": s["dashboard_url"],
            "is_external": s["is_external"],
        }
        for s in seasons if s["standing_pos"] == 1 and s["status"] in ("played", "in_progress")
    ]

    first_yr = min(s["year"] for s in seasons) if seasons else 2008
    last_yr = max(s["year"] + (1 if s["term"] == "winter" else 0) for s in seasons) if seasons else 2027

    overview = {
        "regular": {
            "gp": reg_gp, "team_gp": reg_team_gp,
            "att_pct": round((reg_gp / reg_team_gp) * 100.0, 1) if reg_team_gp else 0.0,
            "g": reg_g, "a": reg_a, "pts": reg_pts, "pim": reg_pim,
            "ppg": round(reg_pts / reg_gp, 2) if reg_gp else 0.0,
            "gpg": round(reg_g / reg_gp, 2) if reg_gp else 0.0,
            "apg": round(reg_a / reg_gp, 2) if reg_gp else 0.0,
            **rec_summary(games_reg),
        },
        "playoffs": {
            "gp": po_gp, "g": po_g, "a": po_a, "pts": po_pts, "pim": po_pim,
            "ppg": round(po_pts / po_gp, 2) if po_gp else 0.0,
            "gpg": round(po_g / po_gp, 2) if po_gp else 0.0,
            "apg": round(po_a / po_gp, 2) if po_gp else 0.0,
            **rec_summary(games_po),
        },
        "combined": {
            "gp": tot_gp, "g": tot_g, "a": tot_a, "pts": tot_pts, "pim": tot_pim,
            "ppg": round(tot_pts / tot_gp, 2) if tot_gp else 0.0,
            **rec_summary(games_all),
        },
        "teams_count": len(teams),
        "seasons_count": len(seasons),
        "distinct_terms_count": len(teams_per_sid),
        "years_span": f"Winter {first_yr}-{str(first_yr+1)[-2:]} – Winter {last_yr-1}-{str(last_yr)[-2:]}",
        "years_count": last_yr - first_yr,
        "championships_count": len(champs_list),
        "finalists_count": len(finalists_list),
        "first_place_count": sum(t["first_place_finishes"] for t in teams),
        "untracked_gp_note": "Beginner League teams (Old Knights 2008-09, Brampton Ice Dogs 2009-10, True North Predators 2013-14) each played 7 official league games following 10 unrecorded scrimmage weeks; all 7/7 official games per Beginner team are included. Playoff skater box scores are only available starting Summer 2024 (Blue Devils) and are shown separately from Regular Season totals.",
    }

    # Enrich teams with separated Regular Season vs Playoff Box-Score W-L-T & PPG
    reg_games_by_team = defaultdict(list)
    po_games_by_team = defaultdict(list)
    for g in games_reg:
        reg_games_by_team[g["team_slug"]].append(g)
    for g in games_po:
        po_games_by_team[g["team_slug"]].append(g)

    for t in teams:
        rg = reg_games_by_team[t["slug"]]
        pg = po_games_by_team[t["slug"]]
        r_sum = rec_summary(rg)
        p_sum = rec_summary(pg)
        t_team_gp = sum(s["team_gp"] or 0 for s in seasons if s["team_slug"] == t["slug"])
        t["team_gp"] = t_team_gp
        t["att_pct"] = round((t["gp"] / t_team_gp) * 100.0, 1) if t_team_gp else 0.0
        t["reg_w"] = r_sum["w"]
        t["reg_l"] = r_sum["l"]
        t["reg_t"] = r_sum["t"]
        t["reg_pts_pct"] = r_sum["pts_pct"]
        t["reg_ppg"] = round(t["pts"] / t["gp"], 2) if t["gp"] else 0.0
        t["po_w"] = p_sum["w"]
        t["po_l"] = p_sum["l"]
        t["po_otl"] = p_sum["otl"]
        t["po_pts_pct"] = p_sum["pts_pct"]
        t["po_ppg"] = round(t["po_pts"] / t["po_gp"], 2) if t["po_gp"] else 0.0

    # --- Career Trajectory Chart (Regular Season by default, with PO kept separate) ---
    sids_chrono = sorted(teams_per_sid.keys())
    sid_label_map = {s["season_id"]: s["label"] for s in seasons}
    timeline_chart = []
    for sid in sids_chrono:
        rows = [s for s in seasons if s["season_id"] == sid]
        timeline_chart.append({
            "season_id": sid,
            "label": sid_label_map[sid],
            "short_label": sid_label_map[sid].replace("Summer ", "S").replace("Winter ", "W"),
            "teams_count": len(rows),
            "gp": sum(r["gp"] for r in rows),
            "g": sum(r["g"] for r in rows),
            "a": sum(r["a"] for r in rows),
            "pts": sum(r["pts"] for r in rows),
            "by_team": {r["team_slug"]: r["pts"] for r in rows},
            "gp_by_team": {r["team_slug"]: r["gp"] for r in rows},
        })

    # --- Splits (separated: regular / playoffs / all) ---
    splits = {
        "regular": build_splits_bundle(games_reg),
        "playoffs": build_splits_bundle(games_po),
        "all": build_splits_bundle(games_all),
    }

    # --- Milestones (Regular Season chronological) ---
    milestones = []
    # 2008-09 Old Knights had 3 official assists not itemized per game on the 2008-09 box scores
    knights_pts_offset = max(0, reg_pts - sum(g["pts"] for g in games_reg))
    if knights_pts_offset > 0:
        knights_info = teams_by_slug.get("knights", {})
        milestones.append({
            "milestone": "First Hockey Season & First Points",
            "detail": f"Old Knights (Winter 2008-09) — 7 GP, 0G, {knights_pts_offset}A, {knights_pts_offset} Pts",
            "date_iso": "2009-02-23",
            "team_name": "Old Knights",
            "team_slug": "knights",
            "season_id": "200809",
            "game_id": None,
            "game_type": "R",
            "dashboard_url": knights_info.get("dashboard_url", "beginner/"),
            "is_external": knights_info.get("is_external", 0),
            "badge_color": "#f59e0b",
        })
    cum_gp = cum_g = 0
    cum_pts = knights_pts_offset
    gp_targets = [1, 100, 250, 500, 600]
    pts_targets = [50, 100, 150, 200, 250, 300]
    g_targets = [1, 25, 50]
    hit_gp, hit_pts, hit_g = set(), set(), set()

    for gm in games_reg:
        prev_gp, prev_g, prev_pts = cum_gp, cum_g, cum_pts
        cum_gp += 1
        cum_g += gm["g"]
        cum_pts += gm["pts"]
        gt_code = "P" if gm["game_type"] == "playoff" else "R"
        for tg in gp_targets:
            if prev_gp < tg <= cum_gp and tg not in hit_gp:
                hit_gp.add(tg)
                milestones.append({
                    "milestone": "First Box-Score Game" if tg == 1 else f"Regular Season Game #{tg}",
                    "detail": f"{gm['team_name']} vs {gm['opponent_name']} ({gm['team_score']}-{gm['opp_score']} {gm['result']})",
                    "date_iso": gm["date_iso"] or "",
                    "team_name": gm["team_name"],
                    "team_slug": gm["team_slug"],
                    "season_id": gm["season_id"],
                    "game_id": gm["game_id"],
                    "game_type": gt_code,
                    "badge_color": gm["badge_color"],
                })
        for tg in g_targets:
            if prev_g < tg <= cum_g and tg not in hit_g:
                hit_g.add(tg)
                milestones.append({
                    "milestone": "First Career Goal" if tg == 1 else f"Regular Season Goal #{tg}",
                    "detail": f"{gm['team_name']} vs {gm['opponent_name']} ({gm['g']}G {gm['a']}A in {gm['team_score']}-{gm['opp_score']} {gm['result']})",
                    "date_iso": gm["date_iso"] or "",
                    "team_name": gm["team_name"],
                    "team_slug": gm["team_slug"],
                    "season_id": gm["season_id"],
                    "game_id": gm["game_id"],
                    "game_type": gt_code,
                    "badge_color": gm["badge_color"],
                })
        for tp in pts_targets:
            if prev_pts < tp <= cum_pts and tp not in hit_pts:
                hit_pts.add(tp)
                milestones.append({
                    "milestone": f"Regular Season Point #{tp}",
                    "detail": f"{gm['team_name']} vs {gm['opponent_name']} ({gm['g']}G {gm['a']}A in {gm['team_score']}-{gm['opp_score']} {gm['result']})",
                    "date_iso": gm["date_iso"] or "",
                    "team_name": gm["team_name"],
                    "team_slug": gm["team_slug"],
                    "season_id": gm["season_id"],
                    "game_id": gm["game_id"],
                    "game_type": gt_code,
                    "badge_color": gm["badge_color"],
                })
    milestones.sort(key=lambda x: x["date_iso"] or "")

    best_games = {
        "regular": build_best_games_bundle(games_reg),
        "playoffs": build_best_games_bundle(games_po),
        "all": build_best_games_bundle(games_all),
        "milestones": milestones,
    }

    # --- Teammates & Chemistry ---
    mate_teams_map = defaultdict(list)
    for r in c.execute(
        "SELECT teammate_name, team_slug, team_name, games_together FROM career_teammate_teams ORDER BY games_together DESC"
    ).fetchall():
        mate_teams_map[r["teammate_name"]].append({
            "slug": r["team_slug"],
            "name": r["team_name"],
            "gp": r["games_together"],
            "color": teams_by_slug.get(r["team_slug"], {}).get("badge_color", "#38bdf8"),
        })

    chem_teams_map = defaultdict(list)
    for r in c.execute(
        "SELECT teammate_name, team_slug, team_name, total, lowell_scored, mate_scored FROM career_chemistry ORDER BY total DESC"
    ).fetchall():
        chem_teams_map[r["teammate_name"]].append({
            "slug": r["team_slug"],
            "name": r["team_name"],
            "total": r["total"],
            "lowell_scored": r["lowell_scored"],
            "mate_scored": r["mate_scored"],
        })

    teammates = []
    for r in c.execute(
        "SELECT * FROM career_teammates ORDER BY reg_games DESC, games_together DESC, teammate_name ASC"
    ).fetchall():
        d = dict(r)
        d["teams"] = json.loads(d.pop("teams_json"))
        d["team_breakdown"] = mate_teams_map[d["teammate_name"]]
        d["chem_breakdown"] = chem_teams_map[d["teammate_name"]]
        teammates.append(d)

    multi_team_mates = [m for m in teammates if m["teams_count"] >= 2]
    chemistry_leaders = sorted(
        [m for m in teammates if m["chem_total"] > 0],
        key=lambda x: (-x["chem_total"], -x["reg_games"], x["teammate_name"])
    )

    # --- Opponents & Goalies (separated: regular / playoffs / all) ---
    opponents = {
        "regular": build_opponents_bundle(games_reg),
        "playoffs": build_opponents_bundle(games_po),
        "all": build_opponents_bundle(games_all),
    }

    # --- Complete Career Logs ---
    game_log = [{
        "ts": g["team_slug"],
        "tn": g["team_name"],
        "bc": g["badge_color"],
        "sid": g["season_id"],
        "sl": g["season_label"],
        "gid": g["game_id"],
        "gt": "P" if g["game_type"] == "playoff" else "R",
        "d": g["date_iso"] or "",
        "tm": g["time_raw"] or "",
        "rk": g["rink"] or "",
        "ha": "H" if g["is_home"] else "A",
        "opp": g["opponent_name"] or "",
        "sc": f"{g['team_score']}-{g['opp_score']}",
        "res": g["result"] or "",
        "og": g["opp_goalie"] or "",
        "g": g["g"], "a": g["a"], "p": g["pts"], "pim": g["pim"],
    } for g in reversed(games_all)]

    # Number regular season goals and playoff goals separately so # aligns with Regular Season G total
    reg_goal_idx = 0
    po_goal_idx = 0
    goal_log = []
    for gl in goals_all:
        is_po = (gl["game_type"] == "playoff")
        if is_po:
            po_goal_idx += 1
            num_lbl = f"PO#{po_goal_idx}"
        else:
            reg_goal_idx += 1
            num_lbl = f"#{reg_goal_idx}"
        g_entry = {
            "n": num_lbl,
            "ts": gl["team_slug"],
            "tn": gl["team_name"],
            "bc": gl["badge_color"],
            "sid": gl["season_id"],
            "sl": gl["season_label"],
            "gid": gl["game_id"],
            "gt": "P" if is_po else "R",
            "d": gl["date_iso"] or "",
            "opp": gl["opponent_name"] or "",
            "og": gl["opp_goalie"] or "",
            "sc": f"{gl['team_score']}-{gl['opp_score']}",
            "res": gl["result"] or "",
            "rk": gl["rink"] or "",
            "per": gl["period"] or "",
            "tm": gl["time_remaining"] or "",
            "a1": gl["assist1_name"] or "",
            "a2": gl["assist2_name"] or "",
        }
        if gl.get("is_gwg"):
            g_entry["gwg"] = 1
        goal_log.append(g_entry)
    goal_log.reverse()

    penalty_log = [{
        "ts": pn["team_slug"],
        "tn": pn["team_name"],
        "bc": pn["badge_color"],
        "sid": pn["season_id"],
        "sl": pn["season_label"],
        "gid": pn["game_id"],
        "gt": "P" if pn["game_type"] == "playoff" else "R",
        "d": pn["date_iso"] or "",
        "opp": pn["opponent_name"] or "",
        "sc": f"{pn['team_score']}-{pn['opp_score']}",
        "res": pn["result"] or "",
        "per": pn["period"] or "",
        "tm": pn["time_remaining"] or "",
        "pim": pn["pim"],
        "inf": pn["infraction"] or "",
    } for pn in penalties_all]

    # --- Head-to-Head: Lowell Selorio vs. Beverly Tang ---
    vs_beverly_games = []
    rs_db_path = ROOT_DIR / "data" / "teams" / "randy-savages" / "randy-savages.sqlite"
    if rs_db_path.exists():
        rs_conn = sqlite3.connect(rs_db_path)
        rs_conn.row_factory = sqlite3.Row
        rs_seasons_map = {r["season_id"]: r["label"] for r in rs_conn.execute("SELECT season_id, label FROM seasons").fetchall()}
        for r in rs_conn.execute("""
            SELECT b.season_id, b.game_id, b.game_type, b.date_iso,
                   b.team_name AS bev_team, b.jersey AS bev_jersey,
                   b.g AS bev_g, b.a AS bev_a, b.pts AS bev_pts, b.pim AS bev_pim,
                   l.jersey AS lowell_jersey,
                   l.g AS lowell_g, l.a AS lowell_a, l.pts AS lowell_pts, l.pim AS lowell_pim,
                   g.time_raw, g.rink, g.is_blue_devils_home, g.bd_score, g.opp_score, g.result,
                   g.bd_goalie, g.home_goalie, g.away_goalie
            FROM game_player_stats b
            JOIN game_player_stats l
              ON l.season_id = b.season_id AND l.game_id = b.game_id AND l.game_type = b.game_type
             AND l.is_blue_devils = 1 AND lower(l.player_name) = 'lowell selorio'
            JOIN games g
              ON g.season_id = b.season_id AND g.game_id = b.game_id AND g.game_type = b.game_type
            WHERE b.is_blue_devils = 0 AND lower(b.player_name) = 'beverly tang'
            ORDER BY b.date_iso DESC, b.game_id DESC
        """).fetchall():
            is_h = bool(r["is_blue_devils_home"])
            vs_beverly_games.append({
                "ts": "randy-savages",
                "tn": "The Randy Savages",
                "bc": "#9333ea",
                "sid": r["season_id"],
                "sl": rs_seasons_map.get(r["season_id"], r["season_id"]),
                "gid": r["game_id"],
                "gt": "P" if r["game_type"] == "playoff" else "R",
                "d": r["date_iso"] or "",
                "tm": r["time_raw"] or "",
                "rk": r["rink"] or "",
                "ha": "H" if is_h else "A",
                "opp": r["bev_team"] or "",
                "sc": f"{r['bd_score']}-{r['opp_score']}",
                "res": r["result"] or "",
                "bd_score": r["bd_score"] or 0,
                "opp_score": r["opp_score"] or 0,
                "og": (r["away_goalie"] if is_h else r["home_goalie"]) or "",
                "lowell": {
                    "jersey": r["lowell_jersey"] or "9",
                    "g": r["lowell_g"] or 0,
                    "a": r["lowell_a"] or 0,
                    "pts": r["lowell_pts"] or 0,
                    "pim": r["lowell_pim"] or 0,
                },
                "beverly": {
                    "team": r["bev_team"] or "",
                    "jersey": r["bev_jersey"] or "",
                    "g": r["bev_g"] or 0,
                    "a": r["bev_a"] or 0,
                    "pts": r["bev_pts"] or 0,
                    "pim": r["bev_pim"] or 0,
                },
            })
        rs_conn.close()

    bv_gp = len(vs_beverly_games)
    bv_lw = sum(1 for x in vs_beverly_games if x["res"] == "W")
    bv_ll = sum(1 for x in vs_beverly_games if x["res"] == "L")
    bv_lt = sum(1 for x in vs_beverly_games if x["res"] == "T")
    bv_lg = sum(x["lowell"]["g"] for x in vs_beverly_games)
    bv_la = sum(x["lowell"]["a"] for x in vs_beverly_games)
    bv_lp = sum(x["lowell"]["pts"] for x in vs_beverly_games)
    bv_lpim = sum(x["lowell"]["pim"] for x in vs_beverly_games)
    bv_bg = sum(x["beverly"]["g"] for x in vs_beverly_games)
    bv_ba = sum(x["beverly"]["a"] for x in vs_beverly_games)
    bv_bp = sum(x["beverly"]["pts"] for x in vs_beverly_games)
    bv_bpim = sum(x["beverly"]["pim"] for x in vs_beverly_games)

    bv_by_team_map = defaultdict(list)
    for x in vs_beverly_games:
        bv_by_team_map[x["beverly"]["team"]].append(x)
    bv_by_team = []
    for btm, grp in bv_by_team_map.items():
        ggp = len(grp)
        gw = sum(1 for x in grp if x["res"] == "W")
        gl = sum(1 for x in grp if x["res"] == "L")
        gt = sum(1 for x in grp if x["res"] == "T")
        bv_by_team.append({
            "team": btm,
            "gp": ggp,
            "lowell_rec": f"{gw}-{gl}-{gt}",
            "bev_rec": f"{gl}-{gw}-{gt}",
            "lowell_g": sum(x["lowell"]["g"] for x in grp),
            "lowell_a": sum(x["lowell"]["a"] for x in grp),
            "lowell_pts": sum(x["lowell"]["pts"] for x in grp),
            "bev_g": sum(x["beverly"]["g"] for x in grp),
            "bev_a": sum(x["beverly"]["a"] for x in grp),
            "bev_pts": sum(x["beverly"]["pts"] for x in grp),
            "seasons": sorted({x["sl"] for x in grp}),
        })
    bv_by_team.sort(key=lambda x: (-x["gp"], x["team"]))

    vs_beverly = {
        "gp": bv_gp,
        "first_date": vs_beverly_games[-1]["d"] if vs_beverly_games else "",
        "last_date": vs_beverly_games[0]["d"] if vs_beverly_games else "",
        "lowell": {
            "team": "The Randy Savages",
            "w": bv_lw, "l": bv_ll, "t": bv_lt,
            "pts_pct": pct(bv_lw, bv_lt, 0, bv_gp),
            "gf": sum(x["bd_score"] for x in vs_beverly_games),
            "ga": sum(x["opp_score"] for x in vs_beverly_games),
            "g": bv_lg, "a": bv_la, "pts": bv_lp, "pim": bv_lpim,
            "ppg": round(bv_lp / bv_gp, 2) if bv_gp else 0.0,
        },
        "beverly": {
            "teams": [x["team"] for x in bv_by_team],
            "w": bv_ll, "l": bv_lw, "t": bv_lt,
            "pts_pct": pct(bv_ll, bv_lt, 0, bv_gp),
            "gf": sum(x["opp_score"] for x in vs_beverly_games),
            "ga": sum(x["bd_score"] for x in vs_beverly_games),
            "g": bv_bg, "a": bv_ba, "pts": bv_bp, "pim": bv_bpim,
            "ppg": round(bv_bp / bv_gp, 2) if bv_gp else 0.0,
        },
        "by_team": bv_by_team,
        "games": vs_beverly_games,
    }

    payload = {
        "player_name": cfg["player_name"],
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "overview": overview,
        "banners": {
            "championships": champs_list,
            "finalists": finalists_list,
            "first_place_regular": first_place_list,
        },
        "teams": teams,
        "seasons": seasons,
        "timeline_chart": timeline_chart,
        "splits": splits,
        "best_games": best_games,
        "teammates": teammates,
        "multi_team_teammates": multi_team_mates,
        "chemistry": chemistry_leaders[:40],
        "opponents": opponents,
        "vs_beverly": vs_beverly,
        "logs": {
            "games": game_log,
            "goals": goal_log,
            "penalties": penalty_log,
        },
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    conn.close()

    kb = OUT_PATH.stat().st_size / 1024
    print(f"Exported {OUT_PATH} ({kb:.1f} KB)")
    print(f"  Regular Season : {reg_gp} GP, {reg_g}G, {reg_a}A, {reg_pts} Pts, {reg_pim} PIM | {overview['regular']['w']}-{overview['regular']['l']}-{overview['regular']['t']}")
    print(f"  Playoffs (24+) : {po_gp} GP, {po_g}G, {po_a}A, {po_pts} Pts, {po_pim} PIM | {overview['playoffs']['w']}-{overview['playoffs']['l']}-{overview['playoffs']['otl']}")


if __name__ == "__main__":
    main()
