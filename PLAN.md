# Implementation Plan — Beer League Career Hub & Historical Team Dashboards

## Goal Description
Build a single static repository and GitHub Pages site (`~/dev/beer-league-career` → `https://lselorio.github.io/beer-league-career/`) that:
1. Permanently archives and builds full interactive **team dashboards** powered by one shared, themeable frontend (`docs/team-app/`):
   - **`/randy-savages/`** — **The Randy Savages** (`Summer 2014` – `Winter 2019-20`, 12 seasons, Toronto 416 Sun)
   - **`/tar-heels/`** — **Tar Heels** (`Summer 2011` – `Summer 2017`, 13 seasons, Brampton 905 Thu — complete True North run prior to ASHL)
   - **`/peter-griffins/`** — **Peter Griffins** (`Winter 2010-11` & `Winter 2012-13`, 2 Lowell seasons, Toronto 416 Sun)
   - **`/beginner/`** — **Beginner League Teams** grouped dashboard covering **Old Knights** (`2008-09`, Brampton 905 Mon Gilmour Beginners), **Brampton Ice Dogs** (`2009-10`, Brampton 905 Mon Gilmour Beginners — Blue Devils precursor, kept separate), and **True North Predators** (`2013-14`, Toronto 416 Salming Beginner)
2. Unifies your complete **7-team personal hockey career** (`Winter 2008-09` through `Winter 2026-27+`, 18+ years across Brampton 905 & Toronto 416) into a top-level **Career Hub** (`https://lselorio.github.io/beer-league-career/`).
3. Leaves `~/dev/tnhl_bluedevils` (`tnhl-bluedevils-stats`) untouched and syncs automatically with it every Thursday morning via GitHub Actions.

---

## Verified Historical Roster & Discovery Summary

Every single team below was verified live on `https://histroricalstats.truenorthhockey.com` with `Lowell Selorio` confirmed on the actual team roster and `tnhcGameSheetPrint.aspx` box scores confirmed intact back to **Winter 2008-09**:

| Dashboard Group | Team | League (`stats_id`) | Seasons | Pinned / Verified `team_id`s | Verified Lowell Entry & Notable Teammates |
|---|---|---|---|---|---|
| **`/beginner/`** | **Old Knights** | 905 Mon (`2`) — `Gilmour Beginners` | `200809` (1) | `13085` | `#9 Lowell Selorio` (`0G 3A 3P`, tied 2nd on team; summary GP column=`0` for whole roster → reconciled from 8 archived box scores) |
| **`/beginner/`** | **Brampton Ice Dogs** | 905 Mon (`2`) — `Gilmour - Beginners` | `200909` (1) | `13815` | `#9 Lowell Selorio` (`6 GP`); founding Blue Devils core (`Chad Pettitt`, `Mario Delgadinho`, `John Costa`, `Robert Rabey`, `Jason Fisico`, `Terry Anstey`, `Allison Hogan`, `Andrew Chung`, `Allan MacDonald`) |
| **`/beginner/`** | **True North Predators** | 416 (`1`) — `Salming - Beginner` | `201309` (1) | `16571` | `#3 Lowell Selorio` (`7 GP, 3G 0A 3P`, co-team leader); with BD teammates `Scott Misirlis`, `Gary Chang`, `Lemann Fung` |
| **`/peter-griffins/`** | **Peter Griffins** | 416 Sun (`1`) — `Nesterenko`, `Primeau` | `201009`, `201209` (2) | `14267`, `15810` | `#21` (`14 GP, 2G 2A 4P, 2 PIM`) & `#8` (`13 GP, 1G 1A 2P, 0 PIM`) — pinned to the 2 seasons Lowell played only |
| **`/tar-heels/`** | **Tar Heels** | 905 Thu (`2`) | `201105`–`201705` (13) | `14570`–`18828` | Complete 13-season True North franchise history (`#9 Lowell Selorio` verified) |
| **`/randy-savages/`** | **The Randy Savages** | 416 Sun (`1`) | `201405`–`201909` (12) | `16612`–`20763` | `Randy Savages` (`201405`) + `The Randy Savages` (`201409`–`201909`); `#9 Lowell Selorio` verified |
| **External Link** | **Blue Devils** *(active)* | 905 Wed (`2` + new site) | `201005`–`202609+` (30+) | Synced from `tnhl-bluedevils-stats` | Live weekly auto-sync; zero duplicate scraping |

---

## Architecture Overview

```mermaid
flowchart TD
    HIST["histroricalstats.truenorthhockey.com<br/>(One-Time Scrape: 6 Defunct Teams / 30 Seasons)"] --> SCRAPE["scripts/scrape_historical_team.py"]
    SCRAPE --> RAW["data/teams/&lt;slug&gt;/seasons/*<br/>(Raw HTML + Parsed JSON/CSV)"]
    RAW --> TDB["scripts/build_team_db.py<br/>-> data/teams/&lt;slug&gt;/&lt;slug&gt;.sqlite"]
    TDB --> TEXP["scripts/export_team_dashboard.py<br/>-> docs/&lt;dashboard&gt;/data/*.json"]

    BD["Blue Devils Repo<br/>(Local ../tnhl_bluedevils or GitHub Thu 9:30 AM)"] --> CDB["scripts/build_career_db.py<br/>-> data/career.sqlite"]
    TDB --> CDB
    CDB --> CEXP["scripts/export_career_dashboard.py<br/>-> docs/data/career.json"]

    TEXP --> PAGES["GitHub Pages: lselorio.github.io/beer-league-career/"]
    CEXP --> PAGES
    SHARED["docs/team-app/<br/>(1 Shared Themeable Team UI)"] --> PAGES
```

---

## Proposed Directory Structure & Changes (`~/dev/beer-league-career/`)

### 1. Configuration Registry
#### [NEW] `config/teams.json`
Single declarative registry defining:
- **6 historical team archives** (`knights`, `ice-dogs`, `predators`, `peter-griffins`, `tar-heels`, `randy-savages`), each with `stats_id`, `display_name`, `dashboard_group` (`beginner` for the 3 beginner teams; own slug for the other 3), pinned `season_team_ids` or `match_patterns`, and approved accent theme:
  - **The Randy Savages:** Purple & Gold (`#9333ea` / `#f59e0b`)
  - **Tar Heels:** Carolina Blue & White (`#56a0d3` / `#e2e8f0`)
  - **Peter Griffins:** Forest Green & Gold (`#16a34a` / `#eab308`)
  - **Beginner League Group (`/beginner/`):** Ice Blue & Silver (`#38bdf8` / `#94a3b8`) with per-team color badges for Old Knights, Brampton Ice Dogs, and True North Predators
- **Blue Devils live source:** local path `../tnhl_bluedevils/data/bluedevils.sqlite` + GitHub raw URL `https://raw.githubusercontent.com/lselorio/tnhl-bluedevils-stats/main/data/bluedevils.sqlite`.

---

### 2. Reusable Scraper, Team DB Builder & Team Dashboard Exporter
#### [NEW] `scripts/scrape_historical_team.py`
- Parameterized version of `tnhl_bluedevils/scripts/scrape_historical.py` (`--team <slug|all>`).
- Fetches `Stats.aspx`, `Team.aspx`, `Division.aspx`, `Playoffs.aspx`, and every `tnhcGameSheetPrint.aspx` box score into `data/teams/<slug>/seasons/<sid>_<term>/`.
- Supports pinned `season_team_ids` (used for `knights`, `ice-dogs`, `predators`, `peter-griffins`) and regex team discovery (used for `tar-heels` and `randy-savages`).

#### [NEW] `scripts/build_team_db.py`
- Builds per-team SQLite (`data/teams/<slug>/<slug>.sqlite`) AND a combined `data/teams/beginner/beginner.sqlite` (preserving each season's distinct `team_name`: `Old Knights`, `Brampton Ice Dogs`, `True North Predators`).
- Reuses `strip_sub_suffix()` (cleans `- SUB`, `(Sub)`, `- Goalie`, `( Goalie )`, preserves `Default Goal`/`Default Goalie`), case unification, and per-team alias maps.
- **2008-09 GP Reconciliation:** When a season's `Team.aspx` summary table reports `GP = 0` for all players (as on `200809` Old Knights), automatically fills `gp` from `game_player_stats` counts so career GP is accurate.

#### [NEW] `scripts/export_team_dashboard.py`
- Exports `core.json`, `players_detail.json`, `opponents_detail.json`, and `seasons/*.json` into:
  - `docs/randy-savages/data/`
  - `docs/tar-heels/data/`
  - `docs/peter-griffins/data/`
  - `docs/beginner/data/` *(with each season tagged by `team_name`: Old Knights / Brampton Ice Dogs / True North Predators)*
- Includes full dashboard features: Career Skaters & Goalies, Pre-2024 Playoff Goalie aggregate, Best Games (incl. Biggest & Latest Comebacks / Blown Leads for 2012-13+), Mercy Rule, Sin Bin, Franchise Streaks, Splits (Home/Away, Rink, Game Time, Summer vs. Winter, Period State, Division), and All Opponents (Teams, Skaters, Goalies).

---

### 3. Shared Themeable Team Dashboard UI (`docs/team-app/`)
#### [NEW] `docs/team-app/app.js` & `docs/team-app/styles.css`
- Ported cleanly from `tnhl_bluedevils/docs/` with all team names, colors, logos, and data paths driven by `window.TEAM_CONFIG`.
- Automatically hides Blue Devils-specific cards (`#CHAD<GA>`, 2024+ playoff box-score risers when `playoff_boxscores == 0`) while keeping mobile sticky columns, `minmax(0, 1fr)` grids, `{ cache: 'no-cache' }` ETag revalidation, and all interactive modals.
- Includes a `← Career Hub` navigation link back to `../` and (on `/beginner/`) a team filter chip (`All Beginner | Old Knights | Brampton Ice Dogs | True North Predators`).

#### [NEW] 4 Lightweight Entrypoints
- `docs/randy-savages/index.html`
- `docs/tar-heels/index.html`
- `docs/peter-griffins/index.html`
- `docs/beginner/index.html`

---

### 4. Unified 7-Team Personal Career Hub (`docs/index.html`)
#### [NEW] `scripts/build_career_db.py` & `scripts/export_career_dashboard.py`
- Merges all 6 local defunct team databases + live Blue Devils SQLite (`../tnhl_bluedevils/data/bluedevils.sqlite` locally, or fetched from `lselorio/tnhl-bluedevils-stats` on GitHub Actions) into `data/career.sqlite` and exports `docs/data/career.json`.
- **Career Hub sections (`docs/index.html`, `docs/career.js`, `docs/career.css`):**
  - **Career Overview & Franchise Cards:** Total Career GP, G, A, Pts, PPG, PIM, W-L-T in games played, Championships — plus clickable cards for **Blue Devils** (external link), **The Randy Savages**, **Tar Heels**, **Peter Griffins**, and **Beginner Teams** (with individual rows for Knights, Ice Dogs, Predators).
  - **Team-by-Team & Era Breakdown:** Compare stats across all 7 teams (and Beginner vs. Regular eras), plus **416 vs. 905**, **Day of Week (Mon / Wed / Thu / Sun)**, **Winter vs. Summer**, **Rink**, **Game Time**, and **Home vs. Away**.
  - **Season-by-Season Timeline:** Complete sortable table across all ~58 team-seasons (clearly highlighting multi-team simultaneous seasons like playing Wed Blue Devils + Thu Tar Heels + Sun Randy Savages!).
  - **Best Career Games, Streaks & Milestones:** Top Points / Goals / Assists / PIM games, Hat Tricks, Multi-Point Games, longest personal Point & Goal streaks.
  - **Complete Career Game Log, Goal Log & Penalty Log:** Filterable by Team / Season / Reg vs. PO, sortable, clickable to view details.
  - **All-Time Teammates & Chemistry:** Most games played together across *all 7 teams* (highlighting multi-team teammates like Chad Pettitt, Mario Delgadinho, Scott Misirlis, Lemann Fung, etc.!) + top goal/assist linemates (`2012-13+`).
  - **Top Opponents & Goalies Scored On:** Teams and goalies you've lit up the most across both 416 and 905!

---

### 5. Weekly Automatic Sync with Blue Devils
#### [NEW] `.github/workflows/update-career.yml`
- Runs every **Thursday at `14:30 UTC`** (~9:30 AM EST, 30 min after Blue Devils' refresh) + manual `workflow_dispatch`.
- Pulls latest `data/bluedevils.sqlite` from `lselorio/tnhl-bluedevils-stats`, re-runs `build_career_db.py` & `export_career_dashboard.py`, and commits/pushes if anything changed.

---

## Execution Setup Note
Because this chat session's workspace is scoped to `/home/lselorio/dev/tnhl_bluedevils`, **spinning up a fresh `agy` session inside `/home/lselorio/dev/beer-league-career`** is the cleanest way to execute this plan:
1. Run `mkdir -p ~/dev/beer-league-career && cd ~/dev/beer-league-career && git init`
2. Open a new `agy` session there and point it at this plan file (`/home/lselorio/.gemini/antigravity-cli/brain/0654053a-9464-4916-9912-26f93fe7c28d/implementation_plan.md`) — it can read the proven scripts from `~/dev/tnhl_bluedevils` (or copy the base templates) and build everything end-to-end inside `~/dev/beer-league-career` with full sandbox access and a fresh context window.

---

## Verification Plan

### Automated Verification
1. **Per-Team Totals & Data Quality:** Verify SQLite totals match raw JSON for all 6 defunct teams, `0` remaining `SUB`/`Goalie` suffix splits, `0` broken player-detail links, and `200809` Old Knights box-score GP reconciliation.
2. **Career Aggregation Accuracy:** Verify `0` double-counted games across teams and exact match between Lowell Selorio's Blue Devils totals in `career.sqlite` vs `bluedevils.sqlite`.
3. **Frontend Syntax & Bundle Size Check:** `node --check docs/team-app/app.js docs/career.js` and gzipped bundle sizes check.

### Manual Verification
1. Serve `~/dev/beer-league-career/docs` locally with `python3 -m http.server` and verify all 5 pages (`/`, `/randy-savages/`, `/tar-heels/`, `/peter-griffins/`, `/beginner/`) on desktop and 390px mobile viewport.
2. Create `lselorio/beer-league-career` on GitHub, push `main`, enable GitHub Pages (`/docs`), and test `workflow_dispatch` on `update-career.yml`.
