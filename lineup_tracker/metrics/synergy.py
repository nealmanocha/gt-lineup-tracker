"""Synergy Net Rating — how much better/worse a unit is than its parts.

Raw lineup net rating mixes two things: how good the five players are
individually, and how well they fit *together*. Coaches want the second part.

The model
---------
1. **Individual impact (ridge / RAPM-style).** Fit two weighted ridge
   regressions over every stint of the season:

       ORtg_stint = b0 + sum(o_i for the 5 GT players) + g_game + e
       DRtg_stint = b0 + sum(d_i for the 5 GT players) + g_game + e

   weighted by possessions. ``g_game`` absorbs opponent strength so a lineup
   isn't rewarded just for playing against a low-major. Ridge shrinkage keeps
   low-minute players near zero instead of exploding.

2. **Expected unit rating.** For any group of players G (a 5-man lineup or a
   2-man pair), sum the model's prediction across exactly the stints G played:

       xPts_for(G) = sum over stints of (b0 + sum o_i + g_game) * poss_off / 100

3. **Synergy.** What the unit actually did minus what its parts predict:

       SynergyNet(G) = 100 * [(Pts_for - xPts_for) / Poss_off
                              - (Pts_against - xPts_against) / Poss_def]

4. **Sample-size shrinkage.** Small samples are noisy, so the reported value is
   shrunk toward zero:  ``SynergyNet * n / (n + K)``  with ``n`` = possessions
   and ``K`` = ``prior_poss`` (default 150). ``AdjNet`` = expected net + shrunk
   synergy — our best estimate of the unit's true net rating.

A positive Synergy Net means "these guys are better together than their
individual numbers say" — the evidence the staff wants for early-season
pairings.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .ratings import stint_table

PTS_PER_POSS_SD = 1.15   # per-possession scoring SD, used for confidence bands


@dataclass
class PlayerModel:
    off: pd.Series          # o_i: + is good (adds GT points per 100)
    deff: pd.Series         # d_i: - is good (removes opponent points per 100)
    game_off: pd.Series
    game_def: pd.Series
    intercept_off: float
    intercept_def: float
    stints: pd.DataFrame    # stint table with expected points attached
    design: dict = None     # X matrix + per-side (mask, y, w) for interaction fits
    lam: float = 400.0

    @property
    def net(self) -> pd.Series:
        return (self.off - self.deff).rename("impact_net")

    def table(self) -> pd.DataFrame:
        return pd.DataFrame({"o_impact": self.off, "d_impact": -self.deff,
                             "net_impact": self.net}).sort_values("net_impact", ascending=False)


def _ridge(X: np.ndarray, y: np.ndarray, w: np.ndarray, lam: float):
    """Weighted ridge with an unpenalized intercept (y is centered first)."""
    mu = np.average(y, weights=w)
    W = w[:, None]
    A = X.T @ (W * X) + lam * np.eye(X.shape[1])
    b = X.T @ (w * (y - mu))
    return mu, np.linalg.solve(A, b)


def fit_player_model(poss: pd.DataFrame, lam: float = 400.0) -> PlayerModel:
    st = stint_table(poss)
    players = sorted({p for lid in st.lineup_id for p in lid.split(" | ")})
    games = sorted(st.game_id.unique())
    pidx = {p: i for i, p in enumerate(players)}
    gidx = {g: len(players) + i for i, g in enumerate(games)}
    X = np.zeros((len(st), len(players) + len(games)))
    for r, (lid, g) in enumerate(zip(st.lineup_id, st.game_id)):
        for p in lid.split(" | "):
            X[r, pidx[p]] = 1.0
        X[r, gidx[g]] = 1.0

    res, design = {}, {"X": X, "players": players}
    for side, pts, n in (("off", "pts_for", "poss_off"), ("def", "pts_against", "poss_def")):
        m = st[n].to_numpy() > 0
        y = 100 * st.loc[m, pts].to_numpy() / st.loc[m, n].to_numpy()
        w = st.loc[m, n].to_numpy(float)
        mu, beta = _ridge(X[m], y, w, lam)
        design[side] = (m, y, w)
        res[side] = (mu, beta)
        st[f"x_{pts}"] = (mu + X @ beta) * st[n] / 100

    def split(beta):
        return (pd.Series(beta[:len(players)], index=players),
                pd.Series(beta[len(players):], index=games))

    o, go = split(res["off"][1])
    d, gd = split(res["def"][1])
    return PlayerModel(o, d, go, gd, res["off"][0], res["def"][0], st, design, lam)


def _group_rows(model: PlayerModel, members: tuple[str, ...]) -> pd.DataFrame:
    st = model.stints
    need = set(members)
    mask = [need <= set(lid.split(" | ")) for lid in st.lineup_id]
    return st[mask]


def summarize(rows: pd.DataFrame, prior_poss: float) -> dict:
    po, pd_ = rows.poss_off.sum(), rows.poss_def.sum()
    if po == 0 or pd_ == 0:
        return {}
    ortg, drtg = 100 * rows.pts_for.sum() / po, 100 * rows.pts_against.sum() / pd_
    x_ortg, x_drtg = 100 * rows.x_pts_for.sum() / po, 100 * rows.x_pts_against.sum() / pd_
    syn = (ortg - x_ortg) - (drtg - x_drtg)
    n = po + pd_
    shrink = n / (n + prior_poss)
    se = 100 * PTS_PER_POSS_SD * np.sqrt(1 / po + 1 / pd_)
    return {
        "poss": int(n), "ortg": ortg, "drtg": drtg, "net": ortg - drtg,
        "x_net": x_ortg - x_drtg, "synergy_raw": syn, "synergy": syn * shrink,
        "synergy_off": (ortg - x_ortg) * shrink, "synergy_def": (x_drtg - drtg) * shrink,
        "adj_net": (x_ortg - x_drtg) + syn * shrink,
        "net_lo": ortg - drtg - 1.645 * se, "net_hi": ortg - drtg + 1.645 * se,
        "confidence": float(min(1.0, n / (n + prior_poss))),
    }


def lineup_synergy(model: PlayerModel, prior_poss: float = 150, min_poss: int = 0,
                   possessions: pd.DataFrame | None = None) -> pd.DataFrame:
    """Summarize synergy using season-wide player estimates and selected possessions.

    For filtered views, retain the season model but calculate expected points,
    observed points and shrinkage using only possessions in the selected context.
    """
    stints = model.stints
    if possessions is not None:
        stints = stint_table(possessions)
        keys = ["game_id", "stint_id", "lineup_id"]
        # Each stint's expected scoring rate is fixed by its players and game.
        rates = model.stints[keys].copy()
        for pts, count in (("pts_for", "poss_off"), ("pts_against", "poss_def")):
            rates[f"rate_{pts}"] = model.stints[f"x_{pts}"].div(
                model.stints[count].replace(0, np.nan))
        stints = stints.merge(rates, on=keys, how="left", validate="one_to_one")
        for pts, count in (("pts_for", "poss_off"), ("pts_against", "poss_def")):
            rate = stints[f"rate_{pts}"]
            if (rate.isna() & stints[count].gt(0)).any():
                raise ValueError("Selected possessions are missing season-model predictions")
            stints[f"x_{pts}"] = rate.fillna(0) * stints[count]

    out = []
    for lid, rows in stints.groupby("lineup_id"):
        s = summarize(rows, prior_poss)
        if s and s["poss"] >= min_poss:
            out.append({"lineup_id": lid, **s})
    if not out:
        columns = ["poss", "ortg", "drtg", "net", "x_net", "synergy_raw", "synergy",
                   "synergy_off", "synergy_def", "adj_net", "net_lo", "net_hi", "confidence"]
        return pd.DataFrame(columns=columns, index=pd.Index([], name="lineup_id"), dtype=float)
    return pd.DataFrame(out).set_index("lineup_id").sort_values("adj_net", ascending=False)


def pair_synergy(model: PlayerModel, min_poss: int = 40) -> pd.DataFrame:
    """Every 2-man combination's synergy, via an explicit interaction term.

    For each pair (a, b) the ridge model is refit with one extra column that is
    1 when both are on the floor. Its coefficient is the pair's chemistry *after*
    each player's individual impact is accounted for — so a pair isn't credited
    just because both players are good. Pairs that almost never play apart are
    hard to separate from their individual numbers; ``apart_share`` reports how
    much separation the data has (low = treat with caution).
    """
    X, players = model.design["X"], model.design["players"]
    st = model.stints
    sets = [set(lid.split(" | ")) for lid in st.lineup_id]
    poss_tot = (st.poss_off + st.poss_def).to_numpy()
    out = []
    for i, a in enumerate(players):
        for b in players[i + 1:]:
            both = np.array([a in s_ and b in s_ for s_ in sets])
            n_both = poss_tot[both].sum()
            if n_both < min_poss:
                continue
            either = np.array([(a in s_) or (b in s_) for s_ in sets])
            col = both.astype(float)[:, None]
            Xa = np.hstack([X, col])
            gam = {}
            for side in ("off", "def"):
                m, y, w = model.design[side]
                _, beta = _ridge(Xa[m], y, w, model.lam)
                gam[side] = beta[-1]
            rows = st[both]
            s_ = summarize(rows, prior_poss=1e-9)
            out.append({
                "player_a": a, "player_b": b, "poss": int(n_both),
                "synergy": gam["off"] - gam["def"], "synergy_off": gam["off"],
                "synergy_def": -gam["def"], "net": s_.get("net", np.nan),
                "apart_share": 1 - n_both / max(poss_tot[either].sum(), 1),
            })
    return pd.DataFrame(out)


def pair_matrix(pairs: pd.DataFrame, value: str = "synergy") -> pd.DataFrame:
    if pairs.empty:
        return pd.DataFrame()
    m = pairs.pivot(index="player_a", columns="player_b", values=value)
    players = sorted(set(pairs.player_a) | set(pairs.player_b))
    m = m.reindex(index=players, columns=players)
    return m.combine_first(m.T)
