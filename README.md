# Beer League Career Hub & Historical Team Dashboards (2008–2027)

Static GitHub Pages repository (`https://lselorio.github.io/beer-league-career/`) that permanently archives 6 historical True North Hockey teams (30 seasons, 473 box scores) and unifies them with the active **Blue Devils** franchise into one 7-team personal Career Hub.

## Dashboards (`docs/`)

- **`/`** — **Lowell Selorio Career Hub** (7 teams, 57 team-seasons, 703+ box-score games, 416 & 905 splits, all-time teammates & chemistry, complete game/goal/penalty logs)
- **`/randy-savages/`** — **The Randy Savages** *(Summer 2014 – Winter 2019-20, 12 seasons, 416 Sunday)*
- **`/tar-heels/`** — **Tar Heels** *(Summer 2011 – Summer 2017, 13 seasons, 905 Thursday)*
- **`/peter-griffins/`** — **Peter Griffins** *(Winter 2010-11 & Winter 2012-13, 2 seasons, 416 Sunday)*
- **`/beginner/`** — **Beginner League Teams** *(Old Knights 2008-09 • Brampton Ice Dogs 2009-10 • True North Predators 2013-14)*
- **Blue Devils** *(active, external)* — synced automatically every Thursday at 14:30 UTC via `.github/workflows/update-career.yml` from `lselorio/tnhl-bluedevils-stats`.

## Preview Locally

```bash
python3 -m http.server 8000 --directory docs
```

Then open `http://localhost:8000/`.

## Rebuilding Locally

```bash
# Re-parse archived raw HTML (offline) and rebuild all team databases + dashboards
python3 scripts/scrape_historical_team.py parse --team all
python3 scripts/build_team_db.py --team all
python3 scripts/export_team_dashboard.py --group all

# Rebuild unified Career Hub (pulls from ../tnhl_bluedevils locally or use --fetch-bd)
python3 scripts/build_career_db.py
python3 scripts/export_career_dashboard.py
```
