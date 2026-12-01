"""SQLite storage + game-context tagging."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

from ..parser.events import EVENT_TYPES, clock_to_seconds, normalize, period_length, period_start_elapsed

SCHEMA = Path(__file__).with_name("schema.sql")
EVENT_COLS = ["game_id", "src_order", "period", "clock", "elapsed_s", "team", "event_type", "player",
              "points", "assist", "shot_zone", "shot_x", "shot_y", "ft_num", "ft_of", "opp_defense",
              "play_type", "def_grade", "lineup"]
POSS_COLS = ["game_id", "poss_num", "period", "offense", "points", "stray_points", "start_s", "end_s",
             "duration", "start_type", "end_type", "lineup_id", "lineup_size", "stint_id",
             "gt_margin_start", "start_clock_s", "opp_defense", "play_type", "ato", "clutch",
             "transition", "fga", "fg3a", "fta", "orb", "tov"]
VALID_SCHEMES = {"zone_23", "zone_32", "zone_131", "zone_match", "man_drop", "man_switch",
                 "man_hedge", "man_ice", "press", "junk"}


def duration_bucket(seconds: float) -> str:
    if seconds < 60:
        return "<1m"
    if seconds < 180:
        return "1-3m"
    if seconds < 300:
        return "3-5m"
    return "5m+"


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(self.path, check_same_thread=False)
        self.con.execute("PRAGMA foreign_keys = ON")
        self.con.executescript(SCHEMA.read_text())

    # ------------------------------------------------------------ loading
    def upsert_roster(self, roster: pd.DataFrame):
        cols = ["player", "number", "position", "status", "class", "height_in"]
        r = roster.reindex(columns=cols).astype(object)
        r["number"] = [int(x) if pd.notna(x) else None for x in r["number"]]
        self.con.executemany(
            f"INSERT OR REPLACE INTO players ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
            r.astype(object).where(r.notna(), None).itertuples(index=False, name=None))
        self.con.commit()

    def replace_roster(self, roster: pd.DataFrame):
        self.con.execute("DELETE FROM players")
        self.upsert_roster(roster)

    def delete_games(self, source: str) -> int:
        n = self.con.execute("DELETE FROM games WHERE source = ?", (source,)).rowcount
        self.con.commit()
        return n

    def load_events(self, events: pd.DataFrame, games: pd.DataFrame | None = None, source: str = "csv"):
        """Insert (or replace) every game present in a canonical event frame."""
        ev = events if "elapsed_s" in events.columns else normalize(events)
        for gid, g in ev.groupby("game_id", sort=False):
            meta = {"game_id": gid, "game_date": g.game_date.iloc[0] or gid[:10],
                    "opponent": g.opponent.iloc[0], "opp_style": None, "venue": None}
            if games is not None and gid in set(games.game_id):
                meta.update({k: v for k, v in games[games.game_id == gid].iloc[0].to_dict().items()
                             if k in meta and pd.notna(v)})
            self.con.execute("DELETE FROM events WHERE game_id = ?", (gid,))
            self.con.execute(
                "INSERT OR REPLACE INTO games (game_id, game_date, opponent, opp_style, venue, source) "
                "VALUES (?,?,?,?,?,?)",
                (meta["game_id"], meta["game_date"], meta["opponent"], meta["opp_style"], meta["venue"], source))
            g = g.assign(src_order=range(len(g))).reindex(columns=EVENT_COLS)
            self.con.executemany(
                f"INSERT INTO events ({','.join(EVENT_COLS)}) VALUES ({','.join('?' * len(EVENT_COLS))})",
                g.astype(object).where(g.notna(), None).itertuples(index=False, name=None))
        self.con.commit()

    # ------------------------------------------------------------- tagging
    def add_scheme_tag(self, game_id: str, period: int, clock: str, scheme: str,
                       tagged_by: str = "", note: str = "") -> int:
        if scheme not in VALID_SCHEMES:
            raise ValueError(f"scheme must be one of {sorted(VALID_SCHEMES)}")
        clock_to_seconds(clock)  # validates format
        cur = self.con.execute(
            "INSERT INTO scheme_log (game_id, period, clock, scheme, tagged_by, note) VALUES (?,?,?,?,?,?)",
            (game_id, int(period), clock, scheme, tagged_by, note))
        self.con.commit()
        return cur.lastrowid

    def delete_scheme_tag(self, tag_id: int):
        self.con.execute("DELETE FROM scheme_log WHERE id = ?", (tag_id,))
        self.con.commit()

    def scheme_log(self, game_id: str | None = None) -> pd.DataFrame:
        q = "SELECT * FROM scheme_log" + (" WHERE game_id = ?" if game_id else "") + " ORDER BY game_id, period, id"
        return pd.read_sql(q, self.con, params=(game_id,) if game_id else None)

    # -------------------------------------------------------------- reading
    def events(self) -> pd.DataFrame:
        ev = pd.read_sql("SELECT e.*, g.opponent, g.game_date FROM events e JOIN games g USING (game_id) "
                         "ORDER BY g.game_date, e.game_id, e.src_order", self.con)
        log = self.scheme_log()
        if len(log):
            tags = pd.DataFrame({
                "game_id": log.game_id, "period": log.period, "clock": log.clock, "team": "OPP",
                "event_type": "scheme_change", "player": "", "opp_defense": log.scheme,
                "src_order": -1,
            })
            meta = ev.groupby("game_id")[["opponent", "game_date"]].first()
            tags = tags.join(meta, on="game_id")
            ev = pd.concat([ev, tags], ignore_index=True)
            # Manual tags win over feed tags at the same moment: put them first at their timestamp.
            ev["_tag_first"] = (ev.event_type != "scheme_change").astype(int)
            ev["_el"] = [period_start_elapsed(int(p)) + period_length(int(p)) - clock_to_seconds(c)
                         for p, c in zip(ev.period, ev.clock)]
            ev = ev.sort_values(["game_id", "period", "_el", "_tag_first", "src_order"], kind="stable")
            ev = ev.drop(columns=["_tag_first", "_el", "src_order"])
        return normalize(ev.drop(columns=["src_order", "elapsed_s"], errors="ignore"))

    def games(self) -> pd.DataFrame:
        return pd.read_sql("SELECT * FROM games ORDER BY game_date, game_id", self.con)

    def roster(self) -> pd.DataFrame:
        return pd.read_sql("SELECT * FROM players ORDER BY number", self.con)

    def possessions(self) -> pd.DataFrame:
        p = pd.read_sql("SELECT * FROM possessions", self.con)
        for c in ("ato", "clutch", "transition"):
            p[c] = p[c].astype(bool)
        p["opp_defense"] = p.opp_defense.fillna("")
        p["play_type"] = p.play_type.fillna("")
        return p

    def stints(self) -> pd.DataFrame:
        return pd.read_sql("SELECT * FROM stints", self.con)

    def issues(self) -> list[str]:
        return [r[0] for r in self.con.execute("SELECT message FROM data_issues ORDER BY id")]

    # -------------------------------------------------------------- derived
    def save_derived(self, poss: pd.DataFrame, stints: pd.DataFrame, issues: list[str]):
        c = self.con
        for t in ("possession_tags", "possessions", "stints", "lineups", "data_issues"):
            c.execute(f"DELETE FROM {t}")
        st = stints.assign(duration_bucket=stints.seconds.map(duration_bucket))
        st_cols = ["stint_id", "game_id", "period", "lineup_id", "n_players", "start_s", "end_s",
                   "seconds", "duration_bucket"]
        c.executemany(f"INSERT INTO stints ({','.join(st_cols)}) VALUES ({','.join('?' * len(st_cols))})",
                      st[st_cols].astype(object).itertuples(index=False, name=None))
        lids = sorted(set(poss.lineup_id[poss.lineup_size == 5]))
        c.executemany("INSERT INTO lineups VALUES (?,?,?,?,?,?)",
                      [(lid, *lid.split(" | ")) for lid in lids])
        p = poss.reindex(columns=POSS_COLS).copy()
        for b in ("ato", "clutch", "transition"):
            p[b] = p[b].astype(int)
        c.executemany(f"INSERT INTO possessions ({','.join(POSS_COLS)}) VALUES ({','.join('?' * len(POSS_COLS))})",
                      p.astype(object).where(p.notna(), None).itertuples(index=False, name=None))
        c.executemany("INSERT OR IGNORE INTO possession_tags VALUES (?,?,?)", list(_tags(poss, st)))
        c.executemany("INSERT INTO data_issues (game_id, message) VALUES (?,?)",
                      [(m.split(" ", 1)[0], m) for m in issues])
        c.commit()

    def tag_counts(self) -> pd.DataFrame:
        return pd.read_sql("SELECT tag, COUNT(*) AS possessions FROM possession_tags GROUP BY tag "
                           "ORDER BY possessions DESC", self.con)


def _tags(poss: pd.DataFrame, stints: pd.DataFrame):
    bucket = stints.set_index("stint_id").duration_bucket
    for r in poss.itertuples(index=False):
        key = (r.game_id, int(r.poss_num))
        if r.clutch:
            yield (*key, "clutch")
        if r.ato:
            yield (*key, "ato")
        if r.transition:
            yield (*key, "transition")
        if r.play_type in ("blob", "slob"):
            yield (*key, r.play_type)
        if r.opp_defense:
            yield (*key, r.opp_defense)
            fam = r.opp_defense.split("_")[0]
            if fam != r.opp_defense:
                yield (*key, fam)
        if r.stint_id in bucket.index:
            yield (*key, f"stint:{bucket[r.stint_id]}")


assert {"scheme_change", "def_tag"} <= EVENT_TYPES
