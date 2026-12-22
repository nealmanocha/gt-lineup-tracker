# GT Lineup Lab — Lineup Synergy & Player Acclimatization Tracker

Georgia Tech Men's Basketball analytics platform. It turns play-by-play into **5-man lineup efficiency**, isolates **lineup synergy** from individual talent, tracks how **transfers and freshmen acclimate** to GT's scheme, and suggests units for an upcoming opponent's style.

> The dashboard runs on **real GT data** (official roster + ESPN play-by-play), fetched automatically. The repo also includes a **synthetic demo season** with made-up players (`lineup-tracker demo`, `data/sample/`) used by the tests — nothing in it is actual GT data.

---

## Quick start

```bash
git clone https://github.com/nealmanocha/gt-lineup-tracker && cd gt-lineup-tracker
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

lineup-tracker serve       # dashboard → http://127.0.0.1:8000
```

That's it. On first run it pulls the **current Georgia Tech roster** from ramblinwreck.com and **every completed game** from ESPN's public play-by-play, so everyone sees the real team with no CSV files to set up. Click **↻ Update games** in the dashboard (or run `lineup-tracker update`) after each game.

Other commands:

```bash
lineup-tracker update      # refresh roster + games (add --season 2027 for a specific season)
lineup-tracker report      # top lineups / pairs / hidden gems in the terminal
lineup-tracker demo        # swap in the synthetic demo season (made-up players) for testing
pytest                     # tests
```

How the roster is built: names, numbers, heights, positions and class come from the official roster page; **returner / transfer / freshman** is inferred by comparing with last season's roster page.

## Project status

| Workstream | Status | Where |
|---|---|---|
| **Play-by-play ingestion** — parser tracks every substitution so the GT five is known for every possession | ✅ Built, validated against simulated ground truth (100% lineup match) | `lineup_tracker/parser/` |
| **Lineup efficiency modeling** — custom Synergy Net Rating separates "fit" from individual talent | ✅ Built | `lineup_tracker/metrics/synergy.py` |
| **Database & game-context tagging** — schema + zone/man, clutch, ATO, BLOB/SLOB, stint-duration tags | 🟡 Schema, tagging UI and API work; next is wiring a real feed + tagger workflow | `lineup_tracker/db/` |
| Newcomer acclimatization tracker | ✅ Built (def-rotation grades need manual tags) | `metrics/analytics.py` |
| Spacing visualizer + hidden gems | ✅ Built | dashboard |
| Opponent scheme matchup engine | ✅ First version | `metrics/analytics.py` |

## How it works

```
 NCAA text PBP ─┐
 Sportradar  ───┼─► canonical events ─► substitution tracker ─► possessions + stints ─► SQLite
 Tag sheets  ───┘     (events.py)         (possessions.py)          + context tags       │
                                                                                         ▼
                        dashboard  ◄── FastAPI ◄── Season (ratings, ridge model, synergy, newcomers, matchups)
```

### 1. Play-by-play ingestion (`parser/`)

* **`events.py`** — one canonical event schema every source is converted into (documented at the top of the file; see `data/templates/canonical_events_template.csv`).
* **`espn.py`** — adapter for ESPN's public game JSON (subs, coordinates, assists, box-score starters). Names are matched to the roster sheet's spelling.
* **`ncaa_text.py`** — adapter for NCAA two-column text play-by-play (`"SMITH,JOHN made Three Point Jumper"`). Patterns are a list you can extend; lines that match nothing are returned for review instead of silently dropped.
* **`possessions.py`** — walks each game and tracks the GT five on the floor:
  * Subs logged at the same clock as free throws are applied **after** the trip, so the shooting unit gets credit.
  * Possessions end on made FG (and-1s handled), last made FT, defensive rebound, turnover, or period end.
  * Starters are read from a declared lineup or **inferred** (anyone whose first event of the half isn't a `sub_in`), with gaps filled from the previous half and a data-quality note written.
  * Flags impossible states: 4 or 6 on the floor, a player logging a stat while "on the bench".

### 2. Synergy Net Rating (`metrics/synergy.py`)

Raw lineup net rating mixes *how good the players are* with *how well they fit*. We separate them:

1. **Individual impact (ridge / RAPM-style).** Possession-weighted ridge regressions over every stint:
   `ORtg = b0 + Σ o_i + g_game`, `DRtg = b0 + Σ d_i + g_game`. The game term absorbs opponent strength.
2. **Expected unit rating (xNet)** = what the model predicts for those five, over exactly the stints they played.
3. **Synergy** = actual net − xNet, **shrunk by sample size**: `synergy × n / (n + 150)`.
4. **Adj Net** = xNet + shrunk synergy — the best estimate of the unit's true net rating.

When filtering lineups by game, situation or defense, the system retains season-wide player estimates but recalculates expected and observed ratings and shrinkage for the selected possessions. Net synergy is unavailable when the selection contains only offensive or only defensive possessions.

**2-man synergy** refits the model with an interaction term for the pair (`1` when both are on), so a pair is only credited for what it does *beyond* both players' individual impact. `apart_share` reports how often they play separately; pairs that are almost always together (e.g. two starters) can't be cleanly separated — treat those with caution.

### 3. Database & context tagging (`db/`)

`schema.sql` has three layers:

* **Raw / source of truth:** `games`, `players`, `events`, `scheme_log` (manual opponent-defense tags).
* **Derived (rebuildable at any time):** `stints`, `possessions`, `lineups`.
* **Context:** `possession_tags` (long format: `clutch`, `ato`, `blob`, `slob`, `transition`, `zone`, `zone_23`, `man_drop`, `press`, `stint:1-3m`...) so new situation types need no migration. There's also a `v_lineup_ratings` SQL view.

Tag definitions:

| Tag | Rule |
|---|---|
| `clutch` | 2nd half/OT, ≤ 5:00 left at possession start, margin ≤ 5 |
| `ato` | first possession after a GT timeout (or manual `play_type=ato`) |
| `blob` / `slob` | manual `play_type` tag |
| `transition` | starts off a defensive rebound/steal and lasts ≤ 8s (or manual tag) |
| opponent defense | latest `scheme_change` / `scheme_log` entry at that moment |
| `stint:<bucket>` | length of the uninterrupted 5-man stint the possession belongs to |

**Tagging opponent defense:** student assistants add entries on the dashboard's **Data & Tags** tab (or `lineup-tracker tag <game> <half> <clock> zone_23 --by JD`). A tag takes effect from that clock time until the next one, and the derived tables rebuild automatically.

### 4. Newcomer acclimatization

For every player, game by game: minutes, on-court +/- and net, TOV per 100, **TOV vs. press**, TS%, **off-ball share** (points on assisted makes), **shot-zone consistency**, and **defensive rotation grade** (from manual `def_tag` rows). Trend lines show whether each metric is improving. The **"Who they elevate"** table compares each returner's net rating with vs. without each newcomer.

> True spatial-positioning consistency needs player-tracking data. Until that exists we use shot-location consistency as a proxy, plus manual rotation grades.

### 5. Hidden gems, spacing, matchup engine

* **Hidden gems:** low-minute units whose *shrunk* Adj Net and Synergy are strong, so they're not just small-sample flukes.
* **Spacing:** shot map + density per unit, zone diet vs. team average, points per shot by zone, and spread metrics.
* **Matchup engine:** scores every legal 5-man combination, including ones that have **never played**, from player impact + an opponent profile (`interior`, `perimeter`, `zone`, `press`, `balanced`). Weights are adjustable sliders, with constraints for minimum shooters, guards, and max bigs.

## Loading real data

**Fastest path — ESPN play-by-play (includes substitutions, shot locations, assists, starters):**

```bash
lineup-tracker load-espn --season 2027 --roster data/real/roster.csv   # every completed 2026-27 GT game
```

It checks each game's parsed score against the official final and prints ✓/✗. Re-run it after each game; raw JSON is cached in `data/real/raw/` (gitignored, along with the rest of `data/real/`).

Other sources:

```bash
lineup-tracker roster data/templates/roster_template.csv            # status: returner | transfer | freshman
lineup-tracker load my_games/*.csv                                   # canonical CSVs
lineup-tracker load-ncaa raw/unf.csv --game-id 2026-11-04_UNF --opponent "North Florida" --date 2026-11-04
```

or use **Data & Tags → Load play-by-play** in the dashboard. Shot coordinates are optional; if present they're in feet with the basket at (0, 0). Reloading a game replaces it.

For Sportradar or Synergy exports, write a small adapter that outputs the canonical columns (see `ncaa_text.py` for the pattern) — the rest of the pipeline doesn't change.

## Repo layout

```
lineup_tracker/
  parser/      events.py (schema) · ncaa_text.py (adapter) · possessions.py (sub tracker)
  metrics/     ratings.py · synergy.py · analytics.py (newcomers, gems, spacing, matchup)
  db/          schema.sql · store.py (SQLite + tagging)
  pipeline.py  Season: cached analytics used by the API
  api.py       FastAPI endpoints + static dashboard
  cli.py       lineup-tracker command
  sample.py    synthetic season generator (with planted effects the tests check for)
web/           dashboard (vanilla JS + Plotly)
data/templates CSV templates · data/sample synthetic export
tests/         parser correctness + analytics recovery tests
```

## Contributing

* Branch off `main`, open a PR, and keep `pytest` green.
* `data/lineups.db` is gitignored. **Don't commit real GT play-by-play or tag logs** to this repo unless the staff OKs it.
* Ideas for next steps: Sportradar adapter, opponent lineups (track both fives), a confidence-weighted lineup recommender for closing lineups, tracking-data spacing.
