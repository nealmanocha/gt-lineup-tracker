"""Possession-based efficiency for lineups and players.

ORtg = GT points per 100 GT possessions with the unit on the floor
DRtg = opponent points per 100 opponent possessions with the unit on the floor
Net  = ORtg - DRtg

All functions take the ``possessions`` table (one row per possession) so any
context filter (zone only, clutch only, ATO only...) is just a row filter
applied before calling them.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

FILTERS = {
    "all": lambda p: p,
    "clutch": lambda p: p[p.clutch],
    "ato": lambda p: p[p.ato],
    "blob": lambda p: p[p.play_type == "blob"],
    "slob": lambda p: p[p.play_type == "slob"],
    "inbounds": lambda p: p[p.play_type.isin(["blob", "slob"])],
    "transition": lambda p: p[p.transition],
    "halfcourt": lambda p: p[~p.transition],
}


def apply_filters(poss: pd.DataFrame, situation: str = "all", defense: str | None = None,
                  games: list[str] | None = None) -> pd.DataFrame:
    p = FILTERS.get(situation, FILTERS["all"])(poss)
    if defense:
        if defense in ("zone", "man"):
            p = p[p.opp_defense.str.startswith(defense)]
        else:
            p = p[p.opp_defense == defense]
    if games:
        p = p[p.game_id.isin(games)]
    return p


def _side_totals(poss: pd.DataFrame, by: str) -> pd.DataFrame:
    off = poss[poss.offense == "GT"].groupby(by).agg(
        poss_off=("points", "size"), pts_for=("points", "sum"), fga=("fga", "sum"),
        fg3a=("fg3a", "sum"), fta=("fta", "sum"), orb=("orb", "sum"), tov=("tov", "sum"))
    dfn = poss[poss.offense == "OPP"].groupby(by).agg(
        poss_def=("points", "size"), pts_against=("points", "sum"), opp_fga=("fga", "sum"),
        opp_fg3a=("fg3a", "sum"), opp_orb=("orb", "sum"), opp_tov=("tov", "sum"))
    return off.join(dfn, how="outer").fillna(0)


def add_rates(t: pd.DataFrame) -> pd.DataFrame:
    with np.errstate(divide="ignore", invalid="ignore"):
        t["ortg"] = 100 * t.pts_for / t.poss_off.replace(0, np.nan)
        t["drtg"] = 100 * t.pts_against / t.poss_def.replace(0, np.nan)
        t["net"] = t.ortg - t.drtg
        t["poss"] = t.poss_off + t.poss_def
        t["plus_minus"] = t.pts_for - t.pts_against
        t["tov_pct"] = 100 * t.tov / t.poss_off.replace(0, np.nan)
        t["opp_tov_pct"] = 100 * t.opp_tov / t.poss_def.replace(0, np.nan)
        t["three_rate"] = 100 * t.fg3a / t.fga.replace(0, np.nan)
        t["opp_three_rate"] = 100 * t.opp_fg3a / t.opp_fga.replace(0, np.nan)
        t["ft_rate"] = 100 * t.fta / t.fga.replace(0, np.nan)
    return t


def lineup_ratings(poss: pd.DataFrame, stints: pd.DataFrame | None = None,
                   min_poss: int = 0) -> pd.DataFrame:
    poss = poss[poss.lineup_size == 5]
    t = add_rates(_side_totals(poss, "lineup_id"))
    # Possession-weighted average pace-free minutes: prefer exact stint seconds,
    # otherwise approximate from possession durations.
    if stints is not None and len(stints):
        mins = stints.groupby("lineup_id").seconds.sum() / 60
    else:
        mins = poss.groupby("lineup_id").duration.sum() / 60
    t["minutes"] = mins.reindex(t.index).fillna(0)
    t["games"] = poss.groupby("lineup_id").game_id.nunique().reindex(t.index).fillna(0)
    t = t[t.poss >= min_poss]
    return t.sort_values("poss", ascending=False)


def explode_players(poss: pd.DataFrame) -> pd.DataFrame:
    """One row per (possession, GT player on the floor)."""
    p = poss[poss.lineup_size == 5].copy()
    p["player"] = p.lineup_id.str.split(" | ", regex=False)
    return p.explode("player")


def player_on_off(poss: pd.DataFrame, stints: pd.DataFrame | None = None) -> pd.DataFrame:
    on = add_rates(_side_totals(explode_players(poss), "player"))
    full = add_rates(_side_totals(poss.assign(_all="team"), "_all")).iloc[0]
    off = pd.DataFrame(index=on.index)
    for col in ("poss_off", "pts_for", "poss_def", "pts_against"):
        off[col] = full[col] - on[col]
    with np.errstate(divide="ignore", invalid="ignore"):
        off_net = 100 * off.pts_for / off.poss_off - 100 * off.pts_against / off.poss_def
    on["off_court_net"] = off_net
    on["on_off_diff"] = on.net - on.off_court_net
    if stints is not None and len(stints):
        s = stints[stints.n_players == 5].copy()
        s["player"] = s.lineup_id.str.split(" | ", regex=False)
        on["minutes"] = (s.explode("player").groupby("player").seconds.sum() / 60).reindex(on.index)
    return on.sort_values("poss", ascending=False)


def stint_table(poss: pd.DataFrame) -> pd.DataFrame:
    """Per-stint possession totals — the input rows for the synergy model."""
    p = poss[poss.lineup_size == 5]
    t = add_rates(_side_totals(p, ["game_id", "stint_id", "lineup_id"]))
    return t.reset_index()
