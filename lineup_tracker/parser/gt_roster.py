"""Fetch the official Georgia Tech men's basketball roster from ramblinwreck.com.

No CSV needed: the roster is scraped from the public roster page, and each
player's status (returner / transfer / freshman) is inferred by comparing with
the previous season's roster page:

* on last season's roster            -> returner
* class "Freshman", not on last year -> freshman
* anyone else new                    -> transfer

Position buckets used by the matchup engine: G (guards), W (wings: G/F and
forwards under 6'8"), B (bigs: centers and forwards 6'8"+).
"""

from __future__ import annotations

import html
import re
import urllib.request
from datetime import date

import pandas as pd

ROSTER_URL = "https://ramblinwreck.com/sports/m-baskbl/roster/season/{season}"
UA = {"User-Agent": "Mozilla/5.0 (lineup-tracker)"}
CLASS_ABBR = {"freshman": "FR", "sophomore": "SO", "junior": "JR", "senior": "SR",
              "5th": "5th", "graduate": "GR", "redshirt": "RS"}


def season_label(end_year: int) -> str:
    """2027 -> '2026-27'."""
    return f"{end_year - 1}-{str(end_year)[-2:]}"


def current_season_end_year(today: date | None = None) -> int:
    """College seasons start in November; Aug-Dec belongs to next year's season."""
    today = today or date.today()
    return today.year + 1 if today.month >= 8 else today.year


def _height_in(h: str):
    m = re.match(r"(\d+)\D+(\d+)", h or "")
    return int(m.group(1)) * 12 + int(m.group(2)) if m else None


def parse_roster_html(page: str) -> pd.DataFrame:
    page = re.sub(r"<style.*?</style>", "", page, flags=re.S)
    start = page.find("roster-players__group")
    if start < 0:
        raise ValueError("roster page layout not recognised (no player group found)")
    rows = []
    for block in page[start:].split("roster-card-item__title-link")[1:]:
        txt = html.unescape(re.sub(r"\s*\|[\s|]*", "|", re.sub(r"<[^>]+>", "|", block[:6000])))
        f = [x.strip() for x in txt.split("|") if x.strip()]
        # player cards look like: name | 6′1″ | 195 lbs | Senior | Guard ... | #1
        if len(f) < 5 or "lbs" not in f[2]:
            continue
        name = f[0].split(">")[-1].strip()
        num = re.search(r"\|#(\d+)\|", "|" + "|".join(f) + "|")
        rows.append({"player": name, "number": int(num.group(1)) if num else None,
                     "height_in": _height_in(f[1]), "class_full": f[3], "pos_full": f[4]})
    df = pd.DataFrame(rows).drop_duplicates("player")
    if df.empty:
        raise ValueError("no players found on roster page")
    return df


def _bucket(pos: str, height) -> str:
    p = pos.lower()
    if "center" in p:
        return "B"
    if "/" in p:
        return "W"
    if "forward" in p:
        return "B" if (height or 0) >= 80 else "W"
    return "G"


def _get(url: str) -> str:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def fetch_roster(end_year: int | None = None) -> pd.DataFrame:
    end_year = end_year or current_season_end_year()
    cur = parse_roster_html(_get(ROSTER_URL.format(season=season_label(end_year))))
    try:
        prev = set(parse_roster_html(_get(ROSTER_URL.format(season=season_label(end_year - 1)))).player)
    except Exception:
        prev = set()
    def status(r):
        if r.player in prev:
            return "returner"
        return "freshman" if r.class_full.lower().startswith("fresh") else "transfer"
    cur["status"] = cur.apply(status, axis=1)
    cur["position"] = [_bucket(p, h) for p, h in zip(cur.pos_full, cur.height_in)]
    cur["class"] = [CLASS_ABBR.get(c.lower().split()[0], c) for c in cur.class_full]
    return cur[["player", "number", "position", "status", "class", "height_in"]]
