"""Adapter: ESPN men's college basketball game JSON -> canonical events.

ESPN's public game summary (``site.api.espn.com/.../summary?event=<id>``)
includes substitutions, shot coordinates, assists, and box-score starters,
which is everything the lineup tracker needs.

    from lineup_tracker.parser.espn import fetch_schedule, fetch_game, game_to_events
    events = game_to_events(fetch_game(401920304))

Raw JSON is cached under ``data/real/raw`` so re-runs don't re-download.
Names are mapped onto the roster sheet's spelling (accents and "Jr." suffixes
ignored), so ESPN's "Victor Valdes" lines up with the roster's "Víctor Valdés".
"""

from __future__ import annotations

import json
import re
import unicodedata
import urllib.request
from pathlib import Path

import pandas as pd

from .events import normalize

GT_TEAM_ID = "59"
BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball"
UA = {"User-Agent": "Mozilla/5.0 (lineup-tracker)"}

FT_RE = re.compile(r"free throw (\d) of (\d)", re.I)
ASSIST_RE = re.compile(r"\(([^)]+?) assists\)|Assisted by ([^.]+)\.", re.I)


def _get(url: str) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return json.load(r)


def fetch_schedule(season: int, team_id: str = GT_TEAM_ID) -> pd.DataFrame:
    """season = the year the season ends (2026-27 -> 2027)."""
    d = _get(f"{BASE}/teams/{team_id}/schedule?season={season}")
    rows = []
    for e in d.get("events", []):
        c = e["competitions"][0]
        opp = next(t for t in c["competitors"] if t["team"]["id"] != team_id)
        home = next(t for t in c["competitors"] if t["team"]["id"] == team_id)["homeAway"]
        rows.append({"event_id": e["id"], "date": e["date"][:10], "opponent": opp["team"]["location"],
                     "venue": home, "completed": c["status"]["type"]["completed"]})
    return pd.DataFrame(rows)


def fetch_game(event_id, cache_dir: str | Path | None = None) -> dict:
    if cache_dir:
        p = Path(cache_dir) / f"espn_{event_id}.json"
        if p.exists():
            return json.loads(p.read_text())
    d = _get(f"{BASE}/summary?event={event_id}")
    if cache_dir:
        Path(cache_dir).mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d))
    return d


def _key(name: str) -> str:
    n = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    n = re.sub(r"[.,']", "", n)
    n = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", n)
    return " ".join(n.split())


def _zone(p: dict, pts_att: int) -> tuple[str, float | None, float | None]:
    c = p.get("coordinate") or {}
    x, y = c.get("x"), c.get("y")
    ok = x is not None and y is not None and 0 <= x <= 50 and 0 <= y <= 47
    sx, sy = (x - 25, y) if ok else (None, None)
    t = p["type"]["text"]
    if pts_att == 3:
        zone = "corner3" if ok and abs(sx) >= 20 and sy <= 9 else "above_break3"
    elif t in ("LayUpShot", "DunkShot", "TipShot") or (ok and (sx ** 2 + sy ** 2) ** .5 < 4):
        zone = "rim"
    elif ok and abs(sx) <= 6 and sy <= 14:
        zone = "paint"
    else:
        zone = "midrange" if ok else ""
    return zone, sx, sy


def game_to_events(game: dict, roster: pd.DataFrame | None = None,
                   team_id: str = GT_TEAM_ID) -> pd.DataFrame:
    hdr = game["header"]["competitions"][0]
    event_id = game["header"]["id"]
    date = hdr["date"][:10]
    opp_team = next(t for t in hdr["competitors"] if t["team"]["id"] != team_id)["team"]
    opponent = opp_team.get("location") or opp_team.get("displayName")
    game_id = f"{date}_{re.sub(r'[^A-Za-z]', '', opponent)}"

    # athlete id -> display name (mapped to roster spelling), starters
    rmap = {_key(n): n for n in roster.player} if roster is not None else {}
    names, starters = {}, []
    for team in game["boxscore"].get("players", []):
        for grp in team["statistics"]:
            for a in grp["athletes"]:
                nm = a["athlete"]["displayName"]
                nm = rmap.get(_key(nm), nm) if team["team"]["id"] == team_id else nm
                names[a["athlete"]["id"]] = nm
                if team["team"]["id"] == team_id and a.get("starter"):
                    starters.append(nm)

    def who(p, i=0):
        parts = p.get("participants") or []
        return names.get(parts[i]["athlete"]["id"], "") if len(parts) > i else ""

    rows, last = [], None
    periods_seen = set()
    for p in game.get("plays", []):
        per = p["period"]["number"]
        clock = p["clock"]["displayValue"]
        if per not in periods_seen:
            periods_seen.add(per)
            rows.append({"period": per, "clock": "20:00" if per <= 2 else "5:00", "team": "",
                         "event_type": "period_start", "player": "",
                         "lineup": ";".join(starters) if per == 1 and len(starters) == 5 else ""})
        t, text = p["type"]["text"], p.get("text", "")
        tid = (p.get("team") or {}).get("id")
        team = "GT" if tid == team_id else ("OPP" if tid else "")
        row = {"period": per, "clock": clock, "team": team, "player": who(p)}

        if t == "Substitution":
            row["event_type"] = "sub_in" if "subbing in" in text else "sub_out"
        elif "FreeThrow" in t or "free throw" in text.lower():
            row["event_type"] = "ft_missed" if "miss" in text.lower() else "ft_made"
            if m := FT_RE.search(text):
                row["ft_num"], row["ft_of"] = int(m.group(1)), int(m.group(2))
        elif p.get("shootingPlay"):
            pts = int(p.get("pointsAttempted") or p.get("scoreValue") or 2)
            row["event_type"] = "shot_made" if p.get("scoringPlay") else "shot_missed"
            row["points"] = pts
            row["shot_zone"], row["shot_x"], row["shot_y"] = _zone(p, pts)
            if p.get("scoringPlay") and (m := ASSIST_RE.search(text)):
                row["assist"] = who(p, 1) or (m.group(1) or m.group(2)).strip()
        elif t == "Defensive Rebound":
            row["event_type"] = "rebound_def"
        elif t == "Offensive Rebound":
            row["event_type"] = "rebound_off"
        elif t == "Dead Ball Rebound":
            # Between free throws of a trip it's bookkeeping; otherwise a real team rebound.
            if last and last["event_type"] == "ft_missed" and last.get("ft_num", 1) < last.get("ft_of", 1):
                continue
            if not last or last["event_type"] not in ("shot_missed", "ft_missed"):
                continue
            row["event_type"] = "rebound_off" if team == last["team"] else "rebound_def"
            row["player"] = ""
        elif "Turnover" in t or "turnover" in text.lower():
            row["event_type"] = "turnover"
        elif t == "Steal":
            row["event_type"] = "steal"
        elif t == "Block Shot":
            row["event_type"] = "block"
        elif "Foul" in t:
            row["event_type"] = "foul"
        elif "TimeOut" in t and t != "OfficialTVTimeOut" and team:
            row["event_type"] = "timeout"
            row["player"] = ""
        elif t == "End Period":
            row["event_type"] = "period_end"
            row["team"] = ""
            row["clock"] = "0:00"
        else:
            continue  # jump balls, TV timeouts, end game
        rows.append(row)
        if row["event_type"] not in ("sub_in", "sub_out"):
            last = row

    df = pd.DataFrame(rows)
    df["game_id"] = game_id
    df["opponent"] = opponent
    df["game_date"] = date
    df.attrs["espn_event_id"] = event_id
    return normalize(df)


def box_check(game: dict, events: pd.DataFrame, team_id: str = GT_TEAM_ID) -> dict:
    """Compare parsed team points with ESPN's final score."""
    hdr = game["header"]["competitions"][0]
    final = {("GT" if c["team"]["id"] == team_id else "OPP"): int(c["score"]) for c in hdr["competitors"]}
    parsed = events.groupby("team").points.sum().to_dict()
    return {"final": final, "parsed": {k: int(parsed.get(k, 0)) for k in ("GT", "OPP")}}
