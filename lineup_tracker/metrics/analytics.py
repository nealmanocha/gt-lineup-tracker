"""Newcomer acclimatization, hidden gems, shot spacing, and the matchup engine."""

from __future__ import annotations

import itertools

import numpy as np
import pandas as pd

from .ratings import add_rates, _side_totals, explode_players
from .synergy import PlayerModel

THREE_ZONES = ("corner3", "above_break3")
ZONES = ["rim", "paint", "midrange", "corner3", "above_break3"]


def _player_minutes_by_game(stints: pd.DataFrame) -> pd.DataFrame:
    s = stints[stints.n_players == 5].copy()
    s["player"] = s.lineup_id.str.split(" | ", regex=False)
    return (s.explode("player").groupby(["player", "game_id"]).seconds.sum() / 60).rename("minutes")


def player_box(events: pd.DataFrame) -> pd.DataFrame:
    """Per player per game box counts from GT events (events must carry `scheme`)."""
    e = events[(events.team == "GT") & (events.player != "")]
    shots = e[e.event_type.isin(["shot_made", "shot_missed"])]
    g = ["player", "game_id"]
    box = pd.DataFrame({
        "fga": shots.groupby(g).size(),
        "fgm": shots[shots.event_type == "shot_made"].groupby(g).size(),
        "fg3a": shots[shots.shot_zone.isin(THREE_ZONES)].groupby(g).size(),
        "fg3m": shots[(shots.event_type == "shot_made") & shots.shot_zone.isin(THREE_ZONES)].groupby(g).size(),
        "fta": e[e.event_type.isin(["ft_made", "ft_missed"])].groupby(g).size(),
        "pts": e.groupby(g).points.sum(),
        "assisted_pts": shots[(shots.event_type == "shot_made") & (shots.assist != "")].groupby(g).points.sum(),
        "ast": events[(events.team == "GT") & (events.assist != "")].groupby(["assist", "game_id"]).size()
               .rename_axis(g),
        "tov": e[e.event_type == "turnover"].groupby(g).size(),
        "tov_pressure": e[(e.event_type == "turnover") & (e.scheme == "press")].groupby(g).size(),
        "orb": e[e.event_type == "rebound_off"].groupby(g).size(),
        "drb": e[e.event_type == "rebound_def"].groupby(g).size(),
        "stl": e[e.event_type == "steal"].groupby(g).size(),
        "blk": e[e.event_type == "block"].groupby(g).size(),
        "def_grade": e[e.event_type == "def_tag"].groupby(g).def_grade.mean(),
        "def_tags": e[e.event_type == "def_tag"].groupby(g).size(),
        "zone_entropy": shots.groupby(g).shot_zone.agg(_zone_entropy),
    })
    count_cols = [c for c in box.columns if c not in ("def_grade", "zone_entropy")]
    box[count_cols] = box[count_cols].fillna(0)
    return box


def _zone_entropy(z: pd.Series) -> float:
    p = z[z != ""].value_counts(normalize=True)
    if len(p) == 0:
        return np.nan
    return float(-(p * np.log(p)).sum() / np.log(len(ZONES)))


# --------------------------------------------------------------------------- #
# Newcomers
# --------------------------------------------------------------------------- #
def acclimatization(events, poss, stints, roster, game_order) -> pd.DataFrame:
    """Game-by-game trajectory table for every player (filter to newcomers in the UI)."""
    on = add_rates(_side_totals(explode_players(poss), ["player", "game_id"]))
    press_poss = poss[(poss.offense == "GT") & (poss.opp_defense == "press")]
    press_on = explode_players(press_poss).groupby(["player", "game_id"]).size().rename("press_poss")
    t = (on[["poss_off", "poss_def", "net", "plus_minus"]]
         .join(_player_minutes_by_game(stints), how="left")
         .join(player_box(events), how="left")
         .join(press_on, how="left"))
    t = t.fillna({c: 0 for c in t.columns if c not in ("net", "def_grade", "zone_entropy")})
    with np.errstate(divide="ignore", invalid="ignore"):
        t["ts_pct"] = t.pts / (2 * (t.fga + 0.44 * t.fta))
        t["tov_per100"] = 100 * t.tov / t.poss_off
        t["press_tov_rate"] = 100 * t.tov_pressure / t.press_poss
        t["offball_share"] = t.assisted_pts / t.pts
        t["shot_consistency"] = 1 - t.zone_entropy
    t = t.reset_index()
    order = {g: i for i, g in enumerate(game_order)}
    t["game_num"] = t.game_id.map(order) + 1
    t = t.merge(roster[["player", "status", "position"]], on="player", how="left")
    t = t.sort_values(["player", "game_num"])
    for col in ("plus_minus", "net", "tov_per100", "def_grade"):
        t[f"{col}_roll3"] = t.groupby("player")[col].transform(lambda s: s.rolling(3, min_periods=1).mean())
    t["cum_plus_minus"] = t.groupby("player").plus_minus.cumsum()
    return t


def trend(series_x, series_y) -> float:
    m = ~(pd.isna(series_x) | pd.isna(series_y))
    if m.sum() < 3:
        return np.nan
    return float(np.polyfit(np.asarray(series_x[m], float), np.asarray(series_y[m], float), 1)[0])


def newcomer_summary(traj: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for p, g in traj.groupby("player"):
        rows.append({
            "player": p, "status": g.status.iloc[0], "position": g.position.iloc[0],
            "games": len(g), "minutes": g.minutes.sum(), "plus_minus": g.plus_minus.sum(),
            "tov_per100": 100 * g.tov.sum() / max(g.poss_off.sum(), 1),
            "press_tov_rate": 100 * g.tov_pressure.sum() / g.press_poss.sum() if g.press_poss.sum() else np.nan,
            "ts_pct": g.pts.sum() / (2 * (g.fga.sum() + 0.44 * g.fta.sum())) if g.fga.sum() else np.nan,
            "offball_share": g.assisted_pts.sum() / g.pts.sum() if g.pts.sum() else np.nan,
            "def_grade": np.average(g.def_grade.dropna(), weights=g.def_tags[g.def_grade.notna()])
                         if g.def_grade.notna().any() else np.nan,
            "shot_consistency": g.shot_consistency.mean(),
            "trend_tov": trend(g.game_num, g.tov_per100),
            "trend_def_grade": trend(g.game_num, g.def_grade),
            "trend_plus_minus": trend(g.game_num, g.plus_minus),
        })
    return pd.DataFrame(rows).set_index("player")


def elevation(poss: pd.DataFrame, roster: pd.DataFrame, min_poss: int = 60) -> pd.DataFrame:
    """For each newcomer N and returner R: R's net rating with N on vs. with N off."""
    p = poss[poss.lineup_size == 5].copy()
    p["_set"] = p.lineup_id.str.split(" | ", regex=False).map(set)
    newcomers = roster[roster.status != "returner"].player.tolist()
    returners = roster[roster.status == "returner"].player.tolist()
    out = []

    def net(sub):
        o, d = sub[sub.offense == "GT"], sub[sub.offense == "OPP"]
        if len(o) == 0 or len(d) == 0:
            return np.nan, 0
        return 100 * o.points.mean() - 100 * d.points.mean(), len(sub)

    for r in returners:
        r_on = p[p._set.map(lambda s: r in s)]
        for n in newcomers:
            with_n = r_on[r_on._set.map(lambda s: n in s)]
            without = r_on[r_on._set.map(lambda s: n not in s)]
            nw, cw = net(with_n)
            nwo, cwo = net(without)
            if cw >= min_poss and cwo >= min_poss:
                out.append({"newcomer": n, "returner": r, "net_with": nw, "net_without": nwo,
                            "lift": nw - nwo, "poss_with": cw, "poss_without": cwo})
    return pd.DataFrame(out)


# --------------------------------------------------------------------------- #
# Hidden gems
# --------------------------------------------------------------------------- #
def hidden_gems(lineups: pd.DataFrame, max_minutes: float | None = None,
                min_poss: int = 25) -> pd.DataFrame:
    """Low-minute units that are winning their minutes — and not just on luck.

    ``lineups`` must already carry ``synergy`` and ``adj_net`` (Season.lineups()).
    """
    t = lineups.dropna(subset=["adj_net"])
    if max_minutes is None:
        max_minutes = max(15.0, 0.3 * float(lineups.minutes.max())) if len(lineups) else 15.0
    gems = t[(t.minutes <= max_minutes) & (t.poss >= min_poss)]
    gems = gems[(gems.adj_net > t.adj_net.median()) & (gems.net > 0)]
    gems = gems.assign(gem_score=gems.adj_net + gems.synergy)
    return gems.sort_values("gem_score", ascending=False)


# --------------------------------------------------------------------------- #
# Spacing
# --------------------------------------------------------------------------- #
def shot_profile(events: pd.DataFrame, lineup_id: str | None = None, team: str = "GT") -> dict:
    shots = events[(events.team == team) & events.event_type.isin(["shot_made", "shot_missed"])]
    if lineup_id:
        shots = shots[shots.lineup_id == lineup_id]
    by_zone = shots.groupby("shot_zone").agg(fga=("event_type", "size"),
                                             fgm=("event_type", lambda s: (s == "shot_made").sum()),
                                             pts=("points", "sum"))
    by_zone = by_zone.reindex(ZONES).fillna(0)
    total = by_zone.fga.sum()
    by_zone["freq"] = by_zone.fga / total if total else 0
    with np.errstate(divide="ignore", invalid="ignore"):
        by_zone["pps"] = by_zone.pts / by_zone.fga
    pts = shots[["shot_x", "shot_y", "event_type", "shot_zone", "player"]].dropna(subset=["shot_x", "shot_y"])
    return {
        "zones": by_zone.reset_index().replace({np.nan: None}).to_dict("records"),
        "shots": [{"x": float(r.shot_x), "y": float(r.shot_y), "made": r.event_type == "shot_made",
                   "zone": r.shot_zone, "player": r.player} for r in pts.itertuples()],
        "fga": int(total),
        "three_rate": float(by_zone.loc[list(THREE_ZONES), "fga"].sum() / total) if total else None,
        "rim_rate": float(by_zone.loc["rim", "fga"] / total) if total else None,
        "spacing_index": _spacing_index(pts),
    }


def _spacing_index(shots: pd.DataFrame):
    """Average distance (ft) between shot locations — higher = the unit spreads its shots out."""
    if len(shots) < 5:
        return None
    xy = shots[["shot_x", "shot_y"]].to_numpy(float)
    dist = np.hypot(xy[:, 0], xy[:, 1])
    return {"avg_shot_dist": float(dist.mean()),
            "lateral_spread": float(xy[:, 0].std()),
            "depth_spread": float(xy[:, 1].std())}


# --------------------------------------------------------------------------- #
# Opponent scheme matchup engine
# --------------------------------------------------------------------------- #
PROFILES = {
    "interior":  {"rebounding": 1.0, "size": 0.6, "defense": 0.6, "shooting": 0.3, "ball_security": 0.2, "vs_zone": 0.0},
    "perimeter": {"rebounding": 0.2, "size": 0.0, "defense": 1.0, "shooting": 0.6, "ball_security": 0.3, "vs_zone": 0.0},
    "zone":      {"rebounding": 0.4, "size": 0.0, "defense": 0.3, "shooting": 1.0, "ball_security": 0.2, "vs_zone": 0.8},
    "press":     {"rebounding": 0.1, "size": 0.0, "defense": 0.3, "shooting": 0.3, "ball_security": 1.0, "vs_zone": 0.0},
    "balanced":  {"rebounding": 0.4, "size": 0.2, "defense": 0.5, "shooting": 0.5, "ball_security": 0.4, "vs_zone": 0.0},
}
DEFAULT_CONSTRAINTS = {"min_shooters": 2, "min_guards": 1, "max_bigs": 2}


def player_features(events, poss, model: PlayerModel, roster) -> pd.DataFrame:
    box = player_box(events).groupby("player").sum(numeric_only=True)
    on = add_rates(_side_totals(explode_players(poss), "player"))
    f = roster.set_index("player")[["position", "height_in", "status"]].copy()
    f["poss"] = on.poss.reindex(f.index).fillna(0)
    f["reb_per100"] = (100 * (box.orb + box.drb) / on.poss.clip(lower=1)).reindex(f.index)
    f["three_pct"] = (box.fg3m / box.fg3a.replace(0, np.nan)).reindex(f.index)
    f["three_att"] = box.fg3a.reindex(f.index).fillna(0)
    f["tov_per100"] = (100 * box.tov / on.poss_off.clip(lower=1)).reindex(f.index)
    f["net_impact"] = model.net.reindex(f.index).fillna(0)
    f["d_impact"] = (-model.deff).reindex(f.index).fillna(0)
    f["shooter"] = (f.three_pct >= 0.33) & (f.three_att >= 15)
    # Net vs. zone on/off from possessions
    zone = poss[poss.opp_defense.str.startswith("zone") & (poss.offense == "GT")]
    zon = explode_players(zone).groupby("player").points.agg(["mean", "size"])
    f["ortg_vs_zone"] = (100 * zon["mean"]).where(zon["size"] >= 15).reindex(f.index)
    return f.fillna({"reb_per100": f.reb_per100.median(), "three_pct": 0, "tov_per100": f.tov_per100.median(),
                     "ortg_vs_zone": f.ortg_vs_zone.median()})


def matchup_engine(features: pd.DataFrame, lineup_stats: pd.DataFrame, profile: str = "balanced",
                   weights: dict | None = None, constraints: dict | None = None,
                   min_player_poss: int = 50, top: int = 15) -> pd.DataFrame:
    """Rank every legal 5-man combination (played or not) for an opponent profile."""
    w = dict(PROFILES.get(profile, PROFILES["balanced"]))
    w.update(weights or {})
    c = dict(DEFAULT_CONSTRAINTS)
    c.update(constraints or {})
    pool = features[features.poss >= min_player_poss]
    z = lambda s: (s - s.mean()) / (s.std() or 1)
    zf = pd.DataFrame({
        "rebounding": z(pool.reb_per100), "size": z(pool.height_in.astype(float)),
        "defense": z(pool.d_impact), "shooting": z(pool.three_pct * np.sqrt(pool.three_att.clip(lower=1))),
        "ball_security": -z(pool.tov_per100), "vs_zone": z(pool.ortg_vs_zone),
    }, index=pool.index)
    rows = []
    for combo in itertools.combinations(sorted(pool.index), 5):
        pos = pool.loc[list(combo), "position"]
        n_g, n_b = (pos == "G").sum(), (pos == "B").sum()
        shooters = int(pool.loc[list(combo), "shooter"].sum())
        if shooters < c["min_shooters"] or n_g < c["min_guards"] or n_b > c["max_bigs"]:
            continue
        base = float(pool.loc[list(combo), "net_impact"].sum())
        fit = float(sum(w[k] * zf.loc[list(combo), k].mean() for k in w))
        lid = " | ".join(combo)
        obs = lineup_stats.loc[lid] if lid in lineup_stats.index else None
        rows.append({
            "lineup_id": lid, "score": base + 4.0 * fit, "base_impact": base, "fit": fit,
            "shooters": shooters, "bigs": int(n_b), "guards": int(n_g),
            "avg_height": float(pool.loc[list(combo), "height_in"].mean()),
            "observed_poss": int(obs.poss) if obs is not None else 0,
            "observed_net": float(obs.net) if obs is not None else None,
            "adj_net": float(obs.adj_net) if obs is not None and "adj_net" in obs else None,
        })
    out = pd.DataFrame(rows).sort_values("score", ascending=False).head(top)
    return out.reset_index(drop=True)
