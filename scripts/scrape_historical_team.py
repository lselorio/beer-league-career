#!/usr/bin/env python3
"""
Parameterized scraper, archiver, and offline parser for True North Hockey
historical stats (https://histroricalstats.truenorthhockey.com).

Reads team definitions from config/teams.json and writes per-team archives under:
  data/teams/<slug>/seasons/<season_id>_<term>_<year>/

Usage:
  python3 scripts/scrape_historical_team.py fetch-seasons --team all
  python3 scripts/scrape_historical_team.py fetch-gamesheets --team all --workers 6
  python3 scripts/scrape_historical_team.py parse --team all
  python3 scripts/scrape_historical_team.py all --team randy-savages
"""

import argparse
import concurrent.futures
import csv
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://histroricalstats.truenorthhockey.com"
ASP_BASE = f"{BASE_URL}/asp_pages/"

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config" / "teams.json"
DATA_DIR = ROOT_DIR / "data"
RAW_INDEX_DIR = DATA_DIR / "raw_stats_index"
TEAMS_DIR = DATA_DIR / "teams"

USER_AGENT = "Mozilla/5.0 (compatible; BeerLeagueCareerArchiver/1.0)"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def load_config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def select_teams(cfg: dict, team_arg: str) -> list[dict]:
    teams = cfg["historical_teams"]
    if team_arg == "all":
        return teams
    matched = [t for t in teams if t["slug"] == team_arg]
    if not matched:
        valid = ", ".join(t["slug"] for t in teams)
        raise SystemExit(f"Unknown team '{team_arg}'. Valid slugs: {valid}, all")
    return matched


def season_slug(season_id: str) -> tuple[str, str, int, str]:
    """Return (dir_name, human_label, year, term) for a season_id like '201005' or '200809'."""
    year = int(season_id[:4])
    code = season_id[4:]
    if code == "05":
        term = "summer"
        label = f"Summer {year}"
        dir_name = f"{season_id}_summer_{year}"
    elif code == "09":
        term = "winter"
        next_yy = str(year + 1)[-2:]
        label = f"Winter {year}-{next_yy}"
        dir_name = f"{season_id}_winter_{year}-{next_yy}"
    else:
        raise ValueError(f"Unknown season_id format: {season_id}")
    return dir_name, label, year, term


def iter_team_season_ids(team_cfg: dict) -> list[str]:
    if team_cfg.get("season_team_ids"):
        return sorted(team_cfg["season_team_ids"].keys())
    start_sid = team_cfg["start_season"]
    end_sid = team_cfg["end_season"]
    start_yr = int(start_sid[:4])
    end_yr = int(end_sid[:4])
    sids = []
    for yr in range(start_yr, end_yr + 1):
        for suffix in ("05", "09"):
            sid = f"{yr}{suffix}"
            if start_sid <= sid <= end_sid:
                sids.append(sid)
    return sids


def clean_text(s: str | None) -> str:
    if not s:
        return ""
    return re.sub(r"\s+", " ", s.replace("\xa0", " ")).strip()


def to_int(val: str | None) -> int | None:
    s = clean_text(val)
    if not s or s == "-":
        return None
    m = re.match(r"^-?\d+", s)
    return int(m.group(0)) if m else None


def to_float(val: str | None) -> float | None:
    s = clean_text(val)
    if not s or s == "-":
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_score_and_ot(val: str | None) -> tuple[int | None, bool]:
    s = clean_text(val)
    if not s:
        return None, False
    is_ot = "ot" in s.lower() or "so" in s.lower()
    m = re.search(r"-?\d+", s)
    return (int(m.group(0)) if m else None), is_ot


def extract_team_id(tag) -> int | None:
    if tag is None:
        return None
    a = tag if tag.name == "a" else tag.find("a", href=True)
    if not a or not a.get("href"):
        return None
    m = re.search(r"team_id=(\d+)", a["href"], re.I)
    return int(m.group(1)) if m else None


def extract_game_id(tag) -> int | None:
    if tag is None:
        return None
    for a in tag.find_all("a", href=True):
        m = re.search(r"gameid=(\d+)", a["href"], re.I)
        if m:
            return int(m.group(1))
    return None


def parse_gamesheet_date_iso(date_str: str) -> str | None:
    s = clean_text(date_str)
    if not s:
        return None
    for fmt in ("%A %b %d, %Y", "%a %b %d, %Y", "%b %d, %Y", "%B %d, %Y", "%A %B %d, %Y"):
        try:
            return dt.datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def infer_schedule_date_iso(date_raw: str, season_id: str) -> str | None:
    s = clean_text(date_raw)
    if not s:
        return None
    base_year = int(season_id[:4])
    term = season_id[4:]
    for fmt in ("%b %d", "%B %d"):
        try:
            parsed = dt.datetime.strptime(s, fmt)
            month = parsed.month
            year = base_year + 1 if (term == "09" and month <= 6) else base_year
            return f"{year:04d}-{month:02d}-{parsed.day:02d}"
        except ValueError:
            pass
    return None


def write_csv(path: Path, fieldnames: list[str], rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def build_team_matcher(team_cfg: dict, season_team_id: int | None, season_team_name: str | None = None):
    patterns = [re.compile(p, re.I) for p in team_cfg.get("match_patterns", [])]
    exact_names = set()
    if season_team_name:
        exact_names.add(clean_text(season_team_name).lower())
    if team_cfg.get("display_name"):
        exact_names.add(clean_text(team_cfg["display_name"]).lower())

    def is_target(tid: int | None, tname: str | None) -> bool:
        if tid is not None and season_team_id is not None:
            return tid == season_team_id
        tn = clean_text(tname)
        if not tn:
            return False
        if tn.lower() in exact_names:
            return True
        return any(p.search(tn) for p in patterns)

    return is_target


# ---------------------------------------------------------------------------
# Fetching commands
# ---------------------------------------------------------------------------

def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})
    return s


def fetch_url(session: requests.Session, url: str, dest: Path, force: bool = False, retries: int = 3) -> tuple[bool, int]:
    """Fetch url to dest if not already cached. Returns (fetched_from_network, byte_len)."""
    if dest.exists() and dest.stat().st_size > 200 and not force:
        return False, dest.stat().st_size
    dest.parent.mkdir(parents=True, exist_ok=True)
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            r = session.get(url, timeout=30)
            r.raise_for_status()
            dest.write_text(r.text, encoding="utf-8")
            return True, len(r.text)
        except Exception as e:
            last_err = e
            time.sleep(1.0 * attempt)
    raise RuntimeError(f"Failed to fetch {url} after {retries} retries: {last_err}")


def extract_team_from_stats_html(html: str, season_id: str, team_cfg: dict, pinned_team_id: int | None = None) -> dict | None:
    """Find matching team entry on Stats.aspx HTML."""
    soup = BeautifulSoup(html, "lxml")
    h4 = soup.find("h4")
    site_season_label = clean_text(h4.get_text(" ")) if h4 else None
    patterns = [re.compile(p, re.I) for p in team_cfg.get("match_patterns", [])]
    pref_day = (team_cfg.get("day_of_week") or "").lower()

    matches = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "Team.aspx?team_id=" not in href:
            continue
        tid_m = re.search(r"team_id=(\d+)", href, re.I)
        if not tid_m:
            continue
        team_id = int(tid_m.group(1))
        team_name = clean_text(a.get_text(" "))

        if pinned_team_id is not None:
            if team_id != pinned_team_id:
                continue
        else:
            if not any(p.search(team_name) for p in patterns):
                continue

        logo_img = a.find("img")
        logo_src = logo_img.get("src") if logo_img else None

        panel = a.find_parent("div", id=re.compile(r"PanelMain"))
        div_id = None
        div_name = None
        playoff_href = None
        panel_text = ""
        if panel:
            panel_text = clean_text(panel.get_text(" ")).lower()
            sp = panel.find("span", id=re.compile(r"LabelDivisionName"))
            if sp:
                div_name = clean_text(sp.get_text(" "))
            for pa in panel.find_all("a", href=True):
                ph = pa["href"]
                if "Division.aspx?division_id=" in ph:
                    dm = re.search(r"division_id=(\d+)", ph, re.I)
                    if dm:
                        div_id = int(dm.group(1))
                elif "Playoff" in ph or "playoff" in ph:
                    playoff_href = ph

        matches.append({
            "season_id": season_id,
            "site_season_label": site_season_label,
            "team_name": team_name,
            "team_id": team_id,
            "logo_src": logo_src,
            "division_id": div_id,
            "division_name": div_name,
            "team_url": urljoin(ASP_BASE, href),
            "division_url": f"{ASP_BASE}Division.aspx?division_id={div_id}" if div_id else None,
            "playoff_url": urljoin(ASP_BASE, playoff_href) if playoff_href else None,
            "_panel_text": panel_text,
        })

    if not matches:
        return None
    if len(matches) > 1:
        # Prefer exact day match if configured
        day_hits = [m for m in matches if pref_day and pref_day in (m["division_name"] or "").lower() or (pref_day and pref_day in m["_panel_text"])]
        if len(day_hits) == 1:
            chosen = day_hits[0]
        else:
            print(f"WARNING [{team_cfg['slug']} {season_id}]: Multiple matches: {[(m['team_id'], m['team_name'], m['division_name']) for m in matches]}", file=sys.stderr)
            chosen = matches[0]
    else:
        chosen = matches[0]

    chosen.pop("_panel_text", None)
    return chosen


def classify_playoff_url(url: str | None) -> str | None:
    if not url:
        return None
    low = url.lower()
    if "playofflose2" in low:
        return "lose2"
    if "playoffrr" in low:
        return "round_robin"
    return "other"


def fetch_seasons_for_team(team_cfg: dict, force: bool = False):
    slug = team_cfg["slug"]
    stats_id = team_cfg["stats_id"]
    pinned_map = team_cfg.get("season_team_ids") or {}

    team_root = TEAMS_DIR / slug
    seasons_dir = team_root / "seasons"
    RAW_INDEX_DIR.mkdir(parents=True, exist_ok=True)
    seasons_dir.mkdir(parents=True, exist_ok=True)
    session = make_session()

    manifest = []
    print(f"\n=== Fetching seasons for {team_cfg['display_name']} ({slug}, stats_id={stats_id}) ===")
    for sid in iter_team_season_ids(team_cfg):
        dir_name, label, year, term = season_slug(sid)
        stats_url = f"{ASP_BASE}Stats.aspx?season_id={sid}&stats_id={stats_id}"
        stats_dest = RAW_INDEX_DIR / f"stats_{stats_id}_{sid}.html"
        fetched, _ = fetch_url(session, stats_url, stats_dest, force=force)
        if fetched:
            time.sleep(0.08)

        html = stats_dest.read_text(encoding="utf-8")
        pinned_tid = pinned_map.get(sid)
        info = extract_team_from_stats_html(html, sid, team_cfg, pinned_team_id=pinned_tid)
        if not info and pinned_tid is not None:
            # Fallback if Stats.aspx omitted team link for a pinned team_id
            soup = BeautifulSoup(html, "lxml")
            h4 = soup.find("h4")
            info = {
                "season_id": sid,
                "site_season_label": clean_text(h4.get_text(" ")) if h4 else None,
                "team_name": team_cfg["display_name"],
                "team_id": pinned_tid,
                "logo_src": None,
                "division_id": None,
                "division_name": None,
                "team_url": f"{ASP_BASE}Team.aspx?team_id={pinned_tid}",
                "division_url": None,
                "playoff_url": None,
            }

        if not info:
            soup = BeautifulSoup(html, "lxml")
            h4 = soup.find("h4")
            site_label = clean_text(h4.get_text(" ")) if h4 else None
            print(f"  [{sid}] {label:16s} -> NOT FOUND (site label: {site_label})")
            manifest.append({
                "season_id": sid,
                "dir_name": None,
                "label": label,
                "site_season_label": site_label,
                "year": year,
                "term": term,
                "status": "not_found",
                "stats_url": stats_url,
            })
            continue

        sdir = seasons_dir / dir_name
        raw_dir = sdir / "raw_html"
        raw_dir.mkdir(parents=True, exist_ok=True)

        f1, _ = fetch_url(session, info["team_url"], raw_dir / "team.html", force=force)
        if f1:
            time.sleep(0.08)

        if info["division_url"]:
            f2, _ = fetch_url(session, info["division_url"], raw_dir / "division.html", force=force)
            if f2:
                time.sleep(0.08)

        if info["playoff_url"]:
            f3, _ = fetch_url(session, info["playoff_url"], raw_dir / "playoff.html", force=force)
            if f3:
                time.sleep(0.08)

        playoff_type = classify_playoff_url(info["playoff_url"])
        if playoff_type == "other":
            print(f"  NOTE [{slug} {sid}] non-standard playoff URL: {info['playoff_url']}")

        entry = {
            "season_id": sid,
            "dir_name": dir_name,
            "label": label,
            "year": year,
            "term": term,
            "status": "found",
            "stats_url": stats_url,
            "playoff_type": playoff_type,
            **info,
        }
        manifest.append(entry)
        write_json(sdir / "source_manifest.json", entry)
        print(f"  [{sid}] {label:16s} -> {info['team_name']} (id={info['team_id']}) div={info['division_id']} ({info['division_name']}) playoff={playoff_type}")

    write_json(team_root / "fetch_manifest.json", manifest)
    found_cnt = sum(1 for m in manifest if m["status"] == "found")
    print(f"Done fetch-seasons [{slug}]: {found_cnt}/{len(manifest)} seasons found.")


def extract_game_ids_from_team_html(html: str) -> list[int]:
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table", id="ContentPlaceHolder2_GridViewScheduleScore")
    if not table:
        return []
    gids = []
    seen = set()
    for a in table.find_all("a", href=True):
        m = re.search(r"gameid=(\d+)", a["href"], re.I)
        if m:
            gid = int(m.group(1))
            if gid not in seen:
                seen.add(gid)
                gids.append(gid)
    return gids


def fetch_gamesheets_for_team(team_cfg: dict, force: bool = False, workers: int = 6):
    slug = team_cfg["slug"]
    team_root = TEAMS_DIR / slug
    seasons_dir = team_root / "seasons"
    manifest_path = team_root / "fetch_manifest.json"
    if not manifest_path.exists():
        raise SystemExit(f"Run fetch-seasons first for {slug}.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    tasks = []
    total_gids = 0
    for m in manifest:
        if m["status"] != "found":
            continue
        sdir = seasons_dir / m["dir_name"]
        team_html = (sdir / "raw_html" / "team.html").read_text(encoding="utf-8")
        gids = extract_game_ids_from_team_html(team_html)
        total_gids += len(gids)
        gs_dir = sdir / "raw_html" / "gamesheets"
        gs_dir.mkdir(parents=True, exist_ok=True)
        for gid in gids:
            url = f"{ASP_BASE}tnhcGameSheetPrint.aspx?gameid={gid}"
            dest = gs_dir / f"{gid}.html"
            if force or not (dest.exists() and dest.stat().st_size > 200):
                tasks.append((m["season_id"], gid, url, dest))

    print(f"[{slug}] Total game sheets: {total_gids} (to fetch now: {len(tasks)})")
    if not tasks:
        return

    def worker(item):
        sid, gid, url, dest = item
        s = make_session()
        fetched, nbytes = fetch_url(s, url, dest, force=force)
        if fetched:
            time.sleep(0.05)
        return sid, gid, nbytes

    done = 0
    errors = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(worker, t): t for t in tasks}
        for fut in concurrent.futures.as_completed(futs):
            t = futs[fut]
            try:
                sid, gid, nbytes = fut.result()
                done += 1
                if done % 40 == 0 or done == len(tasks):
                    print(f"  [{slug}] Fetched {done}/{len(tasks)} (last: {sid} game {gid}, {nbytes}B)")
            except Exception as e:
                errors.append((t[0], t[1], str(e)))
                print(f"  ERROR [{slug}] {t[0]} game {t[1]}: {e}", file=sys.stderr)

    print(f"Done fetch-gamesheets [{slug}]: {done} succeeded, {len(errors)} errors.")
    if errors:
        sys.exit(1)


# ---------------------------------------------------------------------------
# Parsing functions (100% offline from raw_html/)
# ---------------------------------------------------------------------------

def parse_team_page(html: str, season_id: str, target_team_id: int, is_target) -> dict:
    soup = BeautifulSoup(html, "lxml")

    league = None
    day_of_week = None
    h3 = soup.find("h3")
    if h3:
        h3_txt = clean_text(h3.get_text(" "))
        left = h3_txt.split("|")[0].strip()
        if " - " in left:
            league, day_of_week = [x.strip() for x in left.split(" - ", 1)]
        else:
            league = left

    skaters = []
    t_pl = soup.find("table", id="ContentPlaceHolder2_GridViewPlayer")
    if t_pl:
        for tr in t_pl.find_all("tr")[1:]:
            tds = tr.find_all("td")
            if len(tds) < 7:
                continue
            skaters.append({
                "season_id": season_id,
                "team_id": target_team_id,
                "jersey": clean_text(tds[0].get_text(" ")),
                "player_name": clean_text(tds[1].get_text(" ")),
                "gp": to_int(tds[2].get_text(" ")),
                "g": to_int(tds[3].get_text(" ")),
                "a": to_int(tds[4].get_text(" ")),
                "pts": to_int(tds[5].get_text(" ")),
                "pim": to_int(tds[6].get_text(" ")),
            })

    goalies = []
    t_g = soup.find("table", id="ContentPlaceHolder2_GridViewGoaltender")
    if t_g:
        for tr in t_g.find_all("tr")[1:]:
            tds = tr.find_all("td")
            if len(tds) < 6:
                continue
            goalies.append({
                "season_id": season_id,
                "team_id": target_team_id,
                "jersey": clean_text(tds[0].get_text(" ")),
                "player_name": clean_text(tds[1].get_text(" ")),
                "gp": to_int(tds[2].get_text(" ")),
                "ga": to_int(tds[3].get_text(" ")),
                "gaa": to_float(tds[4].get_text(" ")),
                "sho": to_int(tds[5].get_text(" ")),
            })

    standings = []
    t_st = soup.find("table", id="ContentPlaceHolder2_GridViewTeamPos")
    if t_st:
        for tr in t_st.find_all("tr")[1:]:
            tds = tr.find_all("td")
            if len(tds) < 10:
                continue
            tid = extract_team_id(tds[1])
            tname = clean_text(tds[1].get_text(" "))
            gf = to_int(tds[6].get_text(" "))
            ga = to_int(tds[7].get_text(" "))
            diff = to_int(tds[10].get_text(" ")) if len(tds) > 10 else (gf - ga if gf is not None and ga is not None else None)
            standings.append({
                "season_id": season_id,
                "pos": to_int(tds[0].get_text(" ")),
                "team_id": tid,
                "team_name": tname,
                "is_blue_devils": is_target(tid, tname),
                "gp": to_int(tds[2].get_text(" ")),
                "w": to_int(tds[3].get_text(" ")),
                "l": to_int(tds[4].get_text(" ")),
                "t": to_int(tds[5].get_text(" ")),
                "gf": gf,
                "ga": ga,
                "pts": to_int(tds[8].get_text(" ")),
                "pim": to_int(tds[9].get_text(" ")),
                "diff": diff,
            })

    schedule = []
    t_sc = soup.find("table", id="ContentPlaceHolder2_GridViewScheduleScore")
    if t_sc:
        for tr in t_sc.find_all("tr")[1:]:
            tds = tr.find_all("td")
            if len(tds) < 7:
                continue
            date_raw = clean_text(tds[0].get_text(" "))
            time_raw = clean_text(tds[1].get_text(" "))
            rink = clean_text(tds[2].get_text(" "))
            home_id = extract_team_id(tds[3])
            home_team = clean_text(tds[3].get_text(" "))
            home_score = to_int(tds[4].get_text(" "))
            away_id = extract_team_id(tds[5])
            away_team = clean_text(tds[5].get_text(" "))
            away_score = to_int(tds[6].get_text(" "))
            gid = extract_game_id(tr)
            schedule.append({
                "game_id": gid,
                "season_id": season_id,
                "date_raw": date_raw,
                "date_iso": infer_schedule_date_iso(date_raw, season_id),
                "time_raw": time_raw,
                "rink": rink,
                "home_team_id": home_id,
                "home_team": home_team,
                "home_score": home_score,
                "away_team_id": away_id,
                "away_team": away_team,
                "away_score": away_score,
            })

    return {
        "league": league,
        "day_of_week": day_of_week,
        "skaters": skaters,
        "goalies": goalies,
        "standings": standings,
        "schedule": schedule,
    }


def parse_division_page(html: str, season_id: str) -> dict:
    soup = BeautifulSoup(html, "lxml")

    div_schedule = []
    t_sc = soup.find("table", id="ContentPlaceHolder2_GridViewScheduleScore")
    if t_sc:
        for tr in t_sc.find_all("tr")[1:]:
            tds = tr.find_all("td")
            if len(tds) < 7:
                continue
            date_raw = clean_text(tds[0].get_text(" "))
            div_schedule.append({
                "season_id": season_id,
                "game_id": extract_game_id(tr),
                "date_raw": date_raw,
                "date_iso": infer_schedule_date_iso(date_raw, season_id),
                "time_raw": clean_text(tds[1].get_text(" ")),
                "rink": clean_text(tds[2].get_text(" ")),
                "home_team_id": extract_team_id(tds[3]),
                "home_team": clean_text(tds[3].get_text(" ")),
                "home_score": to_int(tds[4].get_text(" ")),
                "away_team_id": extract_team_id(tds[5]),
                "away_team": clean_text(tds[5].get_text(" ")),
                "away_score": to_int(tds[6].get_text(" ")),
                "status": clean_text(tds[7].get_text(" ")) if len(tds) > 7 else None,
            })

    skater_leaders = []
    t_pl = soup.find("table", id="ContentPlaceHolder2_GridViewPlayer")
    if t_pl:
        for tr in t_pl.find_all("tr")[1:]:
            tds = tr.find_all("td")
            if len(tds) < 9:
                continue
            skater_leaders.append({
                "season_id": season_id,
                "pos": to_int(tds[0].get_text(" ")),
                "player_name": clean_text(tds[1].get_text(" ")),
                "jersey": clean_text(tds[2].get_text(" ")),
                "team_id": extract_team_id(tds[3]),
                "team_name": clean_text(tds[3].get_text(" ")),
                "gp": to_int(tds[4].get_text(" ")),
                "g": to_int(tds[5].get_text(" ")),
                "a": to_int(tds[6].get_text(" ")),
                "pts": to_int(tds[7].get_text(" ")),
                "pim": to_int(tds[8].get_text(" ")),
            })

    goalie_leaders = []
    t_g = soup.find("table", id="ContentPlaceHolder2_GridViewGoalie")
    if t_g:
        for tr in t_g.find_all("tr")[1:]:
            tds = tr.find_all("td")
            if len(tds) < 8:
                continue
            goalie_leaders.append({
                "season_id": season_id,
                "pos": to_int(tds[0].get_text(" ")),
                "player_name": clean_text(tds[1].get_text(" ")),
                "jersey": clean_text(tds[2].get_text(" ")),
                "team_id": extract_team_id(tds[3]),
                "team_name": clean_text(tds[3].get_text(" ")),
                "gp": to_int(tds[4].get_text(" ")),
                "ga": to_int(tds[5].get_text(" ")),
                "gaa": to_float(tds[6].get_text(" ")),
                "sho": to_int(tds[7].get_text(" ")),
            })

    penalty_leaders = []
    t_pn = soup.find("table", id="ContentPlaceHolder2_GridViewPNLT")
    if t_pn:
        for tr in t_pn.find_all("tr")[1:]:
            tds = tr.find_all("td")
            if len(tds) < 6:
                continue
            penalty_leaders.append({
                "season_id": season_id,
                "pos": to_int(tds[0].get_text(" ")),
                "player_name": clean_text(tds[1].get_text(" ")),
                "jersey": clean_text(tds[2].get_text(" ")),
                "team_id": extract_team_id(tds[3]),
                "team_name": clean_text(tds[3].get_text(" ")),
                "gp": to_int(tds[4].get_text(" ")),
                "pim": to_int(tds[5].get_text(" ")),
            })

    return {
        "schedule": div_schedule,
        "leaders": {
            "skaters": skater_leaders,
            "goalies": goalie_leaders,
            "penalties": penalty_leaders,
        },
    }


def _strip_prefix(text: str, prefix: str) -> str:
    t = clean_text(text)
    if t.lower().startswith(prefix.lower()):
        return t[len(prefix):].strip()
    return t


def _norm_jersey(j: str | None) -> str:
    return clean_text(j).upper()


def parse_gamesheet_html(html: str, game_id: int, fallback_home_jmap: dict | None = None, fallback_away_jmap: dict | None = None) -> dict:
    soup = BeautifulSoup(html, "lxml")

    def get_id_text(eid: str) -> str:
        el = soup.find(id=eid)
        return clean_text(el.get_text(" ")) if el else ""

    date_raw = get_id_text("lblGameDate")
    home_team = _strip_prefix(get_id_text("lblHomeTeamName"), "Home:")
    away_team = _strip_prefix(get_id_text("lblVisitorTeamName"), "Away:")
    home_goalie = _strip_prefix(get_id_text("lblHomeGoalie"), "Goalie:") or None
    away_goalie = _strip_prefix(get_id_text("lblVisitorGoalie"), "Goalie:") or None
    ref1 = _strip_prefix(get_id_text("lblReferee1"), "Ref:") or None
    ref2 = _strip_prefix(get_id_text("lblReferee2"), "Ref:") or None

    def parse_roster(tid: str) -> list[dict]:
        t = soup.find("table", id=tid)
        if not t:
            return []
        rows = []
        for tr in t.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) != 6:
                continue
            first = clean_text(tds[0].get_text(" "))
            second = clean_text(tds[1].get_text(" "))
            if first == "#" and second == "Name":
                continue
            if not first and not second:
                continue
            rows.append({
                "jersey": first,
                "player_name": second,
                "g": to_int(tds[2].get_text(" ")) or 0,
                "a": to_int(tds[3].get_text(" ")) or 0,
                "pts": to_int(tds[4].get_text(" ")) or 0,
                "pim": to_int(tds[5].get_text(" ")) or 0,
            })
        return rows

    home_roster = parse_roster("grdHomeRoster")
    away_roster = parse_roster("grdVisitorRoster")

    home_jmap = {_norm_jersey(p["jersey"]): p["player_name"] for p in home_roster if p["jersey"]}
    away_jmap = {_norm_jersey(p["jersey"]): p["player_name"] for p in away_roster if p["jersey"]}
    if not home_jmap and fallback_home_jmap:
        home_jmap = dict(fallback_home_jmap)
    if not away_jmap and fallback_away_jmap:
        away_jmap = dict(fallback_away_jmap)

    def resolve_jersey(jmap: dict, jersey: str) -> str | None:
        key = _norm_jersey(jersey)
        if not key:
            return None
        if key in jmap:
            return jmap[key]
        if key.isdigit() and key != "00":
            stripped = str(int(key))
            if stripped in jmap:
                return jmap[stripped]
        return None

    def parse_scoring(tid: str, jmap: dict) -> list[dict]:
        t = soup.find("table", id=tid)
        if not t:
            return []
        rows = []
        for tr in t.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) != 5:
                continue
            c0 = clean_text(tds[0].get_text(" "))
            c1 = clean_text(tds[1].get_text(" "))
            if c0 == "Per" and c1 == "Time":
                continue
            scorer_j = clean_text(tds[2].get_text(" "))
            a1_j = clean_text(tds[3].get_text(" ")) or None
            a2_j = clean_text(tds[4].get_text(" ")) or None
            if not c0 and not c1 and not scorer_j:
                continue
            rows.append({
                "period": c0,
                "time_remaining": c1,
                "scorer_jersey": scorer_j,
                "assist1_jersey": a1_j,
                "assist2_jersey": a2_j,
                "scorer_name": resolve_jersey(jmap, scorer_j),
                "assist1_name": resolve_jersey(jmap, a1_j) if a1_j else None,
                "assist2_name": resolve_jersey(jmap, a2_j) if a2_j else None,
            })
        return rows

    def parse_penalties(tid: str, jmap: dict) -> list[dict]:
        t = soup.find("table", id=tid)
        if not t:
            return []
        rows = []
        for tr in t.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) != 5:
                continue
            c0 = clean_text(tds[0].get_text(" "))
            c1 = clean_text(tds[1].get_text(" "))
            if c0 == "Per" and c1 == "Time":
                continue
            pj = clean_text(tds[2].get_text(" "))
            pim_val = to_int(tds[3].get_text(" "))
            infraction = clean_text(tds[4].get_text(" "))
            if not c0 and not c1 and not pj and not infraction:
                continue
            rows.append({
                "period": c0,
                "time_remaining": c1,
                "player_jersey": pj,
                "player_name": resolve_jersey(jmap, pj),
                "pim": pim_val or 0,
                "infraction": infraction,
            })
        return rows

    return {
        "game_id": game_id,
        "league_banner": get_id_text("lblLeague"),
        "date_raw": date_raw,
        "date_iso": parse_gamesheet_date_iso(date_raw),
        "time_raw": get_id_text("lblScheduleTime"),
        "rink": get_id_text("lblLocation"),
        "status": get_id_text("lblGameStatus"),
        "ref1": ref1,
        "ref2": ref2,
        "home_team": home_team,
        "home_score": to_int(get_id_text("lblHomeScore")),
        "home_goalie": home_goalie,
        "away_team": away_team,
        "away_score": to_int(get_id_text("lblVisitorScore")),
        "away_goalie": away_goalie,
        "home_roster": home_roster,
        "away_roster": away_roster,
        "home_scoring": parse_scoring("grdHomeScoring", home_jmap),
        "away_scoring": parse_scoring("grdVisitorScoring", away_jmap),
        "home_penalties": parse_penalties("grdHomePenalties", home_jmap),
        "away_penalties": parse_penalties("grdVisitorPenalties", away_jmap),
    }


def _compute_result(team_score: int | None, opp_score: int | None, is_ot: bool = False) -> str | None:
    if team_score is None or opp_score is None:
        return None
    if team_score > opp_score:
        return "W"
    if team_score < opp_score:
        return "OTL" if is_ot else "L"
    return "T"


def parse_playoff_rr(soup: BeautifulSoup, season_id: str, is_target) -> dict:
    title_el = soup.find(id="ContentPlaceHolder2_LabelDivisionName")
    title = clean_text(title_el.get_text(" ")) if title_el else ""

    groups_standings = {}
    for gname, tid in [("Group A", "ContentPlaceHolder2_GridViewGroupAStanding"),
                       ("Group B", "ContentPlaceHolder2_GridViewGroupBStanding")]:
        t = soup.find("table", id=tid)
        if not t:
            continue
        rows = []
        for tr in t.find_all("tr")[1:]:
            tds = tr.find_all("td")
            if len(tds) < 10:
                continue
            team_id = extract_team_id(tds[1])
            team_name = clean_text(tds[1].get_text(" "))
            gf = to_int(tds[6].get_text(" "))
            ga = to_int(tds[7].get_text(" "))
            diff = to_int(tds[10].get_text(" ")) if len(tds) > 10 else (gf - ga if gf is not None and ga is not None else None)
            rows.append({
                "season_id": season_id,
                "group_name": gname,
                "pos": to_int(tds[0].get_text(" ")),
                "team_id": team_id,
                "team_name": team_name,
                "is_blue_devils": is_target(team_id, team_name),
                "gp": to_int(tds[2].get_text(" ")),
                "w": to_int(tds[3].get_text(" ")),
                "l": to_int(tds[4].get_text(" ")),
                "otl": to_int(tds[5].get_text(" ")),
                "gf": gf,
                "ga": ga,
                "pts": to_int(tds[8].get_text(" ")),
                "pim": to_int(tds[9].get_text(" ")),
                "diff": diff,
            })
        groups_standings[gname] = rows

    slot_meta = {
        "1A": ("Group A Round Robin", "1A"),
        "1B": ("Group A Round Robin", "1B"),
        "1C": ("Group A Round Robin", "1C"),
        "2A": ("Group B Round Robin", "2A"),
        "2B": ("Group B Round Robin", "2B"),
        "2C": ("Group B Round Robin", "2C"),
        "Semi1": ("Semi-Final", "Semi 1"),
        "Semi2": ("Semi-Final", "Semi 2"),
        "Final": ("Final", "Final"),
    }

    games = []
    for div in soup.find_all("div", id=re.compile(r"ContentPlaceHolder2_WebUserControlRRCell(.+)_PanelTeams")):
        m = re.search(r"WebUserControlRRCell(.+)_PanelTeams", div["id"])
        if not m:
            continue
        code = m.group(1)
        prefix = f"ContentPlaceHolder2_WebUserControlRRCell{code}_"
        stage, slot = slot_meta.get(code, ("Playoff", code))

        hl_home = soup.find(id=f"{prefix}HyperLinkHomeTeam")
        hl_away = soup.find(id=f"{prefix}HyperLinkAwayTeam")
        sc_home = soup.find(id=f"{prefix}LabelHomeScore")
        sc_away = soup.find(id=f"{prefix}LabelAwayScore")
        lbl_place = soup.find(id=f"{prefix}LabelPlace")
        lbl_dt = soup.find(id=f"{prefix}LabelDateTime")
        lbl_rink = soup.find(id=f"{prefix}LabelRink")

        home_team = clean_text(hl_home.get_text(" ")) if hl_home else ""
        away_team = clean_text(hl_away.get_text(" ")) if hl_away else ""
        home_id = extract_team_id(hl_home)
        away_id = extract_team_id(hl_away)
        hs, hs_ot = parse_score_and_ot(sc_home.get_text(" ") if sc_home else "")
        as_, as_ot = parse_score_and_ot(sc_away.get_text(" ") if sc_away else "")
        is_ot = hs_ot or as_ot

        t_home = is_target(home_id, home_team)
        t_away = is_target(away_id, away_team)
        involves = t_home or t_away
        res = None
        if t_home:
            res = _compute_result(hs, as_, is_ot)
        elif t_away:
            res = _compute_result(as_, hs, is_ot)

        games.append({
            "season_id": season_id,
            "playoff_format": "round_robin",
            "bracket_or_stage": stage,
            "game_slot": slot,
            "date_raw": clean_text(lbl_dt.get_text(" ")) if lbl_dt else "",
            "rink": clean_text(lbl_rink.get_text(" ")) if lbl_rink else "",
            "home_team_id": home_id,
            "home_team": home_team,
            "home_score": hs,
            "away_team_id": away_id,
            "away_team": away_team,
            "away_score": as_,
            "is_ot": is_ot,
            "matchup_label": clean_text(lbl_place.get_text(" ")) if lbl_place else "",
            "involves_blue_devils": involves,
            "is_team_home": t_home,
            "bd_result": res,
        })

    return {
        "format": "round_robin",
        "title": title,
        "groups_standings": groups_standings,
        "games": games,
    }


def _extract_lose2_team_cell(td) -> tuple[int | None, str, str]:
    tid = extract_team_id(td)
    a = td.find("a")
    full_txt = clean_text(td.get_text(" "))
    if a:
        team_name = clean_text(a.get_text(" "))
        seed_label = clean_text(full_txt.replace(team_name, "", 1))
    else:
        team_name = ""
        seed_label = full_txt
    return tid, team_name, seed_label


def parse_playoff_lose2(soup: BeautifulSoup, season_id: str, is_target) -> dict:
    title_el = soup.find(id="ContentPlaceHolder2_LabelDivisionName")
    title = clean_text(title_el.get_text(" ")) if title_el else ""

    brackets = []
    all_games = []

    for pid, default_label in [("ContentPlaceHolder2_PanelGroup1", "Main Bracket"),
                               ("ContentPlaceHolder2_PanelGroup2", "B Division")]:
        panel = soup.find(id=pid)
        if not panel:
            continue
        lbl_span = panel.find("span", id=re.compile(r"LabelDivision[AB]"))
        bracket_name = clean_text(lbl_span.get_text(" ")) if lbl_span else default_label
        table = panel.find("table")
        if not table:
            continue

        headers = [clean_text(th.get_text(" ")) for th in table.find_all("th")]
        tbody = table.find("tbody") or table
        trs = tbody.find_all("tr")
        grid = [tr.find_all("td") for tr in trs]

        def cell_at(r: int, c: int):
            if 0 <= r < len(grid) and 0 <= c < len(grid[r]):
                return grid[r][c]
            return None

        bracket_games = []
        for r, row in enumerate(grid):
            for c, td in enumerate(row):
                sp = td.find("span", style=re.compile(r"border", re.I))
                if not sp:
                    continue
                gnum = clean_text(sp.get_text(" "))
                if not gnum.isdigit():
                    continue
                if c == 0:
                    continue

                info_td = cell_at(r, c - 1)
                date_raw = ""
                rink = ""
                if info_td:
                    parts = [clean_text(x) for x in info_td.stripped_strings]
                    if len(parts) >= 2:
                        date_raw, rink = parts[0], " ".join(parts[1:])
                    elif len(parts) == 1:
                        date_raw = parts[0]

                top_r = None
                for rr in range(r - 1, -1, -1):
                    t_td = cell_at(rr, c - 1)
                    s_td = cell_at(rr, c)
                    if t_td and clean_text(t_td.get_text(" ")) and s_td and s_td.find("div"):
                        top_r = rr
                        break
                    if t_td and clean_text(t_td.get_text(" ")) and (t_td.find("p") or "(" in t_td.get_text()):
                        if not (s_td and s_td.find("span", style=re.compile(r"border", re.I))):
                            top_r = rr
                            break

                bot_r = None
                for rr in range(r + 1, len(grid)):
                    t_td = cell_at(rr, c - 1)
                    s_td = cell_at(rr, c)
                    if t_td and clean_text(t_td.get_text(" ")) and s_td and s_td.find("div"):
                        bot_r = rr
                        break
                    if t_td and clean_text(t_td.get_text(" ")) and (t_td.find("p") or "(" in t_td.get_text() or "winner" in t_td.get_text().lower()):
                        if not (s_td and s_td.find("span", style=re.compile(r"border", re.I))):
                            bot_r = rr
                            break

                t1_id, t1_name, t1_seed = _extract_lose2_team_cell(cell_at(top_r, c - 1)) if top_r is not None else (None, "", "")
                t2_id, t2_name, t2_seed = _extract_lose2_team_cell(cell_at(bot_r, c - 1)) if bot_r is not None else (None, "", "")

                s1_td = cell_at(top_r, c) if top_r is not None else None
                s2_td = cell_at(bot_r, c) if bot_r is not None else None
                s1, s1_ot = parse_score_and_ot(s1_td.get_text(" ") if s1_td else "")
                s2, s2_ot = parse_score_and_ot(s2_td.get_text(" ") if s2_td else "")
                is_ot = s1_ot or s2_ot

                round_idx = (c - 1) // 2
                round_label = headers[round_idx] if round_idx < len(headers) else f"Round {round_idx + 1}"

                t1_hit = is_target(t1_id, t1_name)
                t2_hit = is_target(t2_id, t2_name)
                involves = t1_hit or t2_hit
                res = None
                if t1_hit:
                    res = _compute_result(s1, s2, is_ot)
                elif t2_hit:
                    res = _compute_result(s2, s1, is_ot)

                played = (s1 is not None and s2 is not None)
                matchup_label = " vs ".join([x for x in [t1_seed, t2_seed] if x])

                bracket_games.append({
                    "season_id": season_id,
                    "playoff_format": "lose2",
                    "bracket_or_stage": f"{bracket_name} - {round_label}",
                    "game_slot": f"Game {gnum}",
                    "game_number": int(gnum),
                    "date_raw": date_raw,
                    "rink": rink,
                    "home_team_id": t1_id,
                    "home_team": t1_name,
                    "home_score": s1,
                    "away_team_id": t2_id,
                    "away_team": t2_name,
                    "away_score": s2,
                    "is_ot": is_ot,
                    "played": played,
                    "matchup_label": matchup_label,
                    "involves_blue_devils": involves,
                    "is_team_home": t1_hit,
                    "bd_result": res,
                })

        bracket_games.sort(key=lambda g: g["game_number"])
        brackets.append({
            "bracket_name": bracket_name,
            "rounds": headers,
            "games": bracket_games,
        })
        all_games.extend(bracket_games)

    return {
        "format": "lose2",
        "title": title,
        "brackets": brackets,
        "games": all_games,
    }


def parse_playoff_page(path: Path, playoff_type: str | None, season_id: str, is_target) -> dict:
    if not playoff_type or not path.exists():
        return {
            "format": "none",
            "title": "",
            "games": [],
            "blue_devils_games": [],
            "blue_devils_record": {"gp": 0, "w": 0, "l": 0, "otl": 0, "t": 0, "gf": 0, "ga": 0},
        }
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "lxml")
    if playoff_type == "round_robin":
        res = parse_playoff_rr(soup, season_id, is_target)
    elif playoff_type == "lose2":
        res = parse_playoff_lose2(soup, season_id, is_target)
    else:
        # Try RR or Lose2 auto-detection as fallback
        if soup.find("div", id=re.compile(r"WebUserControlRRCell")):
            res = parse_playoff_rr(soup, season_id, is_target)
        elif soup.find(id="ContentPlaceHolder2_PanelGroup1"):
            res = parse_playoff_lose2(soup, season_id, is_target)
        else:
            res = {"format": playoff_type, "title": "", "games": []}

    team_games = [g for g in res["games"] if g["involves_blue_devils"] and g["home_score"] is not None and g["away_score"] is not None]
    w = sum(1 for g in team_games if g["bd_result"] == "W")
    l = sum(1 for g in team_games if g["bd_result"] == "L")
    otl = sum(1 for g in team_games if g["bd_result"] == "OTL")
    t = sum(1 for g in team_games if g["bd_result"] == "T")
    gf = 0
    ga = 0
    for g in team_games:
        t_home = bool(g.get("is_team_home")) or is_target(g["home_team_id"], g["home_team"])
        gf += g["home_score"] if t_home else g["away_score"]
        ga += g["away_score"] if t_home else g["home_score"]

    res["blue_devils_games"] = team_games
    res["blue_devils_record"] = {"gp": len(team_games), "w": w, "l": l, "otl": otl, "t": t, "gf": gf, "ga": ga}
    return res


def parse_team(team_cfg: dict):
    slug = team_cfg["slug"]
    team_root = TEAMS_DIR / slug
    seasons_dir = team_root / "seasons"
    manifest_path = team_root / "fetch_manifest.json"
    if not manifest_path.exists():
        raise SystemExit(f"Run fetch-seasons first for {slug}.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    parsed_cnt = 0
    total_gs = 0
    for m in manifest:
        if m["status"] != "found":
            continue
        sid = m["season_id"]
        sdir = seasons_dir / m["dir_name"]
        raw_dir = sdir / "raw_html"
        target_team_id = m["team_id"]
        is_target = build_team_matcher(team_cfg, target_team_id, m.get("team_name"))

        team_data = parse_team_page((raw_dir / "team.html").read_text(encoding="utf-8"), sid, target_team_id, is_target)
        div_html_path = raw_dir / "division.html"
        div_data = (
            parse_division_page(div_html_path.read_text(encoding="utf-8"), sid)
            if div_html_path.exists()
            else {"schedule": [], "leaders": {"skaters": [], "goalies": [], "penalties": []}}
        )
        po_data = parse_playoff_page(raw_dir / "playoff.html", m.get("playoff_type"), sid, is_target)

        game_logs = []
        game_logs_flat = []
        player_game_logs_flat = []
        gs_count = 0

        # Fallback jersey map from team season roster (for 2008-09 sheets without grdHomeRoster/grdVisitorRoster)
        season_jmap = {_norm_jersey(p["jersey"]): p["player_name"] for p in team_data["skaters"] if p.get("jersey")}

        for sched in team_data["schedule"]:
            gid = sched["game_id"]
            is_team_home = is_target(sched["home_team_id"], sched["home_team"])
            gs = None
            if gid is not None:
                gs_path = raw_dir / "gamesheets" / f"{gid}.html"
                if gs_path.exists():
                    gs = parse_gamesheet_html(
                        gs_path.read_text(encoding="utf-8"),
                        gid,
                        fallback_home_jmap=season_jmap if is_team_home else None,
                        fallback_away_jmap=season_jmap if not is_team_home else None,
                    )
                    gs_count += 1

            is_bye = ("bye" in (sched["rink"] or "").lower())

            home_score = gs["home_score"] if (gs and gs["home_score"] is not None) else sched["home_score"]
            away_score = gs["away_score"] if (gs and gs["away_score"] is not None) else sched["away_score"]
            home_team = sched["home_team"] or (gs["home_team"] if gs else "")
            away_team = sched["away_team"] or (gs["away_team"] if gs else "")

            opp_id = sched["away_team_id"] if is_team_home else sched["home_team_id"]
            opp_name = away_team if is_team_home else home_team
            team_score = home_score if is_team_home else away_score
            opp_score = away_score if is_team_home else home_score

            if is_bye:
                result = "BYE"
                status = "Bye Week"
            elif team_score is not None and opp_score is not None:
                result = _compute_result(team_score, opp_score)
                status = gs["status"] if (gs and gs["status"]) else "Final"
            else:
                result = "UNPLAYED"
                status = "Unplayed/Cancelled"

            date_iso = (gs["date_iso"] if gs and gs["date_iso"] else sched["date_iso"])
            date_raw = (gs["date_raw"] if gs and gs["date_raw"] else sched["date_raw"])
            time_raw = (gs["time_raw"] if gs and gs["time_raw"] else sched["time_raw"])
            rink = (gs["rink"] if gs and gs["rink"] else sched["rink"])
            home_goalie = gs["home_goalie"] if gs else None
            away_goalie = gs["away_goalie"] if gs else None
            team_goalie = home_goalie if is_team_home else away_goalie

            full_game = {
                "game_id": gid,
                "season_id": sid,
                "date_iso": date_iso,
                "date_raw": date_raw,
                "time_raw": time_raw,
                "rink": rink,
                "status": status,
                "league_banner": gs["league_banner"] if gs else None,
                "ref1": gs["ref1"] if gs else None,
                "ref2": gs["ref2"] if gs else None,
                "home_team_id": sched["home_team_id"],
                "home_team": home_team,
                "home_score": home_score,
                "away_team_id": sched["away_team_id"],
                "away_team": away_team,
                "away_score": away_score,
                "is_blue_devils_home": is_team_home,
                "opponent_id": opp_id,
                "opponent_name": opp_name,
                "bd_score": team_score,
                "opp_score": opp_score,
                "result": result,
                "home_goalie": home_goalie,
                "away_goalie": away_goalie,
                "bd_goalie": team_goalie,
                "has_gamesheet": gs is not None,
                "home_roster": gs["home_roster"] if gs else [],
                "away_roster": gs["away_roster"] if gs else [],
                "home_scoring": gs["home_scoring"] if gs else [],
                "away_scoring": gs["away_scoring"] if gs else [],
                "home_penalties": gs["home_penalties"] if gs else [],
                "away_penalties": gs["away_penalties"] if gs else [],
            }
            game_logs.append(full_game)

            flat_game = {k: full_game[k] for k in [
                "game_id", "season_id", "date_iso", "date_raw", "time_raw", "rink", "status",
                "home_team_id", "home_team", "home_score", "away_team_id", "away_team", "away_score",
                "is_blue_devils_home", "opponent_id", "opponent_name", "bd_score", "opp_score",
                "result", "bd_goalie", "home_goalie", "away_goalie", "ref1", "ref2", "has_gamesheet"
            ]}
            game_logs_flat.append(flat_game)

            if gs is not None:
                our_roster = gs["home_roster"] if is_team_home else gs["away_roster"]
                for p in our_roster:
                    player_game_logs_flat.append({
                        "game_id": gid,
                        "season_id": sid,
                        "date_iso": date_iso,
                        "opponent_name": opp_name,
                        "result": result,
                        "jersey": p["jersey"],
                        "player_name": p["player_name"],
                        "g": p["g"],
                        "a": p["a"],
                        "pts": p["pts"],
                        "pim": p["pim"],
                    })

        team_st = next((r for r in team_data["standings"] if r["is_blue_devils"]), None)
        po_rec = po_data["blue_devils_record"]
        # If standings exist with gp > 0 OR we have played games with scores, mark played
        played_games_cnt = sum(1 for g in game_logs if g["result"] in ("W", "L", "T"))
        season_status = "played" if ((team_st and (team_st["gp"] or 0) > 0) or played_games_cnt > 0) else "cancelled_no_games"

        metadata = {
            "season_id": sid,
            "dir_name": m["dir_name"],
            "label": m["label"],
            "site_season_label": m.get("site_season_label"),
            "year": m["year"],
            "term": m["term"],
            "source_site": "historical_tnhl",
            "status": season_status,
            "team_slug": slug,
            "display_name": team_cfg["display_name"],
            "era": team_cfg.get("era", "regular"),
            "league_area": team_cfg.get("league_area"),
            "badge_color": team_cfg.get("badge_color"),
            "league": team_data["league"] or team_cfg.get("league_area"),
            "day_of_week": team_data["day_of_week"] or team_cfg.get("day_of_week"),
            "division_id": m["division_id"],
            "division_name": m["division_name"],
            "team_id": target_team_id,
            "team_name": team_cfg["display_name"],
            "raw_team_name": m["team_name"],
            "logo_src": m.get("logo_src"),
            "playoff_format": po_data["format"],
            "regular_season_record": {
                "standing_pos": team_st["pos"] if team_st else None,
                "division_teams": len(team_data["standings"]) if team_data["standings"] else 0,
                "gp": team_st["gp"] if team_st else played_games_cnt,
                "w": team_st["w"] if team_st else sum(1 for g in game_logs if g["result"] == "W"),
                "l": team_st["l"] if team_st else sum(1 for g in game_logs if g["result"] == "L"),
                "t": team_st["t"] if team_st else sum(1 for g in game_logs if g["result"] == "T"),
                "gf": team_st["gf"] if team_st else sum(g["bd_score"] or 0 for g in game_logs if g["result"] in ("W", "L", "T")),
                "ga": team_st["ga"] if team_st else sum(g["opp_score"] or 0 for g in game_logs if g["result"] in ("W", "L", "T")),
                "pts": team_st["pts"] if team_st else 0,
                "pim": team_st["pim"] if team_st else 0,
                "diff": team_st["diff"] if team_st else 0,
            },
            "gamesheets_count": gs_count,
            "playoff_gamesheets_count": 0,
            "playoff_record": po_rec,
            "source_urls": {
                "stats": m.get("stats_url"),
                "team": m.get("team_url"),
                "division": m.get("division_url"),
                "playoff": m.get("playoff_url"),
            },
        }

        write_json(sdir / "metadata.json", metadata)
        write_json(sdir / "team_roster_stats.json", team_data["skaters"])
        write_csv(sdir / "team_roster_stats.csv",
                  ["season_id", "team_id", "jersey", "player_name", "gp", "g", "a", "pts", "pim"],
                  team_data["skaters"])

        write_json(sdir / "team_goalie_stats.json", team_data["goalies"])
        write_csv(sdir / "team_goalie_stats.csv",
                  ["season_id", "team_id", "jersey", "player_name", "gp", "ga", "gaa", "sho"],
                  team_data["goalies"])

        write_json(sdir / "standings.json", team_data["standings"])
        write_csv(sdir / "standings.csv",
                  ["season_id", "pos", "team_id", "team_name", "is_blue_devils", "gp", "w", "l", "t", "gf", "ga", "pts", "pim", "diff"],
                  team_data["standings"])

        write_json(sdir / "division_leaders.json", div_data["leaders"])
        write_json(sdir / "division_schedule.json", div_data["schedule"])

        write_json(sdir / "game_logs.json", game_logs)
        write_csv(sdir / "game_logs.csv", [
            "game_id", "season_id", "date_iso", "date_raw", "time_raw", "rink", "status",
            "home_team_id", "home_team", "home_score", "away_team_id", "away_team", "away_score",
            "is_blue_devils_home", "opponent_id", "opponent_name", "bd_score", "opp_score",
            "result", "bd_goalie", "home_goalie", "away_goalie", "ref1", "ref2", "has_gamesheet"
        ], game_logs_flat)

        write_csv(sdir / "player_game_logs.csv", [
            "game_id", "season_id", "date_iso", "opponent_name", "result",
            "jersey", "player_name", "g", "a", "pts", "pim"
        ], player_game_logs_flat)

        write_json(sdir / "playoff_results.json", po_data)
        write_csv(sdir / "playoff_games.csv", [
            "season_id", "playoff_format", "bracket_or_stage", "game_slot", "date_raw", "rink",
            "home_team_id", "home_team", "home_score", "away_team_id", "away_team", "away_score",
            "is_ot", "matchup_label", "involves_blue_devils", "bd_result"
        ], po_data["games"])

        parsed_cnt += 1
        total_gs += gs_count

    print(f"Parsed [{slug}]: {parsed_cnt} seasons, {total_gs} box scores.")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)

    for cmd_name in ("fetch-seasons", "fetch-gamesheets", "parse", "all"):
        sp = sub.add_parser(cmd_name)
        sp.add_argument("--team", default="all", help="Team slug from config/teams.json, or 'all'")
        if cmd_name in ("fetch-seasons", "fetch-gamesheets", "all"):
            sp.add_argument("--force", action="store_true")
        if cmd_name in ("fetch-gamesheets", "all"):
            sp.add_argument("--workers", type=int, default=6)

    args = p.parse_args()
    cfg = load_config()
    teams = select_teams(cfg, args.team)

    if args.cmd == "fetch-seasons":
        for t in teams:
            fetch_seasons_for_team(t, force=args.force)
    elif args.cmd == "fetch-gamesheets":
        for t in teams:
            fetch_gamesheets_for_team(t, force=args.force, workers=args.workers)
    elif args.cmd == "parse":
        for t in teams:
            parse_team(t)
    elif args.cmd == "all":
        for t in teams:
            fetch_seasons_for_team(t, force=args.force)
            fetch_gamesheets_for_team(t, force=args.force, workers=args.workers)
            parse_team(t)


if __name__ == "__main__":
    main()
