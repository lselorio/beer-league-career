#!/usr/bin/env python3
"""
Scrapes, parses, and exports Beverly Tang's complete True North Hockey career
(season timeline, W-L-T records, playoff finishes, game log, goal log,
penalty log, and compact official box scores) without building full team sites.

Outputs:
  data/beverly/seasons/<season_id>_<team_id>/raw_html/...
  docs/data/beverly_career.json
  docs/data/beverly_boxscores.json

Usage:
  python3 scripts/build_beverly_career.py --workers 8
  python3 scripts/build_beverly_career.py --parse-only
"""

import argparse
import concurrent.futures
import datetime as dt
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path
from urllib.parse import urljoin

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))

from scrape_historical_team import (
    ASP_BASE,
    RAW_INDEX_DIR,
    _compute_result,
    _norm_jersey,
    build_team_matcher,
    classify_playoff_url,
    extract_team_from_stats_html,
    fetch_url,
    make_session,
    parse_gamesheet_html,
    parse_playoff_page,
    parse_team_page,
    season_slug,
)
from export_team_dashboard import determine_playoff_finish, pct, win_pct

BEV_DIR = ROOT_DIR / "data" / "beverly"
DOCS_DATA_DIR = ROOT_DIR / "docs" / "data"

BEV_SEASONS = [
    {"season_id": "201409", "team_id": 17286, "team_name": "True North Maple Leafs", "badge_color": "#2563eb", "era": "beginner"},
    {"season_id": "201409", "team_id": 17230, "team_name": "Snowbirds", "badge_color": "#38bdf8", "era": "regular"},
    {"season_id": "201505", "team_id": 17548, "team_name": "Puck Norris", "badge_color": "#f97316", "era": "regular"},
    {"season_id": "201509", "team_id": 17995, "team_name": "Puck Norris", "badge_color": "#f97316", "era": "regular"},
    {"season_id": "201605", "team_id": 18213, "team_name": "Teemu's Salami", "badge_color": "#ec4899", "era": "regular"},
    {"season_id": "201609", "team_id": 18640, "team_name": "Teemu's Salami", "badge_color": "#ec4899", "era": "regular"},
    {"season_id": "201705", "team_id": 18907, "team_name": "Bobcats", "badge_color": "#eab308", "era": "regular"},
    {"season_id": "201709", "team_id": 19246, "team_name": "Bobcats", "badge_color": "#eab308", "era": "regular"},
]


def is_beverly(name: str | None) -> bool:
    if not name:
        return False
    low = re.sub(r"\s+", " ", name).strip().lower()
    low = re.sub(r"\s*\(sub\)\s*$", "", low).strip()
    return low in ("beverly tang", "bev tang", "beverley tang")


def is_lowell(name: str | None) -> bool:
    if not name:
        return False
    low = re.sub(r"\s+", " ", name).strip().lower()
    low = re.sub(r"\s*\(sub\)\s*$", "", low).strip()
    return low == "lowell selorio"


def fetch_all(force: bool = False, workers: int = 8) -> list[dict]:
    seasons_dir = BEV_DIR / "seasons"
    seasons_dir.mkdir(parents=True, exist_ok=True)
    RAW_INDEX_DIR.mkdir(parents=True, exist_ok=True)
    session = make_session()
    manifest = []

    print("=== Fetching Beverly Tang's 8 team-seasons ===")
    for entry_cfg in BEV_SEASONS:
        sid = entry_cfg["season_id"]
        tid = entry_cfg["team_id"]
        dir_name, label, year, term = season_slug(sid)
        s_key = f"{sid}_{tid}"
        sdir = seasons_dir / s_key
        raw_dir = sdir / "raw_html"
        raw_dir.mkdir(parents=True, exist_ok=True)

        stats_url = f"{ASP_BASE}Stats.aspx?season_id={sid}&stats_id=1"
        stats_dest = RAW_INDEX_DIR / f"stats_1_{sid}.html"
        fetch_url(session, stats_url, stats_dest, force=force)
        html = stats_dest.read_text(encoding="utf-8")

        dummy_cfg = {"slug": f"bev-{tid}", "display_name": entry_cfg["team_name"], "match_patterns": [], "day_of_week": "Sunday"}
        info = extract_team_from_stats_html(html, sid, dummy_cfg, pinned_team_id=tid)
        if not info:
            raise RuntimeError(f"Could not find team_id={tid} in stats_1_{sid}.html")

        f1, _ = fetch_url(session, info["team_url"], raw_dir / "team.html", force=force)
        if f1:
            time.sleep(0.06)
        if info.get("playoff_url"):
            f2, _ = fetch_url(session, info["playoff_url"], raw_dir / "playoff.html", force=force)
            if f2:
                time.sleep(0.06)

        playoff_type = classify_playoff_url(info.get("playoff_url"))
        m = {
            **entry_cfg,
            "s_key": s_key,
            "label": label,
            "year": year,
            "term": term,
            "division_id": info.get("division_id"),
            "division_name": info.get("division_name") or "",
            "team_url": info["team_url"],
            "playoff_url": info.get("playoff_url"),
            "playoff_type": playoff_type,
        }
        manifest.append(m)
        print(f"  [{sid}] {entry_cfg['team_name']:24s} (team_id={tid}, div={m['division_name']}, playoff={playoff_type})")

    (BEV_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    # Gather all gamesheet jobs across the 8 team-seasons
    jobs = []
    for m in manifest:
        sid = m["season_id"]
        tid = m["team_id"]
        raw_dir = seasons_dir / m["s_key"] / "raw_html"
        gs_dir = raw_dir / "gamesheets"
        gs_dir.mkdir(parents=True, exist_ok=True)
        dummy_cfg = {"slug": f"bev-{tid}", "display_name": m["team_name"], "match_patterns": []}
        is_target = build_team_matcher(dummy_cfg, tid, m["team_name"])
        team_data = parse_team_page((raw_dir / "team.html").read_text(encoding="utf-8"), sid, tid, is_target)
        for sched in team_data["schedule"]:
            gid = sched.get("game_id")
            if not gid:
                continue
            dest = gs_dir / f"{gid}.html"
            if dest.exists() and dest.stat().st_size > 200 and not force:
                continue
            url = f"{ASP_BASE}tnhcGameSheetPrint.aspx?gameid={gid}"
            jobs.append((url, dest))

    print(f"=== Fetching {len(jobs)} gamesheets (workers={workers}) ===")
    if jobs:
        def _dl(job):
            url, dest = job
            s = make_session()
            fetch_url(s, url, dest, force=force)
            return dest.name

        done = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            for _ in ex.map(_dl, jobs):
                done += 1
                if done % 25 == 0 or done == len(jobs):
                    print(f"  Downloaded {done}/{len(jobs)} gamesheets...")

    return manifest


def build_and_export():
    manifest_path = BEV_DIR / "manifest.json"
    if not manifest_path.exists():
        raise SystemExit("Run without --parse-only first to fetch HTML.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    seasons_dir = BEV_DIR / "seasons"

    seasons_out = []
    game_logs = []
    goal_logs = []
    penalty_logs = []
    boxscores = {}

    championships = []
    finalists = []
    first_place_regular = []

    print("\n=== Parsing Beverly Tang's 8 team-seasons ===")
    for m in manifest:
        sid = m["season_id"]
        tid = m["team_id"]
        tname = m["team_name"]
        bcolor = m["badge_color"]
        raw_dir = seasons_dir / m["s_key"] / "raw_html"

        dummy_cfg = {"slug": f"bev-{tid}", "display_name": tname, "match_patterns": []}
        is_target = build_team_matcher(dummy_cfg, tid, tname)
        team_data = parse_team_page((raw_dir / "team.html").read_text(encoding="utf-8"), sid, tid, is_target)
        po_data = parse_playoff_page(raw_dir / "playoff.html", m.get("playoff_type"), sid, is_target)

        # Official Team.aspx stats for Beverly
        off_bev = next((p for p in team_data["skaters"] if is_beverly(p.get("player_name"))), None)
        team_st = next((r for r in team_data["standings"] if r.get("is_blue_devils")), None)
        po_rec = po_data["blue_devils_record"]
        season_row_for_finish = {"season_id": sid, "status": "played", "playoff_format": po_data["format"]}
        po_finish = determine_playoff_finish(season_row_for_finish, po_data["games"])

        season_jmap = {_norm_jersey(p["jersey"]): p["player_name"] for p in team_data["skaters"] if p.get("jersey")}

        s_gp = s_g = s_a = s_pts = s_pim = 0
        s_w = s_l = s_t = 0
        s_gf = s_ga = 0
        s_jerseys = set()

        for sched in team_data["schedule"]:
            gid = sched.get("game_id")
            if not gid:
                continue
            gs_path = raw_dir / "gamesheets" / f"{gid}.html"
            if not gs_path.exists():
                continue

            is_home = is_target(sched["home_team_id"], sched["home_team"])
            gs = parse_gamesheet_html(
                gs_path.read_text(encoding="utf-8"),
                gid,
                fallback_home_jmap=season_jmap if is_home else None,
                fallback_away_jmap=season_jmap if not is_home else None,
            )

            our_roster = gs["home_roster"] if is_home else gs["away_roster"]
            opp_roster = gs["away_roster"] if is_home else gs["home_roster"]
            bev_row = next((p for p in our_roster if is_beverly(p.get("player_name"))), None)
            if not bev_row:
                continue

            home_score = gs["home_score"] if gs["home_score"] is not None else sched["home_score"]
            away_score = gs["away_score"] if gs["away_score"] is not None else sched["away_score"]
            if home_score is None or away_score is None:
                continue

            home_team = sched["home_team"] or gs["home_team"] or ""
            away_team = sched["away_team"] or gs["away_team"] or ""
            opp_name = away_team if is_home else home_team
            team_score = home_score if is_home else away_score
            opp_score = away_score if is_home else home_score
            res = _compute_result(team_score, opp_score)
            date_iso = gs["date_iso"] or sched["date_iso"] or ""
            time_raw = gs["time_raw"] or sched["time_raw"] or ""
            rink = gs["rink"] or sched["rink"] or ""
            opp_goalie = (gs["away_goalie"] if is_home else gs["home_goalie"]) or ""
            vs_lowell_flag = any(is_lowell(p.get("player_name")) for p in opp_roster)

            g_cnt = int(bev_row.get("g") or 0)
            a_cnt = int(bev_row.get("a") or 0)
            p_cnt = int(bev_row.get("pts") or 0)
            pim_cnt = int(bev_row.get("pim") or 0)
            jersey = str(bev_row.get("jersey") or (off_bev.get("jersey") if off_bev else "") or "").strip()
            if jersey:
                s_jerseys.add(jersey)

            s_gp += 1
            s_g += g_cnt
            s_a += a_cnt
            s_pts += p_cnt
            s_pim += pim_cnt
            s_gf += team_score
            s_ga += opp_score
            if res == "W":
                s_w += 1
            elif res == "L":
                s_l += 1
            elif res == "T":
                s_t += 1

            bs_key = f"{sid}:{tid}:{gid}"
            game_logs.append({
                "key": bs_key,
                "sid": sid,
                "sl": m["label"],
                "tid": tid,
                "tn": tname,
                "bc": bcolor,
                "gid": gid,
                "d": date_iso,
                "tm": time_raw,
                "rk": rink,
                "ha": "H" if is_home else "A",
                "opp": opp_name,
                "sc": f"{team_score}-{opp_score}",
                "ts": team_score,
                "os": opp_score,
                "res": res,
                "og": opp_goalie,
                "j": jersey,
                "g": g_cnt,
                "a": a_cnt,
                "p": p_cnt,
                "pim": pim_cnt,
                "vs_lowell": vs_lowell_flag,
            })

            # Beverly's goals in this game
            our_scoring = gs["home_scoring"] if is_home else gs["away_scoring"]
            for ev in our_scoring:
                if is_beverly(ev.get("scorer_name")):
                    goal_logs.append({
                        "key": bs_key,
                        "sid": sid,
                        "sl": m["label"],
                        "tid": tid,
                        "tn": tname,
                        "bc": bcolor,
                        "gid": gid,
                        "d": date_iso,
                        "opp": opp_name,
                        "per": str(ev.get("period") or ""),
                        "tm": ev.get("time_remaining") or "",
                        "a1": ev.get("assist1_name") or "",
                        "a2": ev.get("assist2_name") or "",
                        "sc": f"{team_score}-{opp_score}",
                        "res": res,
                        "vs_lowell": vs_lowell_flag,
                    })

            # Beverly's penalties in this game
            our_pens = gs["home_penalties"] if is_home else gs["away_penalties"]
            for pn in our_pens:
                if is_beverly(pn.get("player_name")):
                    penalty_logs.append({
                        "key": bs_key,
                        "sid": sid,
                        "sl": m["label"],
                        "tid": tid,
                        "tn": tname,
                        "bc": bcolor,
                        "gid": gid,
                        "d": date_iso,
                        "opp": opp_name,
                        "per": str(pn.get("period") or ""),
                        "tm": pn.get("time_remaining") or "",
                        "inf": pn.get("infraction") or "",
                        "pim": int(pn.get("pim") or 0),
                        "sc": f"{team_score}-{opp_score}",
                        "res": res,
                        "vs_lowell": vs_lowell_flag,
                    })

            # Compact box score entry for modal viewing
            boxscores[bs_key] = {
                "game_id": gid,
                "season_id": sid,
                "season_label": m["label"],
                "date_iso": date_iso,
                "time_raw": time_raw,
                "rink": rink,
                "home_team": home_team,
                "away_team": away_team,
                "home_score": home_score,
                "away_score": away_score,
                "is_bev_home": is_home,
                "bev_team": tname,
                "home_goalie": gs["home_goalie"],
                "away_goalie": gs["away_goalie"],
                "home_roster": [
                    {"jersey": p["jersey"], "player_name": p["player_name"], "g": p["g"], "a": p["a"], "pts": p["pts"], "pim": p["pim"]}
                    for p in gs["home_roster"]
                ],
                "away_roster": [
                    {"jersey": p["jersey"], "player_name": p["player_name"], "g": p["g"], "a": p["a"], "pts": p["pts"], "pim": p["pim"]}
                    for p in gs["away_roster"]
                ],
                "home_scoring": gs["home_scoring"],
                "away_scoring": gs["away_scoring"],
                "home_penalties": gs["home_penalties"],
                "away_penalties": gs["away_penalties"],
            }

        off_str = f"off=({off_bev['gp']}GP {off_bev['g']}G {off_bev['a']}A {off_bev['pts']}P {off_bev['pim']}PIM)" if off_bev else "off=N/A"
        print(
            f"  [{sid}] {tname:24s} | bs=({s_gp}GP {s_g}G {s_a}A {s_pts}P {s_pim}PIM) vs {off_str} | "
            f"Bev W-L-T={s_w}-{s_l}-{s_t} | Team={team_st['w']}-{team_st['l']}-{team_st['t']} (#{team_st['pos']}/{len(team_data['standings'])}) | PO: {po_finish}"
        )

        # Trophy / banner tracking
        banner_item = {
            "season_id": sid,
            "label": m["label"],
            "team_name": tname,
            "badge_color": bcolor,
            "division_name": m["division_name"],
            "title": po_finish,
            "record": f"{team_st['w']}-{team_st['l']}-{team_st['t']}" if team_st else "",
        }
        if "Champ" in po_finish:
            championships.append(banner_item)
        elif "Finalist" in po_finish:
            finalists.append(banner_item)
        if team_st and team_st.get("pos") == 1:
            first_place_regular.append({**banner_item, "title": "1st Regular Season"})

        jersey_lbl = sorted(s_jerseys)[0] if s_jerseys else (str(off_bev["jersey"]) if off_bev and off_bev.get("jersey") else "")
        seasons_out.append({
            "season_id": sid,
            "label": m["label"],
            "team_id": tid,
            "team_name": tname,
            "badge_color": bcolor,
            "era": m["era"],
            "division_name": m["division_name"],
            "jersey": jersey_lbl,
            "gp": s_gp,
            "g": s_g,
            "a": s_a,
            "pts": s_pts,
            "ppg": round(s_pts / s_gp, 2) if s_gp else 0.0,
            "pim": s_pim,
            "w": s_w,
            "l": s_l,
            "t": s_t,
            "pts_pct": pct(s_w, s_t, 0, s_gp),
            "win_pct": win_pct(s_w, s_gp),
            "gf": s_gf,
            "ga": s_ga,
            "team_w": team_st["w"] if team_st else None,
            "team_l": team_st["l"] if team_st else None,
            "team_t": team_st["t"] if team_st else None,
            "standing_pos": team_st["pos"] if team_st else None,
            "division_teams": len(team_data["standings"]) if team_data["standings"] else 0,
            "po_w": po_rec["w"],
            "po_l": po_rec["l"],
            "po_t": po_rec["t"],
            "po_otl": po_rec["otl"],
            "playoff_finish": po_finish,
            "playoff_games": [
                {
                    "stage": pg.get("bracket_or_stage") or "",
                    "date": pg.get("date_raw") or "",
                    "home": pg.get("home_team") or "",
                    "away": pg.get("away_team") or "",
                    "home_score": pg.get("home_score"),
                    "away_score": pg.get("away_score"),
                    "is_ot": bool(pg.get("is_ot")),
                    "res": pg.get("bd_result") or "",
                }
                for pg in po_data["blue_devils_games"]
            ],
        })

    # Sort logs chronologically for numbering, then descending for display
    game_logs.sort(key=lambda x: (x["d"], x["gid"]))
    goal_logs.sort(key=lambda x: (x["d"], x["gid"], x["per"]))
    for idx, gl in enumerate(goal_logs, 1):
        gl["n"] = f"#{idx}"
    penalty_logs.sort(key=lambda x: (x["d"], x["gid"], x["per"]))

    first_date = game_logs[0]["d"] if game_logs else ""
    last_date = game_logs[-1]["d"] if game_logs else ""
    game_logs_desc = list(reversed(game_logs))
    goal_logs_desc = list(reversed(goal_logs))
    penalty_logs_desc = list(reversed(penalty_logs))

    # Group team summary
    by_team_map = defaultdict(list)
    for s in seasons_out:
        by_team_map[s["team_name"]].append(s)

    teams_summary = []
    for tname, grp in by_team_map.items():
        gp = sum(x["gp"] for x in grp)
        g = sum(x["g"] for x in grp)
        a = sum(x["a"] for x in grp)
        pts = sum(x["pts"] for x in grp)
        pim = sum(x["pim"] for x in grp)
        w = sum(x["w"] for x in grp)
        l = sum(x["l"] for x in grp)
        t = sum(x["t"] for x in grp)
        teams_summary.append({
            "team_name": tname,
            "badge_color": grp[0]["badge_color"],
            "era": grp[0]["era"],
            "seasons_count": len(grp),
            "seasons": [x["label"] for x in grp],
            "jerseys": sorted({x["jersey"] for x in grp if x["jersey"]}),
            "gp": gp,
            "g": g,
            "a": a,
            "pts": pts,
            "ppg": round(pts / gp, 2) if gp else 0.0,
            "pim": pim,
            "w": w,
            "l": l,
            "t": t,
            "pts_pct": pct(w, t, 0, gp),
            "win_pct": win_pct(w, gp),
            "championships": sum(1 for x in grp if "Champ" in (x["playoff_finish"] or "")),
            "finalists": sum(1 for x in grp if "Finalist" in (x["playoff_finish"] or "")),
            "finishes": [f"{x['label']}: {x['playoff_finish']}" for x in grp],
        })
    teams_summary.sort(key=lambda x: (-x["gp"], x["team_name"]))

    tot_gp = len(game_logs)
    tot_g = sum(x["g"] for x in game_logs)
    tot_a = sum(x["a"] for x in game_logs)
    tot_pts = sum(x["p"] for x in game_logs)
    tot_pim = sum(x["pim"] for x in game_logs)
    tot_w = sum(1 for x in game_logs if x["res"] == "W")
    tot_l = sum(1 for x in game_logs if x["res"] == "L")
    tot_t = sum(1 for x in game_logs if x["res"] == "T")
    tot_gf = sum(x["ts"] for x in game_logs)
    tot_ga = sum(x["os"] for x in game_logs)
    distinct_sids = sorted({s["season_id"] for s in seasons_out})

    # Order seasons newest-first for display
    seasons_out.sort(key=lambda x: (x["season_id"], x["team_name"]), reverse=True)

    career_payload = {
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "player": {
            "name": "Beverly Tang",
            "jerseys": sorted({s["jersey"] for s in seasons_out if s["jersey"]}),
            "league": "True North Hockey • Sunday 416",
            "span": "Winter 2014-15 – Winter 2017-18",
            "first_date": first_date,
            "last_date": last_date,
        },
        "overview": {
            "gp": tot_gp,
            "g": tot_g,
            "a": tot_a,
            "pts": tot_pts,
            "ppg": round(tot_pts / tot_gp, 2) if tot_gp else 0.0,
            "pim": tot_pim,
            "w": tot_w,
            "l": tot_l,
            "t": tot_t,
            "pts_pct": pct(tot_w, tot_t, 0, tot_gp),
            "win_pct": win_pct(tot_w, tot_gp),
            "gf": tot_gf,
            "ga": tot_ga,
            "team_seasons_count": len(seasons_out),
            "distinct_seasons_count": len(distinct_sids),
            "teams_count": len(teams_summary),
            "championships_count": len(championships),
            "finalists_count": len(finalists),
            "first_place_count": len(first_place_regular),
            "multi_pt_games": sum(1 for x in game_logs if x["p"] >= 2),
            "best_game_pts": max((x["p"] for x in game_logs), default=0),
        },
        "banners": {
            "championships": championships,
            "finalists": finalists,
            "first_place_regular": first_place_regular,
        },
        "teams": teams_summary,
        "seasons": seasons_out,
        "logs": {
            "games": game_logs_desc,
            "goals": goal_logs_desc,
            "penalties": penalty_logs_desc,
        },
    }

    DOCS_DATA_DIR.mkdir(parents=True, exist_ok=True)
    career_out = DOCS_DATA_DIR / "beverly_career.json"
    bs_out = DOCS_DATA_DIR / "beverly_boxscores.json"
    career_out.write_text(json.dumps(career_payload, separators=(",", ":")), encoding="utf-8")
    bs_out.write_text(json.dumps(boxscores, separators=(",", ":")), encoding="utf-8")

    print(f"\nExported {career_out} ({career_out.stat().st_size / 1024:.1f} KB)")
    print(f"Exported {bs_out} ({bs_out.stat().st_size / 1024:.1f} KB, {len(boxscores)} box scores)")
    print(f"Beverly Tang Career: {tot_gp} GP, {tot_g}G, {tot_a}A, {tot_pts} Pts, {tot_pim} PIM | W-L-T: {tot_w}-{tot_l}-{tot_t} ({career_payload['overview']['pts_pct']}%)")
    print(f"  Goals logged: {len(goal_logs)}, Penalties logged: {len(penalty_logs)}")
    print(f"  Trophies: {len(championships)} Titles, {len(finalists)} Finals, {len(first_place_regular)} 1st Place Reg Season")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--parse-only", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--workers", type=int, default=8)
    args = p.parse_args()

    if not args.parse_only:
        fetch_all(force=args.force, workers=args.workers)
    build_and_export()


if __name__ == "__main__":
    main()
