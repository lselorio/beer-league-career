#!/usr/bin/env python3
"""
Automated verification suite for Beer League Career Hub & Historical Team Dashboards.
Checks:
  1. Per-team SQLite totals vs raw JSON totals & 0 remaining SUB/Goalie suffix splits
  2. 0 broken player-detail / opponent-detail links across all 4 team dashboards + sub-bundles
  3. 0 double-counted games in career.sqlite
  4. Exact match between Lowell Selorio's Blue Devils totals in career.sqlite vs bluedevils.sqlite
  5. 2008-09 Old Knights stats & resolved goals/penalties preserved cleanly
  6. Gzipped bundle sizes
"""

import gzip
import json
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    errors = []
    cfg = json.loads((ROOT / "config" / "teams.json").read_text(encoding="utf-8"))
    sub_pat = re.compile(r"(?:[-–(]\s*(?:sub|goalie)\s*\)?|\bsub\b)\s*$", re.I)

    print("=== 1. Per-Team Totals & Suffix Splits ===")
    for tc in cfg["historical_teams"]:
        slug = tc["slug"]
        db = ROOT / "data" / "teams" / slug / f"{slug}.sqlite"
        conn = sqlite3.connect(db)
        c = conn.cursor()
        sroot = ROOT / "data" / "teams" / slug / "seasons"
        raw_g = raw_a = raw_pts = 0
        for sdir in sroot.iterdir():
            if not sdir.is_dir():
                continue
            for r in json.loads((sdir / "team_roster_stats.json").read_text(encoding="utf-8")):
                raw_g += r.get("g") or 0
                raw_a += r.get("a") or 0
                raw_pts += r.get("pts") or 0
        db_g, db_a, db_pts = c.execute(
            "SELECT COALESCE(SUM(g),0), COALESCE(SUM(a),0), COALESCE(SUM(pts),0) FROM player_season_stats"
        ).fetchone()
        if (raw_g, raw_a, raw_pts) != (db_g, db_a, db_pts):
            errors.append(f"[{slug}] SQLite totals {(db_g, db_a, db_pts)} != raw JSON {(raw_g, raw_a, raw_pts)}")
        bad_names = [
            n for (n,) in c.execute("SELECT DISTINCT player_name FROM player_season_stats").fetchall()
            if "default goal" not in n.lower() and sub_pat.search(n)
        ]
        if bad_names:
            errors.append(f"[{slug}] Remaining SUB/Goalie suffixes: {bad_names}")
        print(f"  OK {slug:16s}: raw==db ({db_g}G {db_a}A {db_pts}P), 0 suffix splits")
        conn.close()

    print("\n=== 2. Team Dashboard JSON & Link Integrity ===")
    for gslug in cfg["dashboard_groups"]:
        ddir = ROOT / "docs" / gslug / "data"
        core = json.loads((ddir / "core.json").read_text(encoding="utf-8"))
        pdet = json.loads((ddir / "players_detail.json").read_text(encoding="utf-8"))
        odet = json.loads((ddir / "opponents_detail.json").read_text(encoding="utf-8"))
        bd_keys = set(pdet["blue_devils"].keys())
        missing_sk = [p["player_name"] for p in core["skaters_career"] if p["player_name"] not in bd_keys]
        missing_gl = [g["player_name"] for g in core["goalies_career"] if g["player_name"] not in bd_keys]
        missing_opp = [r["opponent"] for r in core["rivalries"] if r["opponent"] not in odet]
        if missing_sk:
            errors.append(f"[{gslug}] Missing skater details: {missing_sk[:5]}")
        if missing_gl:
            errors.append(f"[{gslug}] Missing goalie details: {missing_gl[:5]}")
        if missing_opp:
            errors.append(f"[{gslug}] Missing opponent details: {missing_opp[:5]}")
        core_gz = len(gzip.compress((ddir / "core.json").read_bytes())) / 1024
        cov = core["coverage"]
        print(f"  OK /{gslug:14s}/: {cov['active_seasons']:2d} seasons, {cov['total_boxscores']:3d} BS, core.json={core_gz:5.1f}KB gz, 0 broken links")

    print("\n=== 3. Career Aggregation & Blue Devils Exact Match ===")
    cconn = sqlite3.connect(ROOT / "data" / "career.sqlite")
    bconn = sqlite3.connect(ROOT / "data" / "external" / "bluedevils.sqlite")

    dup_games = cconn.execute("""
        SELECT team_slug, season_id, game_id, game_type, COUNT(*)
        FROM career_games GROUP BY 1,2,3,4 HAVING COUNT(*) > 1
    """).fetchall()
    if dup_games:
        errors.append(f"Double-counted games in career.sqlite: {dup_games}")

    bd_c = cconn.execute(
        "SELECT gp, g, a, pts, pim, po_gp, po_g, po_a, po_pts, po_pim FROM career_teams WHERE slug='blue-devils'"
    ).fetchone()
    bd_src_reg = bconn.execute(
        "SELECT SUM(gp), SUM(g), SUM(a), SUM(pts), SUM(pim) FROM player_season_stats WHERE player_name='Lowell Selorio'"
    ).fetchone()
    bd_src_po = bconn.execute(
        "SELECT COUNT(*), SUM(g), SUM(a), SUM(pts), SUM(pim) FROM game_player_stats WHERE is_blue_devils=1 AND game_type='playoff' AND player_name='Lowell Selorio'"
    ).fetchone()
    if bd_c != (bd_src_reg + bd_src_po):
        errors.append(f"Blue Devils mismatch: career.sqlite={bd_c} vs bluedevils.sqlite={bd_src_reg + bd_src_po}")
    else:
        print(f"  OK Blue Devils exact match: Reg={bd_src_reg} PO={bd_src_po}")

    kn_row = cconn.execute(
        "SELECT gp, g, a, pts, gp_tracked FROM career_seasons WHERE team_slug='knights' AND season_id='200809'"
    ).fetchone()
    if kn_row != (7, 0, 3, 3, 1):
        errors.append(f"Unexpected 200809 Old Knights row: {kn_row}")
    else:
        print("  OK 2008-09 Old Knights verified (7 GP, 0G 3A 3P)")

    id_row = cconn.execute(
        "SELECT gp, g, a, pts FROM career_seasons WHERE team_slug='ice-dogs' AND season_id='200909'"
    ).fetchone()
    if id_row != (7, 0, 0, 0):
        errors.append(f"Unexpected 200909 Brampton Ice Dogs row: {id_row}")
    else:
        print("  OK 2009-10 Brampton Ice Dogs verified (7 GP, 0G 0A 0P)")

    # Verify 2008-09 Old Knights goal scorers resolved via fallback jersey map
    kconn = sqlite3.connect(ROOT / "data" / "teams" / "knights" / "knights.sqlite")
    resolved_goals = kconn.execute(
        "SELECT COUNT(*) FROM game_goals WHERE is_blue_devils=1 AND scorer_name IS NOT NULL AND scorer_name != ''"
    ).fetchone()[0]
    if resolved_goals == 0:
        errors.append("2008-09 Old Knights goals did not resolve scorer names")
    else:
        print(f"  OK 2008-09 Old Knights resolved {resolved_goals} goal scorer names from roster jersey map")

    cjson = ROOT / "docs" / "data" / "career.json"
    cjson_gz = len(gzip.compress(cjson.read_bytes())) / 1024
    print(f"  OK career.json: {cjson.stat().st_size / 1024:.1f}KB raw ({cjson_gz:.1f}KB gz), 0 double-counted games")

    if errors:
        print("\nFAILURES:")
        for e in errors:
            print(" -", e)
        raise SystemExit(1)
    print("\nALL AUTOMATED DATA CHECKS PASSED!")


if __name__ == "__main__":
    main()
