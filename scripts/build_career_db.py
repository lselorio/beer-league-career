#!/usr/bin/env python3
"""
Builds the unified 7-team personal hockey career database (data/career.sqlite)
for Lowell Selorio by merging:
  - 6 local historical team SQLite databases under data/teams/<slug>/<slug>.sqlite
  - Live Blue Devils SQLite (../tnhl_bluedevils/data/bluedevils.sqlite locally,
    or data/external/bluedevils.sqlite fetched via --fetch-bd / GitHub Actions).

Usage:
  python3 scripts/build_career_db.py
  python3 scripts/build_career_db.py --fetch-bd
  python3 scripts/build_career_db.py --bd-sqlite data/external/bluedevils.sqlite
"""

import argparse
import datetime as dt
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "scripts"))

from build_team_db import SHARED_NAME_ALIASES, strip_sub_suffix
from export_team_dashboard import determine_playoff_finish

CONFIG_PATH = ROOT_DIR / "config" / "teams.json"
TEAMS_DIR = ROOT_DIR / "data" / "teams"
EXTERNAL_BD_PATH = ROOT_DIR / "data" / "external" / "bluedevils.sqlite"
CAREER_DB_PATH = ROOT_DIR / "data" / "career.sqlite"

SCHEMA_SQL = """
PRAGMA foreign_keys = OFF;

DROP TABLE IF EXISTS career_chemistry;
DROP TABLE IF EXISTS career_teammate_teams;
DROP TABLE IF EXISTS career_teammates;
DROP TABLE IF EXISTS career_penalties;
DROP TABLE IF EXISTS career_goals;
DROP TABLE IF EXISTS career_games;
DROP TABLE IF EXISTS career_seasons;
DROP TABLE IF EXISTS career_teams;

CREATE TABLE career_teams (
    slug TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    short_name TEXT NOT NULL,
    dashboard_group TEXT NOT NULL,
    dashboard_url TEXT NOT NULL,
    is_external INTEGER NOT NULL DEFAULT 0,
    era TEXT NOT NULL,
    league_area TEXT,
    day_of_week TEXT,
    league_label TEXT,
    status TEXT NOT NULL,
    badge_color TEXT,
    accent_primary TEXT,
    accent_secondary TEXT,
    seasons_played INTEGER NOT NULL DEFAULT 0,
    first_season TEXT,
    last_season TEXT,
    gp INTEGER NOT NULL DEFAULT 0,
    g INTEGER NOT NULL DEFAULT 0,
    a INTEGER NOT NULL DEFAULT 0,
    pts INTEGER NOT NULL DEFAULT 0,
    pim INTEGER NOT NULL DEFAULT 0,
    po_gp INTEGER NOT NULL DEFAULT 0,
    po_g INTEGER NOT NULL DEFAULT 0,
    po_a INTEGER NOT NULL DEFAULT 0,
    po_pts INTEGER NOT NULL DEFAULT 0,
    po_pim INTEGER NOT NULL DEFAULT 0,
    games_w INTEGER NOT NULL DEFAULT 0,
    games_l INTEGER NOT NULL DEFAULT 0,
    games_t INTEGER NOT NULL DEFAULT 0,
    games_otl INTEGER NOT NULL DEFAULT 0,
    championships INTEGER NOT NULL DEFAULT 0,
    finalists INTEGER NOT NULL DEFAULT 0,
    first_place_finishes INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE career_seasons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_slug TEXT NOT NULL,
    team_name TEXT NOT NULL,
    dashboard_group TEXT NOT NULL,
    badge_color TEXT,
    era TEXT NOT NULL,
    league_area TEXT,
    day_of_week TEXT,
    season_id TEXT NOT NULL,
    label TEXT NOT NULL,
    year INTEGER NOT NULL,
    term TEXT NOT NULL,
    division_name TEXT,
    status TEXT NOT NULL,
    standing_pos INTEGER,
    division_teams INTEGER,
    team_gp INTEGER,
    team_w INTEGER,
    team_l INTEGER,
    team_t INTEGER,
    playoff_finish TEXT,
    jersey TEXT,
    gp INTEGER NOT NULL DEFAULT 0,
    g INTEGER NOT NULL DEFAULT 0,
    a INTEGER NOT NULL DEFAULT 0,
    pts INTEGER NOT NULL DEFAULT 0,
    pim INTEGER NOT NULL DEFAULT 0,
    po_gp INTEGER NOT NULL DEFAULT 0,
    po_g INTEGER NOT NULL DEFAULT 0,
    po_a INTEGER NOT NULL DEFAULT 0,
    po_pts INTEGER NOT NULL DEFAULT 0,
    po_pim INTEGER NOT NULL DEFAULT 0,
    gp_tracked INTEGER NOT NULL DEFAULT 1,
    UNIQUE(team_slug, season_id)
);
CREATE INDEX idx_cs_sid ON career_seasons(season_id);
CREATE INDEX idx_cs_team ON career_seasons(team_slug);

CREATE TABLE career_games (
    team_slug TEXT NOT NULL,
    team_name TEXT NOT NULL,
    dashboard_group TEXT NOT NULL,
    badge_color TEXT,
    era TEXT NOT NULL,
    league_area TEXT,
    day_of_week TEXT,
    season_id TEXT NOT NULL,
    season_label TEXT NOT NULL,
    division_name TEXT,
    term TEXT NOT NULL,
    game_id INTEGER NOT NULL,
    game_type TEXT NOT NULL,
    bracket_or_stage TEXT,
    date_iso TEXT,
    time_raw TEXT,
    rink TEXT,
    is_home INTEGER NOT NULL,
    opponent_name TEXT,
    team_score INTEGER,
    opp_score INTEGER,
    result TEXT,
    is_ot INTEGER NOT NULL DEFAULT 0,
    team_goalie TEXT,
    opp_goalie TEXT,
    jersey TEXT,
    g INTEGER NOT NULL DEFAULT 0,
    a INTEGER NOT NULL DEFAULT 0,
    pts INTEGER NOT NULL DEFAULT 0,
    pim INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (team_slug, season_id, game_id, game_type)
);
CREATE INDEX idx_cg_date ON career_games(date_iso);
CREATE INDEX idx_cg_team ON career_games(team_slug);

CREATE TABLE career_goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_slug TEXT NOT NULL,
    team_name TEXT NOT NULL,
    badge_color TEXT,
    season_id TEXT NOT NULL,
    season_label TEXT NOT NULL,
    game_id INTEGER NOT NULL,
    game_type TEXT NOT NULL,
    date_iso TEXT,
    opponent_name TEXT,
    opp_goalie TEXT,
    team_score INTEGER,
    opp_score INTEGER,
    result TEXT,
    rink TEXT,
    period TEXT,
    time_remaining TEXT,
    assist1_name TEXT,
    assist2_name TEXT,
    is_gwg INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_cgl_date ON career_goals(date_iso);

CREATE TABLE career_penalties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_slug TEXT NOT NULL,
    team_name TEXT NOT NULL,
    badge_color TEXT,
    season_id TEXT NOT NULL,
    season_label TEXT NOT NULL,
    game_id INTEGER NOT NULL,
    game_type TEXT NOT NULL,
    date_iso TEXT,
    opponent_name TEXT,
    team_score INTEGER,
    opp_score INTEGER,
    result TEXT,
    rink TEXT,
    period TEXT,
    time_remaining TEXT,
    pim INTEGER NOT NULL DEFAULT 0,
    infraction TEXT
);
CREATE INDEX idx_cpen_date ON career_penalties(date_iso);

CREATE TABLE career_teammates (
    teammate_name TEXT PRIMARY KEY,
    games_together INTEGER NOT NULL DEFAULT 0,
    reg_games INTEGER NOT NULL DEFAULT 0,
    po_games INTEGER NOT NULL DEFAULT 0,
    teams_count INTEGER NOT NULL DEFAULT 0,
    teams_json TEXT NOT NULL,
    seasons_count INTEGER NOT NULL DEFAULT 0,
    first_season TEXT,
    last_season TEXT,
    chem_total INTEGER NOT NULL DEFAULT 0,
    chem_lowell_scored INTEGER NOT NULL DEFAULT 0,
    chem_mate_scored INTEGER NOT NULL DEFAULT 0,
    chem_primary INTEGER NOT NULL DEFAULT 0,
    chem_secondary INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE career_teammate_teams (
    teammate_name TEXT NOT NULL,
    team_slug TEXT NOT NULL,
    team_name TEXT NOT NULL,
    games_together INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (teammate_name, team_slug)
);

CREATE TABLE career_chemistry (
    teammate_name TEXT NOT NULL,
    team_slug TEXT NOT NULL,
    team_name TEXT NOT NULL,
    total INTEGER NOT NULL DEFAULT 0,
    lowell_scored INTEGER NOT NULL DEFAULT 0,
    mate_scored INTEGER NOT NULL DEFAULT 0,
    primary_cnt INTEGER NOT NULL DEFAULT 0,
    secondary_cnt INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (teammate_name, team_slug)
);
"""


def fetch_remote_bd_sqlite(url: str, dest: Path):
    import requests
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"Downloading latest Blue Devils SQLite from {url} ...")
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    dest.write_bytes(r.content)
    print(f"Saved {dest} ({len(r.content):,} bytes)")


def resolve_bd_sqlite(cfg: dict, bd_arg: str | None, fetch_bd: bool) -> Path:
    bd_cfg = cfg["blue_devils"]
    if fetch_bd:
        fetch_remote_bd_sqlite(bd_cfg["remote_sqlite_url"], EXTERNAL_BD_PATH)
        return EXTERNAL_BD_PATH
    if bd_arg:
        p = Path(bd_arg)
        if not p.exists():
            raise SystemExit(f"Specified --bd-sqlite does not exist: {p}")
        return p
    local_rel = (ROOT_DIR / bd_cfg["local_sqlite"]).resolve()
    if local_rel.exists():
        return local_rel
    if EXTERNAL_BD_PATH.exists():
        return EXTERNAL_BD_PATH
    raise SystemExit(
        f"Blue Devils SQLite not found at {local_rel} or {EXTERNAL_BD_PATH}. "
        f"Copy it to data/external/bluedevils.sqlite or pass --fetch-bd / --bd-sqlite."
    )


def day_from_iso(date_iso: str | None, fallback: str | None) -> str | None:
    if date_iso:
        try:
            d = dt.datetime.strptime(date_iso[:10], "%Y-%m-%d")
            return d.strftime("%A")
        except ValueError:
            pass
    return fallback


def normalize_global_name(raw: str | None, global_aliases: dict[str, str], seen_case: dict[str, str]) -> str | None:
    cleaned = strip_sub_suffix(raw)
    if not cleaned:
        return None
    low = cleaned.lower()
    if low.startswith("default ") or "default goal" in low or "default penalt" in low or "rent-a-goalie" in low or "bench minor" in low:
        return None
    if low in global_aliases:
        cleaned = global_aliases[low]
        low = cleaned.lower()
    if low not in seen_case:
        seen_case[low] = cleaned
    else:
        # Prefer proper mixed case
        cur = seen_case[low]
        if (cur.islower() or cur.isupper()) and (not cleaned.islower() and not cleaned.isupper()):
            seen_case[low] = cleaned
    return seen_case[low]


def build_career_db(bd_sqlite_path: Path):
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    target_player = cfg["player_name"]
    target_low = target_player.lower()

    # Build global alias dictionary combining shared + all per-team aliases
    global_aliases = dict(SHARED_NAME_ALIASES)
    for tc in cfg["historical_teams"]:
        for k, v in (tc.get("name_aliases") or {}).items():
            global_aliases[k.lower()] = v
    seen_case: dict[str, str] = {target_low: target_player}

    # Assemble all 7 team descriptors in display order
    bd_cfg = cfg["blue_devils"]
    sources = [{
        "slug": bd_cfg["slug"],
        "display_name": bd_cfg["display_name"],
        "short_name": bd_cfg["short_name"],
        "dashboard_group": "blue-devils",
        "dashboard_url": bd_cfg["dashboard_url"],
        "is_external": 1,
        "era": bd_cfg["era"],
        "league_area": bd_cfg["league_area"],
        "day_of_week": bd_cfg["day_of_week"],
        "league_label": bd_cfg["league_label"],
        "status": bd_cfg["status"],
        "badge_color": bd_cfg["badge_color"],
        "accent_primary": bd_cfg["accent_primary"],
        "accent_secondary": bd_cfg["accent_secondary"],
        "db_path": bd_sqlite_path,
    }]

    groups_cfg = cfg["dashboard_groups"]
    for tc in cfg["historical_teams"]:
        gslug = tc["dashboard_group"]
        gcfg = groups_cfg[gslug]
        sources.append({
            "slug": tc["slug"],
            "display_name": tc["display_name"],
            "short_name": tc["short_name"],
            "dashboard_group": gslug,
            "dashboard_url": f"{gslug}/",
            "is_external": 0,
            "era": tc["era"],
            "league_area": tc["league_area"],
            "day_of_week": tc["day_of_week"],
            "league_label": tc["league_label"],
            "status": "archived",
            "badge_color": tc.get("badge_color") or gcfg["theme"]["primary_bright"],
            "accent_primary": gcfg["theme"]["primary"],
            "accent_secondary": gcfg["theme"]["secondary"],
            "db_path": TEAMS_DIR / tc["slug"] / f"{tc['slug']}.sqlite",
        })

    if CAREER_DB_PATH.exists():
        CAREER_DB_PATH.unlink()
    out_conn = sqlite3.connect(CAREER_DB_PATH)
    out_conn.executescript(SCHEMA_SQL)
    ocur = out_conn.cursor()

    # Global teammate & chemistry trackers across all 7 teams
    # mate_games[mate_low] = set of (team_slug, season_id, game_id, game_type)
    mate_games: dict[str, set] = defaultdict(set)
    mate_reg_games: dict[str, set] = defaultdict(set)
    mate_po_games: dict[str, set] = defaultdict(set)
    mate_team_games: dict[tuple[str, str], set] = defaultdict(set)
    mate_seasons: dict[str, set] = defaultdict(set)
    team_name_by_slug = {s["slug"]: s["display_name"] for s in sources}

    # chem_by_pair_team[(mate_low, team_slug)] = {...}
    chem_by_pair_team = defaultdict(lambda: {"total": 0, "lowell_scored": 0, "mate_scored": 0, "primary": 0, "secondary": 0})

    for src in sources:
        db_path = src["db_path"]
        if not db_path.exists():
            raise SystemExit(f"Missing team database: {db_path}")
        sconn = sqlite3.connect(db_path)
        sconn.row_factory = sqlite3.Row
        sc = sconn.cursor()

        slug = src["slug"]
        tname = src["display_name"]

        seasons_by_sid = {r["season_id"]: dict(r) for r in sc.execute("SELECT * FROM seasons").fetchall()}
        po_games_by_sid = defaultdict(list)
        for pg in sc.execute("SELECT * FROM playoff_games ORDER BY season_id, id").fetchall():
            po_games_by_sid[pg["season_id"]].append(dict(pg))

        # Per-season official regular season stats for Lowell
        ps_by_sid = {}
        for r in sc.execute(
            "SELECT * FROM player_season_stats WHERE lower(player_name) = ?", (target_low,)
        ).fetchall():
            ps_by_sid[r["season_id"]] = dict(r)

        # Per-season playoff box-score stats for Lowell
        po_by_sid = {}
        for r in sc.execute(
            """SELECT season_id, COUNT(*) AS gp, SUM(COALESCE(g,0)) AS g, SUM(COALESCE(a,0)) AS a,
                      SUM(COALESCE(pts,0)) AS pts, SUM(COALESCE(pim,0)) AS pim
               FROM game_player_stats
               WHERE is_blue_devils = 1 AND game_type = 'playoff' AND lower(player_name) = ?
               GROUP BY season_id""",
            (target_low,),
        ).fetchall():
            po_by_sid[r["season_id"]] = dict(r)

        lowell_sids = sorted(set(ps_by_sid.keys()) | set(po_by_sid.keys()))
        # Filter out seasons where Lowell had 0 GP AND 0 pts AND 0 pim AND 0 po_gp (unless 2008-09 GP untracked with pts)
        active_lowell_sids = []
        for sid in lowell_sids:
            ps = ps_by_sid.get(sid)
            po = po_by_sid.get(sid)
            rgp = (ps["gp"] or 0) if ps else 0
            rpts = (ps["pts"] or 0) if ps else 0
            rpim = (ps["pim"] or 0) if ps else 0
            pgp = (po["gp"] or 0) if po else 0
            if rgp > 0 or rpts > 0 or rpim > 0 or pgp > 0:
                active_lowell_sids.append(sid)

        champs = finalists = firsts = 0
        team_tot = defaultdict(int)

        for sid in active_lowell_sids:
            srow = seasons_by_sid[sid]
            ps = ps_by_sid.get(sid) or {}
            po = po_by_sid.get(sid) or {}
            po_finish = determine_playoff_finish(srow, po_games_by_sid[sid])

            if "Champs" in po_finish or po_finish == "Champions":
                champs += 1
            elif "Finalist" in po_finish:
                finalists += 1
            if srow.get("standing_pos") == 1 and srow.get("status") in ("played", "in_progress"):
                firsts += 1

            rgp = ps.get("gp") or 0
            rg = ps.get("g") or 0
            ra = ps.get("a") or 0
            rpts = ps.get("pts") or 0
            rpim = ps.get("pim") or 0
            pgp = po.get("gp") or 0
            pg_ = po.get("g") or 0
            pa = po.get("a") or 0
            ppts = po.get("pts") or 0
            ppim = po.get("pim") or 0

            # Detect untracked GP seasons (e.g. 200809 Old Knights)
            max_s_gp = sc.execute("SELECT MAX(COALESCE(gp,0)) FROM player_season_stats WHERE season_id = ?", (sid,)).fetchone()[0] or 0
            gp_tracked = 0 if (rgp == 0 and max_s_gp == 0) else 1

            team_tot["gp"] += rgp
            team_tot["g"] += rg
            team_tot["a"] += ra
            team_tot["pts"] += rpts
            team_tot["pim"] += rpim
            team_tot["po_gp"] += pgp
            team_tot["po_g"] += pg_
            team_tot["po_a"] += pa
            team_tot["po_pts"] += ppts
            team_tot["po_pim"] += ppim

            ocur.execute(
                """INSERT INTO career_seasons (
                    team_slug, team_name, dashboard_group, badge_color, era, league_area, day_of_week,
                    season_id, label, year, term, division_name, status, standing_pos, division_teams,
                    team_gp, team_w, team_l, team_t, playoff_finish, jersey,
                    gp, g, a, pts, pim, po_gp, po_g, po_a, po_pts, po_pim, gp_tracked
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    slug, tname, src["dashboard_group"], src["badge_color"], src["era"], src["league_area"],
                    srow.get("day_of_week") or src["day_of_week"],
                    sid, srow["label"], srow["year"], srow["term"], srow.get("division_name"), srow["status"],
                    srow.get("standing_pos"), srow.get("division_teams"),
                    srow.get("gp"), srow.get("w"), srow.get("l"), srow.get("t"),
                    po_finish, ps.get("jersey") or "",
                    rgp, rg, ra, rpts, rpim, pgp, pg_, pa, ppts, ppim, gp_tracked,
                ),
            )

        # All individual games Lowell played in (from box scores)
        lowell_games = sc.execute(
            """SELECT gps.season_id, gps.game_id, gps.game_type, gps.jersey,
                      gps.g, gps.a, gps.pts, gps.pim,
                      g.bracket_or_stage, g.date_iso, g.time_raw, g.rink,
                      g.is_blue_devils_home, g.opponent_name, g.bd_score, g.opp_score,
                      g.result, g.is_ot, g.bd_goalie, g.home_goalie, g.away_goalie
               FROM game_player_stats gps
               JOIN games g ON g.game_id = gps.game_id AND g.season_id = gps.season_id AND g.game_type = gps.game_type
               WHERE gps.is_blue_devils = 1 AND lower(gps.player_name) = ?
               ORDER BY g.date_iso, gps.game_id""",
            (target_low,),
        ).fetchall()

        lowell_game_keys = set()
        for r in lowell_games:
            sid = r["season_id"]
            gid = r["game_id"]
            gtype = r["game_type"]
            gkey = (sid, gid, gtype)
            if gkey in lowell_game_keys:
                continue
            lowell_game_keys.add(gkey)

            srow = seasons_by_sid.get(sid, {})
            is_home = bool(r["is_blue_devils_home"])
            opp_goalie_raw = r["away_goalie"] if is_home else r["home_goalie"]
            opp_goalie = normalize_global_name(opp_goalie_raw, global_aliases, seen_case)
            team_goalie = normalize_global_name(r["bd_goalie"], global_aliases, seen_case)
            dow = day_from_iso(r["date_iso"], srow.get("day_of_week") or src["day_of_week"])

            if r["result"] == "W":
                team_tot["games_w"] += 1
            elif r["result"] == "L":
                team_tot["games_l"] += 1
            elif r["result"] == "T":
                team_tot["games_t"] += 1
            elif r["result"] == "OTL":
                team_tot["games_otl"] += 1

            ocur.execute(
                """INSERT INTO career_games (
                    team_slug, team_name, dashboard_group, badge_color, era, league_area, day_of_week,
                    season_id, season_label, division_name, term, game_id, game_type, bracket_or_stage,
                    date_iso, time_raw, rink, is_home, opponent_name, team_score, opp_score, result,
                    is_ot, team_goalie, opp_goalie, jersey, g, a, pts, pim
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    slug, tname, src["dashboard_group"], src["badge_color"], src["era"], src["league_area"], dow,
                    sid, srow.get("label", sid), srow.get("division_name"), srow.get("term", "winter"),
                    gid, gtype, r["bracket_or_stage"], r["date_iso"], r["time_raw"], r["rink"],
                    int(is_home), r["opponent_name"], r["bd_score"], r["opp_score"], r["result"],
                    int(bool(r["is_ot"])), team_goalie, opp_goalie, r["jersey"],
                    r["g"] or 0, r["a"] or 0, r["pts"] or 0, r["pim"] or 0,
                ),
            )

            # Record teammates from this game (roster + team_goalie)
            full_key = (slug, sid, gid, gtype)
            roster_mates = [
                row[0] for row in sc.execute(
                    """SELECT DISTINCT player_name FROM game_player_stats
                       WHERE season_id = ? AND game_id = ? AND game_type = ? AND is_blue_devils = 1""",
                    (sid, gid, gtype),
                ).fetchall()
            ]
            if team_goalie:
                roster_mates.append(team_goalie)
            for raw_m in roster_mates:
                cname = normalize_global_name(raw_m, global_aliases, seen_case)
                if not cname or cname.lower() == target_low:
                    continue
                mlow = cname.lower()
                mate_games[mlow].add(full_key)
                if gtype == "playoff":
                    mate_po_games[mlow].add(full_key)
                else:
                    mate_reg_games[mlow].add(full_key)
                mate_team_games[(mlow, slug)].add(full_key)
                mate_seasons[mlow].add((slug, sid))

        # Compute GWG goal row IDs for this team (Winter 2012-13+ timestamped wins)
        def _gwg_per(p):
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

        def _gwg_rem(t):
            parts = str(t or "").strip().split(":")
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                return int(parts[0]) * 60 + int(parts[1])
            return -1

        team_goals_by_game = defaultdict(list)
        for gr in sc.execute(
            """SELECT id, season_id, game_id, game_type, period, time_remaining
               FROM game_goals WHERE is_blue_devils = 1 AND season_id >= '201209' ORDER BY id"""
        ).fetchall():
            team_goals_by_game[(gr["season_id"], gr["game_id"], gr["game_type"])].append(gr)

        src_gwg_ids = set()
        for gw in sc.execute(
            """SELECT season_id, game_id, game_type, bd_score, opp_score
               FROM games WHERE has_gamesheet = 1 AND season_id >= '201209' AND result = 'W'"""
        ).fetchall():
            evs = []
            for x in team_goals_by_game[(gw["season_id"], gw["game_id"], gw["game_type"])]:
                p = _gwg_per(x["period"])
                if p is not None:
                    evs.append((p, -_gwg_rem(x["time_remaining"]), x["id"]))
            if len(evs) != (gw["bd_score"] or 0):
                continue
            evs.sort()
            idx = gw["opp_score"] or 0
            if idx < len(evs):
                src_gwg_ids.add(evs[idx][2])

        # Goals scored by Lowell + Chemistry connections
        for gl in sc.execute(
            """SELECT gl.id AS goal_row_id, gl.season_id, gl.game_id, gl.game_type, gl.period, gl.time_remaining,
                      gl.scorer_name, gl.assist1_name, gl.assist2_name,
                      g.date_iso, g.opponent_name, g.bd_score, g.opp_score, g.result, g.rink,
                      g.is_blue_devils_home, g.home_goalie, g.away_goalie
               FROM game_goals gl
               JOIN games g ON g.game_id = gl.game_id AND g.season_id = gl.season_id AND g.game_type = gl.game_type
               WHERE gl.is_blue_devils = 1
                 AND (lower(COALESCE(gl.scorer_name,'')) = ?
                   OR lower(COALESCE(gl.assist1_name,'')) = ?
                   OR lower(COALESCE(gl.assist2_name,'')) = ?)
               ORDER BY g.date_iso, gl.game_id, gl.id""",
            (target_low, target_low, target_low),
        ).fetchall():
            sc_name = normalize_global_name(gl["scorer_name"], global_aliases, seen_case)
            a1_name = normalize_global_name(gl["assist1_name"], global_aliases, seen_case)
            a2_name = normalize_global_name(gl["assist2_name"], global_aliases, seen_case)
            srow = seasons_by_sid.get(gl["season_id"], {})
            is_home = bool(gl["is_blue_devils_home"])
            opp_goalie = normalize_global_name(gl["away_goalie"] if is_home else gl["home_goalie"], global_aliases, seen_case)

            if sc_name and sc_name.lower() == target_low:
                ocur.execute(
                    """INSERT INTO career_goals (
                        team_slug, team_name, badge_color, season_id, season_label, game_id, game_type,
                        date_iso, opponent_name, opp_goalie, team_score, opp_score, result, rink,
                        period, time_remaining, assist1_name, assist2_name, is_gwg
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        slug, tname, src["badge_color"], gl["season_id"], srow.get("label", gl["season_id"]),
                        gl["game_id"], gl["game_type"], gl["date_iso"], gl["opponent_name"], opp_goalie,
                        gl["bd_score"], gl["opp_score"], gl["result"], gl["rink"],
                        gl["period"], gl["time_remaining"], a1_name or "", a2_name or "",
                        1 if gl["goal_row_id"] in src_gwg_ids else 0,
                    ),
                )
                for idx, ast in enumerate([a1_name, a2_name]):
                    if ast and ast.lower() != target_low:
                        rec = chem_by_pair_team[(ast.lower(), slug)]
                        rec["total"] += 1
                        rec["lowell_scored"] += 1
                        if idx == 0:
                            rec["primary"] += 1
                        else:
                            rec["secondary"] += 1
            else:
                # Lowell assisted on a teammate's goal
                if sc_name and sc_name.lower() != target_low:
                    rec = chem_by_pair_team[(sc_name.lower(), slug)]
                    if a1_name and a1_name.lower() == target_low:
                        rec["total"] += 1
                        rec["mate_scored"] += 1
                        rec["primary"] += 1
                    elif a2_name and a2_name.lower() == target_low:
                        rec["total"] += 1
                        rec["mate_scored"] += 1
                        rec["secondary"] += 1

        # Penalties taken by Lowell
        for pn in sc.execute(
            """SELECT pn.season_id, pn.game_id, pn.game_type, pn.period, pn.time_remaining,
                      pn.pim, pn.infraction,
                      g.date_iso, g.opponent_name, g.bd_score, g.opp_score, g.result, g.rink
               FROM game_penalties pn
               JOIN games g ON g.game_id = pn.game_id AND g.season_id = pn.season_id AND g.game_type = pn.game_type
               WHERE pn.is_blue_devils = 1 AND lower(COALESCE(pn.player_name,'')) = ?
               ORDER BY g.date_iso, pn.game_id, pn.id""",
            (target_low,),
        ).fetchall():
            srow = seasons_by_sid.get(pn["season_id"], {})
            ocur.execute(
                """INSERT INTO career_penalties (
                    team_slug, team_name, badge_color, season_id, season_label, game_id, game_type,
                    date_iso, opponent_name, team_score, opp_score, result, rink,
                    period, time_remaining, pim, infraction
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    slug, tname, src["badge_color"], pn["season_id"], srow.get("label", pn["season_id"]),
                    pn["game_id"], pn["game_type"], pn["date_iso"], pn["opponent_name"],
                    pn["bd_score"], pn["opp_score"], pn["result"], pn["rink"],
                    pn["period"], pn["time_remaining"], pn["pim"] or 0, pn["infraction"] or "",
                ),
            )

        # Insert franchise summary row
        ocur.execute(
            """INSERT INTO career_teams (
                slug, display_name, short_name, dashboard_group, dashboard_url, is_external,
                era, league_area, day_of_week, league_label, status, badge_color, accent_primary, accent_secondary,
                seasons_played, first_season, last_season,
                gp, g, a, pts, pim, po_gp, po_g, po_a, po_pts, po_pim,
                games_w, games_l, games_t, games_otl, championships, finalists, first_place_finishes
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                slug, tname, src["short_name"], src["dashboard_group"], src["dashboard_url"], src["is_external"],
                src["era"], src["league_area"], src["day_of_week"], src["league_label"], src["status"],
                src["badge_color"], src["accent_primary"], src["accent_secondary"],
                len(active_lowell_sids),
                active_lowell_sids[0] if active_lowell_sids else None,
                active_lowell_sids[-1] if active_lowell_sids else None,
                team_tot["gp"], team_tot["g"], team_tot["a"], team_tot["pts"], team_tot["pim"],
                team_tot["po_gp"], team_tot["po_g"], team_tot["po_a"], team_tot["po_pts"], team_tot["po_pim"],
                team_tot["games_w"], team_tot["games_l"], team_tot["games_t"], team_tot["games_otl"],
                champs, finalists, firsts,
            ),
        )
        sconn.close()

    # Insert career_chemistry & career_teammates
    all_mate_lows = set(mate_games.keys()) | {k[0] for k in chem_by_pair_team.keys()}
    for mlow in sorted(all_mate_lows):
        disp = seen_case.get(mlow, mlow.title())
        t_list = sorted({slug for (ml, slug) in mate_team_games.keys() if ml == mlow} |
                        {slug for (ml, slug) in chem_by_pair_team.keys() if ml == mlow})
        sids = sorted({sid for (_, sid) in mate_seasons[mlow]})
        c_tot = c_ls = c_ms = c_p = c_s = 0
        for slug in t_list:
            g_cnt = len(mate_team_games[(mlow, slug)])
            if g_cnt > 0:
                ocur.execute(
                    "INSERT INTO career_teammate_teams (teammate_name, team_slug, team_name, games_together) VALUES (?,?,?,?)",
                    (disp, slug, team_name_by_slug[slug], g_cnt),
                )
            ch = chem_by_pair_team.get((mlow, slug))
            if ch and ch["total"] > 0:
                c_tot += ch["total"]
                c_ls += ch["lowell_scored"]
                c_ms += ch["mate_scored"]
                c_p += ch["primary"]
                c_s += ch["secondary"]
                ocur.execute(
                    """INSERT INTO career_chemistry (teammate_name, team_slug, team_name, total, lowell_scored, mate_scored, primary_cnt, secondary_cnt)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (disp, slug, team_name_by_slug[slug], ch["total"], ch["lowell_scored"], ch["mate_scored"], ch["primary"], ch["secondary"]),
                )
        ocur.execute(
            """INSERT INTO career_teammates (
                teammate_name, games_together, reg_games, po_games, teams_count, teams_json,
                seasons_count, first_season, last_season,
                chem_total, chem_lowell_scored, chem_mate_scored, chem_primary, chem_secondary
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                disp, len(mate_games[mlow]), len(mate_reg_games[mlow]), len(mate_po_games[mlow]),
                len(t_list), json.dumps([team_name_by_slug[s] for s in t_list]),
                len(mate_seasons[mlow]), sids[0] if sids else None, sids[-1] if sids else None,
                c_tot, c_ls, c_ms, c_p, c_s,
            ),
        )

    out_conn.commit()
    out_conn.close()
    print(f"Built unified career database: {CAREER_DB_PATH}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--bd-sqlite", default=None, help="Path to bluedevils.sqlite")
    p.add_argument("--fetch-bd", action="store_true", help="Download latest bluedevils.sqlite from GitHub first")
    args = p.parse_args()

    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    bd_path = resolve_bd_sqlite(cfg, args.bd_sqlite, args.fetch_bd)
    build_career_db(bd_path)


if __name__ == "__main__":
    main()
