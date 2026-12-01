"""Adapter: NCAA-style text play-by-play -> canonical events.

Handles the common two-column layout exported from stats.ncaa.org / box-score
sites, where each row is::

    period, clock, gt_text, score, opp_text

and the text cells look like ``"SMITH,JOHN made Three Point Jumper"`` or
``"John Smith Substitution In"``. Phrasing differs between feeds and seasons, so
the patterns live in ``PATTERNS`` and can be extended without touching the
parser logic. Any line that matches nothing is returned in ``unparsed`` for a
student assistant to review instead of silently dropped.

Usage::

    from lineup_tracker.parser.ncaa_text import parse_ncaa_csv
    events, unparsed = parse_ncaa_csv("raw/2026-11-04_unf.csv", game_id="2026-11-04_UNF")
"""

from __future__ import annotations

import re

import pandas as pd

from .events import normalize

NAME = r"(?P<player>[A-Z][A-Za-z.'\- ]*?(?:,[A-Za-z.'\- ]+)?)"

# (regex, event_type, extra fields). Order matters: first match wins.
PATTERNS: list[tuple[str, str, dict]] = [
    (rf"^{NAME} (?:Substitution In|Enters the game|enters the game)", "sub_in", {}),
    (rf"^{NAME} (?:Substitution Out|Leaves the game|goes to the bench)", "sub_out", {}),
    (rf"^{NAME} (?:made|MADE|GOOD!?) (?:Three Point|3pt|3-pt)", "shot_made", {"points": 3}),
    (rf"^{NAME} (?:missed|MISSED|MISS) (?:Three Point|3pt|3-pt)", "shot_missed", {"points": 3}),
    (rf"^{NAME} (?:made|MADE|GOOD!?) (?:Layup|Dunk|Tip|Hook)", "shot_made", {"points": 2, "shot_zone": "rim"}),
    (rf"^{NAME} (?:missed|MISSED|MISS) (?:Layup|Dunk|Tip|Hook)", "shot_missed", {"points": 2, "shot_zone": "rim"}),
    (rf"^{NAME} (?:made|MADE|GOOD!?) (?:Two Point|Jumper|2pt|Jump Shot)", "shot_made", {"points": 2}),
    (rf"^{NAME} (?:missed|MISSED|MISS) (?:Two Point|Jumper|2pt|Jump Shot)", "shot_missed", {"points": 2}),
    (rf"^{NAME} (?:made|MADE|GOOD!?) Free Throw", "ft_made", {}),
    (rf"^{NAME} (?:missed|MISSED|MISS) Free Throw", "ft_missed", {}),
    (rf"^{NAME} Offensive Rebound", "rebound_off", {}),
    (rf"^{NAME} Defensive Rebound", "rebound_def", {}),
    (r"^(?:TEAM|Team) (?:Offensive )?Rebound", "rebound_off", {"player": ""}),
    (r"^(?:TEAM|Team) Defensive Rebound", "rebound_def", {"player": ""}),
    (rf"^{NAME} Turnover", "turnover", {}),
    (r"^(?:TEAM|Team) Turnover", "turnover", {"player": ""}),
    (rf"^{NAME} Steal", "steal", {}),
    (rf"^{NAME} Block", "block", {}),
    (rf"^{NAME} (?:Personal |Shooting |Offensive |Technical )?Foul", "foul", {}),
    (r"(?:Timeout|TIMEOUT)", "timeout", {"player": ""}),
]
ASSIST_RE = re.compile(r"\((?:Assisted by|assist by) (?P<assist>[^)]+)\)", re.I)
FT_SEQ_RE = re.compile(r"(?P<n>\d) of (?P<of>\d)")
_COMPILED = [(re.compile(p), et, extra) for p, et, extra in PATTERNS]


def normalize_name(name: str) -> str:
    """'SMITH,JOHN' -> 'John Smith'; 'John Smith' unchanged."""
    name = name.strip()
    if "," in name:
        last, first = [x.strip() for x in name.split(",", 1)]
        name = f"{first} {last}"
    return " ".join(w.capitalize() if w.isupper() else w for w in name.split())


def parse_line(text: str):
    text = str(text).strip()
    if not text or text.lower() == "nan":
        return None
    for rx, et, extra in _COMPILED:
        m = rx.search(text)
        if m:
            row = {"event_type": et, "player": normalize_name(m.groupdict().get("player") or "")}
            row.update(extra)
            if a := ASSIST_RE.search(text):
                row["assist"] = normalize_name(a.group("assist"))
            if et.startswith("ft_") and (s := FT_SEQ_RE.search(text)):
                row["ft_num"], row["ft_of"] = int(s.group("n")), int(s.group("of"))
            return row
    return "UNPARSED"


def parse_ncaa_frame(raw: pd.DataFrame, game_id: str, gt_col="gt_text", opp_col="opp_text",
                     opponent: str = "", game_date: str = ""):
    rows, unparsed = [], []
    for period in sorted(raw["period"].unique()):
        rows.append({"period": period, "clock": "20:00" if period <= 2 else "5:00",
                     "team": "", "event_type": "period_start", "player": ""})
        for r in raw[raw.period == period].itertuples(index=False):
            for col, team in ((gt_col, "GT"), (opp_col, "OPP")):
                parsed = parse_line(getattr(r, col))
                if parsed is None:
                    continue
                if parsed == "UNPARSED":
                    unparsed.append({"period": period, "clock": r.clock, "team": team,
                                     "text": getattr(r, col)})
                    continue
                parsed.update(period=period, clock=r.clock, team=team)
                rows.append(parsed)
        rows.append({"period": period, "clock": "0:00", "team": "", "event_type": "period_end",
                     "player": ""})
    df = pd.DataFrame(rows)
    df["game_id"] = game_id
    df["opponent"] = opponent
    df["game_date"] = game_date
    return normalize(df), pd.DataFrame(unparsed)


def parse_ncaa_csv(path, game_id: str, **kw):
    raw = pd.read_csv(path, dtype={"clock": str})
    return parse_ncaa_frame(raw, game_id, **kw)
