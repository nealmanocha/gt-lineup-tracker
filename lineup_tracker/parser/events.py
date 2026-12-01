"""Canonical play-by-play event schema.

Every data source (NCAA box-score text, Sportradar JSON, student-assistant tag
sheets) is converted into this one shape before anything else touches it. That
keeps the lineup/possession logic source-agnostic.

Required columns
----------------
game_id      str   unique per game, e.g. "2026-11-04_GT_vs_UNF"
period       int   1, 2 = halves; 3+ = overtimes
clock        str   time REMAINING in the period, "MM:SS" (or "MM:SS.s")
team         str   "GT" or "OPP"
event_type   str   one of EVENT_TYPES below
player       str   player name / id (blank for team events)

Optional columns (used when present)
------------------------------------
points       int   points on the event (2, 3, 1). Inferred for shots if blank.
shot_x/shot_y float  half-court coords in feet, basket at (0, 0), +y toward half-court
shot_zone    str   rim | paint | midrange | corner3 | above_break3
assist       str   assisting player
ft_num/ft_of int   "1 of 2" free-throw sequencing
opp_defense  str   defensive scheme tag active from this event forward
                   (zone_23, zone_32, zone_131, man_drop, man_switch, man_hedge, press, ...)
play_type    str   blob | slob | ato | transition | halfcourt (manual tag)
def_grade    float manual defensive-rotation grade for `player` (0-1), from tag logs
lineup       str   "A;B;C;D;E" on period_start rows to declare starters explicitly
"""

from __future__ import annotations

import pandas as pd

EVENT_TYPES = {
    "period_start", "period_end",
    "sub_in", "sub_out",
    "shot_made", "shot_missed",
    "ft_made", "ft_missed",
    "rebound_off", "rebound_def",
    "turnover", "steal", "block",
    "foul", "timeout", "jump_ball",
    "scheme_change",   # tag row: opponent switched defense (set opp_defense)
    "def_tag",         # tag row: manual defensive-rotation grade for `player` (def_grade)
}

REQUIRED = ["game_id", "period", "clock", "team", "event_type", "player"]
OPTIONAL_DEFAULTS = {
    "points": pd.NA, "shot_x": pd.NA, "shot_y": pd.NA, "shot_zone": "",
    "assist": "", "ft_num": pd.NA, "ft_of": pd.NA, "opp_defense": "",
    "play_type": "", "def_grade": pd.NA, "lineup": "", "opponent": "",
    "game_date": "",
}

HALF_SECONDS = 20 * 60   # NCAA men's: two 20-minute halves
OT_SECONDS = 5 * 60


def period_length(period: int) -> int:
    return HALF_SECONDS if period <= 2 else OT_SECONDS


def period_start_elapsed(period: int) -> int:
    if period <= 2:
        return (period - 1) * HALF_SECONDS
    return 2 * HALF_SECONDS + (period - 3) * OT_SECONDS


def clock_to_seconds(clock: str) -> float:
    clock = str(clock).strip()
    if ":" not in clock:
        return float(clock)
    m, s = clock.split(":", 1)
    return int(m) * 60 + float(s)


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Validate a raw event frame and add derived timing columns."""
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(f"event data missing required columns: {missing}")
    df = df.copy()
    for col, default in OPTIONAL_DEFAULTS.items():
        if col not in df.columns:
            df[col] = default
    for col in ("player", "assist", "shot_zone", "opp_defense", "play_type", "lineup",
                "opponent", "game_date"):
        df[col] = df[col].fillna("").astype(str).str.strip()
    df["team"] = df["team"].fillna("").astype(str).str.upper().str.strip()
    df["event_type"] = df["event_type"].astype(str).str.strip().str.lower()
    bad = set(df["event_type"]) - EVENT_TYPES
    if bad:
        raise ValueError(f"unknown event_type values: {sorted(bad)}")
    df["period"] = df["period"].astype(int)
    df["clock_s"] = df["clock"].map(clock_to_seconds)
    df["elapsed_s"] = [
        period_start_elapsed(p) + period_length(p) - c
        for p, c in zip(df["period"], df["clock_s"])
    ]
    # Infer points for shots / FTs when the source doesn't give them.
    pts = pd.to_numeric(df["points"], errors="coerce")
    is_3 = df["shot_zone"].isin(["corner3", "above_break3"])
    pts = pts.where(pts.notna(), 0)
    pts = pts.mask((df["event_type"] == "shot_made") & (pts == 0), 2 + is_3.astype(int))
    pts = pts.mask(df["event_type"] == "ft_made", 1)
    pts = pts.mask(~df["event_type"].isin(["shot_made", "ft_made"]), 0)
    df["points"] = pts.astype(int)
    for col in ("ft_num", "ft_of", "shot_x", "shot_y", "def_grade"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    # Stable order: by game, then time; keep source order for ties.
    df["src_order"] = range(len(df))
    df = df.sort_values(["game_id", "period", "elapsed_s", "src_order"], kind="stable")
    return df.reset_index(drop=True)


def load_csv(path) -> pd.DataFrame:
    return normalize(pd.read_csv(path, dtype={"clock": str}))
