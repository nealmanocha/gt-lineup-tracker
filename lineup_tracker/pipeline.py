"""End-to-end pipeline: Store -> parsed possessions -> models -> analytics."""

from __future__ import annotations

from functools import cached_property

import pandas as pd

from .db.store import Store
from .metrics import analytics as A
from .metrics.ratings import apply_filters, lineup_ratings, player_on_off
from .metrics.synergy import fit_player_model, lineup_synergy, pair_matrix, pair_synergy
from .parser.possessions import process_events


def build(store: Store) -> list[str]:
    """Re-derive stints/possessions/tags from raw events + manual scheme log."""
    events = store.events()
    res = process_events(events)
    store.save_derived(res.possessions, res.stints, res.issues)
    return res.issues


class Season:
    """Read-side cache of everything the dashboard needs. Rebuild after new data."""

    def __init__(self, store: Store):
        self.store = store

    @cached_property
    def events(self) -> pd.DataFrame:
        ev = self.store.events()
        ctx = process_events(ev).event_context
        return ev.merge(ctx, on="src_order", how="left").assign(
            lineup_id=lambda d: d.lineup_id.fillna(""), scheme=lambda d: d.scheme.fillna(""))

    @cached_property
    def poss(self) -> pd.DataFrame:
        return self.store.possessions()

    @cached_property
    def stints(self) -> pd.DataFrame:
        return self.store.stints()

    @cached_property
    def roster(self) -> pd.DataFrame:
        r = self.store.roster()
        seen = set(self.poss.lineup_id.str.split(" | ", regex=False).explode())
        missing = sorted(p for p in seen - set(r.player) if p)
        if missing:  # players in the feed but not on the roster sheet
            r = pd.concat([r, pd.DataFrame({"player": missing, "status": "returner", "position": "W",
                                            "height_in": 78})], ignore_index=True)
        return r

    @cached_property
    def games(self) -> pd.DataFrame:
        return self.store.games()

    @cached_property
    def model(self):
        return fit_player_model(self.poss)

    @cached_property
    def lineup_syn(self) -> pd.DataFrame:
        return lineup_synergy(self.model)

    @cached_property
    def pairs(self) -> pd.DataFrame:
        return pair_synergy(self.model)

    @cached_property
    def trajectory(self) -> pd.DataFrame:
        return A.acclimatization(self.events, self.poss, self.stints, self.roster, list(self.games.game_id))

    @cached_property
    def features(self) -> pd.DataFrame:
        return A.player_features(self.events, self.poss, self.model, self.roster)

    # ----------------------------------------------------------------- views
    def lineups(self, situation="all", defense=None, min_poss=0, games=None) -> pd.DataFrame:
        p = apply_filters(self.poss, situation, defense, games)
        unfiltered = situation == "all" and not defense and not games
        lr = lineup_ratings(p, self.stints if unfiltered else None, min_poss=min_poss)
        return lr.join(self.lineup_syn[["x_net", "synergy", "adj_net", "net_lo", "net_hi", "confidence"]],
                       how="left")

    def players(self) -> pd.DataFrame:
        oo = player_on_off(self.poss, self.stints)
        return oo.join(self.model.table(), how="left").join(self.roster.set_index("player"), how="left")

    def pair_matrix(self, value="synergy"):
        return pair_matrix(self.pairs, value)

    def hidden_gems(self, max_minutes=None, min_poss=25):
        return A.hidden_gems(self.lineups(), max_minutes, min_poss)

    def newcomers(self):
        return A.newcomer_summary(self.trajectory)

    def elevation(self, min_poss=60):
        return A.elevation(self.poss, self.roster, min_poss)

    def shots(self, lineup_id=None, team="GT"):
        return A.shot_profile(self.events, lineup_id, team)

    def matchup(self, profile="balanced", weights=None, constraints=None, top=15):
        return A.matchup_engine(self.features, self.lineups(), profile, weights, constraints, top=top)
