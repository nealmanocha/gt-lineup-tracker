"""Synthetic season generator for development and demos.

THE DATA THIS PRODUCES IS FAKE. Player names are made up and do not refer to
actual Georgia Tech players. It exists so the pipeline, tests, and dashboard
work end-to-end before real play-by-play is loaded.

The simulation plants known effects so we can check the analytics find them:

* ``Andre Whitaker`` (transfer wing, bench) + ``Devin Carter`` (returning G) have a strong
  synergy bonus when on the floor together.
* A bench unit (``HIDDEN_GEM``) gets sparse minutes but a large bonus.
* ``Jalen Okafor`` (freshman wing) starts turnover-prone and improves game by game.
* Lineups with 3+ shooters perform better against zone looks.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class P:
    name: str
    number: int
    pos: str          # G / W / B
    status: str       # returner / transfer / freshman
    height: int       # inches
    off: float        # points per 100 added
    deff: float       # points per 100 prevented
    three: float      # 3P make prob
    two: float        # 2P make prob
    reb: float        # rebounding skill 0-1
    tov: float        # base turnover prob when involved
    usage: float
    minutes: float    # target share of minutes (rotation weight)
    three_freq: float


ROSTER = [
    P("Marcus Bell", 1, "G", "transfer", 74, 3.0, 1.0, .36, .50, .25, .14, 1.3, 1.0, .40),
    P("Devin Carter", 3, "G", "returner", 75, 2.0, 1.5, .38, .48, .30, .12, 1.1, .95, .50),
    P("Jalen Okafor", 5, "W", "freshman", 78, 1.5, 0.5, .34, .51, .40, .16, 1.0, .75, .40),
    P("Chris Whitfield", 10, "W", "returner", 79, 1.0, 2.5, .35, .50, .45, .11, .9, .85, .35),
    P("Tobi Adeyemi", 32, "B", "returner", 82, 1.5, 3.0, .10, .60, .75, .12, 1.0, .9, .0),
    P("Ryan Castellanos", 11, "G", "transfer", 76, 0.5, 0.0, .39, .45, .25, .10, .9, .6, .60),
    P("Andre Whitaker", 22, "W", "transfer", 80, 0.0, 1.5, .33, .52, .55, .12, .8, .55, .30),
    P("Kofi Mensah", 44, "B", "freshman", 83, -1.0, 2.0, .05, .57, .70, .14, .7, .45, .0),
    P("Eli Brooks", 2, "G", "returner", 73, -0.5, -0.5, .37, .44, .20, .13, .8, .35, .55),
    P("Sam Novak", 24, "W", "freshman", 79, -1.0, 0.0, .40, .46, .35, .12, .7, .3, .60),
    P("Isaiah Grant", 15, "B", "returner", 81, -1.5, 0.5, .25, .53, .60, .13, .6, .25, .10),
    P("Nate Holloway", 4, "G", "freshman", 74, -2.0, -1.0, .33, .42, .20, .15, .6, .1, .45),
    P("Luke Petrov", 34, "B", "transfer", 84, -2.0, 0.5, .00, .52, .60, .13, .5, .1, .0),
]
BY_NAME = {p.name: p for p in ROSTER}
PAIR_BONUS = {frozenset({"Andre Whitaker", "Devin Carter"}): 14.0}
HIDDEN_GEM = frozenset({"Ryan Castellanos", "Devin Carter", "Andre Whitaker", "Sam Novak", "Kofi Mensah"})
GEM_BONUS = 30.0
SHOOTER_3P = 0.35

OPPONENTS = [
    # name, quality (net per 100 vs avg), style, zone share, press share, pace (s/poss)
    ("North Florida", -12, "perimeter", .1, .0, 15),
    ("Mercer", -8, "balanced", .3, .0, 17),
    ("Charleston", -2, "perimeter", .2, .1, 15),
    ("Georgia", 3, "interior", .1, .0, 17),
    ("Syracuse", 2, "balanced", .85, .0, 18),
    ("Clemson", 5, "interior", .1, .0, 19),
    ("Louisville", 1, "balanced", .2, .35, 15),
    ("Virginia", 6, "halfcourt", .05, .0, 22),
    ("Wake Forest", 0, "perimeter", .3, .0, 16),
    ("Florida State", 2, "balanced", .15, .5, 15),
    ("Notre Dame", 1, "perimeter", .4, .0, 17),
    ("NC State", 4, "interior", .2, .0, 16),
    ("Miami", 3, "perimeter", .25, .1, 16),
    ("Duke", 10, "interior", .1, .0, 17),
]
SCHEME_MAN = ["man_drop", "man_switch", "man_hedge"]
SCHEME_ZONE = ["zone_23", "zone_23", "zone_131", "zone_32"]


def _clock(rem: float) -> str:
    rem = max(0.0, rem)
    return f"{int(rem // 60)}:{int(rem % 60):02d}"


def _shot_xy(zone: str, rng: random.Random):
    if zone == "rim":
        r, a = rng.uniform(0, 4), rng.uniform(0, np.pi)
    elif zone == "paint":
        r, a = rng.uniform(4, 9), rng.uniform(0.2, np.pi - 0.2)
    elif zone == "midrange":
        r, a = rng.uniform(10, 20), rng.uniform(0.15, np.pi - 0.15)
    elif zone == "corner3":
        return (rng.choice([-1, 1]) * rng.uniform(21.7, 23), rng.uniform(-3, 8))
    else:
        r, a = rng.uniform(22.2, 26), rng.uniform(0.4, np.pi - 0.4)
    return (round(r * np.cos(a), 1), round(r * np.sin(a), 1))


class GameSim:
    def __init__(self, gi: int, opp, rng: random.Random):
        self.gi, self.rng = gi, rng
        self.opp_name, self.opp_q, self.style, self.zone_share, self.press_share, self.pace = opp
        d = pd.Timestamp("2026-11-04") + pd.Timedelta(days=4 * gi)
        self.game_id = f"{d:%Y-%m-%d}_{self.opp_name.replace(' ', '')}"
        self.events, self.truth = [], []
        self.score = {"GT": 0, "OPP": 0}
        self.on = set()
        self.time_on = {p.name: 0.0 for p in ROSTER}
        self.played = {p.name: 0.0 for p in ROSTER}

    # ------------------------------------------------------------------ util
    def ev(self, period, rem, team, et, player="", **kw):
        self.events.append({"game_id": self.game_id, "opponent": self.opp_name,
                            "game_date": self.game_id[:10], "period": period,
                            "clock": _clock(rem), "team": team, "event_type": et,
                            "player": player, **kw})

    def lineup_quality(self, scheme):
        on = [BY_NAME[n] for n in sorted(self.on)]
        o = sum(p.off for p in on)
        d = sum(p.deff for p in on)
        for pair, bonus in PAIR_BONUS.items():
            if pair <= self.on:
                o += bonus / 2
                d += bonus / 2
        if frozenset(self.on) == HIDDEN_GEM:
            o += GEM_BONUS / 2
            d += GEM_BONUS / 2
        shooters = sum(p.three >= SHOOTER_3P for p in on)
        if scheme.startswith("zone"):
            o += (shooters - 2.5) * 3.0
        if scheme == "press":
            o -= 2.0 * sum(p.tov > .13 for p in on)
        reb = np.mean([p.reb for p in on])
        return o, d, reb

    def tov_prob(self, player: P):
        base = player.tov
        if player.name == "Jalen Okafor":   # acclimatization arc
            base = max(0.10, 0.26 - 0.006 * self.gi)
        return base * 0.6

    # ------------------------------------------------------------ rotation
    def pick_starters(self):
        return {"Marcus Bell", "Devin Carter", "Jalen Okafor", "Chris Whitfield", "Tobi Adeyemi"}

    def valid(self, five):
        pos = [BY_NAME[n].pos for n in five]
        return pos.count("G") >= 1 and pos.count("B") <= 2 and (pos.count("G") + pos.count("W")) >= 3

    def maybe_sub(self, period, rem, elapsed_total):
        rng = self.rng
        if rng.random() < 0.10 and self.gi % 2 == 0 and frozenset(self.on) != HIDDEN_GEM and period == 1 and rem < 700:
            new = set(HIDDEN_GEM)
        else:
            tired = sorted(sorted(self.on), key=lambda n: -self.time_on[n] / BY_NAME[n].minutes)
            if self.time_on[tired[0]] < 200:
                return []
            k = rng.choice([1, 1, 2, 2, 3])
            new = set(self.on)
            bench = [p for p in ROSTER if p.name not in self.on]
            for out in tired[:k]:
                owed = sorted(bench, key=lambda p: self.played[p.name] / max(p.minutes, .05)
                              - rng.random() * 120)
                for cand in owed:
                    trial = (new - {out}) | {cand.name}
                    if self.valid(trial):
                        new = trial
                        bench = [b for b in bench if b.name != cand.name]
                        break
        outs, ins = self.on - new, new - self.on
        for n in outs:
            self.time_on[n] = 0
        self.on = new
        return [("sub_out", n) for n in sorted(outs)] + [("sub_in", n) for n in sorted(ins)]

    # ----------------------------------------------------------------- run
    def run(self):
        rng = self.rng
        scheme = "man_drop"
        self.on = self.pick_starters()
        ball = "GT" if rng.random() < .5 else "OPP"
        prev_lineup_end = None
        for period in (1, 2):
            rem = 1200.0
            explicit = (period == 1 and self.gi % 3 != 0)
            if period == 2:
                if rng.random() < .7:
                    self.on = self.pick_starters()
                else:
                    self.on = prev_lineup_end
            self.ev(period, rem, "", "period_start", lineup=";".join(sorted(self.on)) if explicit else "")
            self.ev(period, rem, "OPP", "scheme_change", opp_defense=scheme)
            pending_subs = []
            last_was_timeout = False
            poss_in_scheme = 0
            while rem > 0:
                # opponent changes defense every so often
                poss_in_scheme += 1
                if ball == "GT" and poss_in_scheme > rng.randint(4, 10):
                    r = rng.random()
                    scheme = (rng.choice(SCHEME_ZONE) if r < self.zone_share else
                              "press" if r < self.zone_share + self.press_share else rng.choice(SCHEME_MAN))
                    poss_in_scheme = 0
                    # student-assistant tag: opponent changed its defense
                    self.ev(period, rem, "OPP", "scheme_change", opp_defense=scheme)
                dur = min(rem, max(4.0, rng.gauss(self.pace if ball == "OPP" else 16, 5)))
                rem_end = rem - dur
                play_type = ""
                if last_was_timeout and ball == "GT":
                    play_type = "ato"
                elif rng.random() < .05 and ball == "GT":
                    play_type = rng.choice(["blob", "slob"])
                lineup_now = frozenset(self.on)
                pts, dead = self.possession(period, rem_end, ball, scheme, play_type)
                for n in self.on:
                    self.time_on[n] += dur
                    self.played[n] += dur
                self.truth.append({"game_id": self.game_id, "period": period, "offense": ball,
                                   "lineup_id": " | ".join(sorted(lineup_now)), "points": pts})
                rem = rem_end
                ball = "OPP" if ball == "GT" else "GT"
                last_was_timeout = False
                if rem <= 0:
                    break
                if dead and rng.random() < .55:
                    if rng.random() < .12:
                        self.ev(period, rem, "GT", "timeout")
                        last_was_timeout = True
                    for et, n in self.maybe_sub(period, rem, 0):
                        self.ev(period, rem, "GT", et, n)
            self.ev(period, 0, "", "period_end")
            prev_lineup_end = set(self.on)
        return self.events, self.truth

    def possession(self, period, rem, team, scheme, play_type):
        """Simulate one possession; returns (points, ended_dead_ball)."""
        rng = self.rng
        o, d, reb = self.lineup_quality(scheme)
        tag = {"play_type": play_type} if play_type else {}
        opp_q = self.opp_q
        if team == "GT":
            edge = (o - 9 - opp_q) / 150
            shooters = [BY_NAME[n] for n in sorted(self.on)]
            dreb_opp = .70 + (0.5 - reb) * .1
            if self.style == "interior":
                dreb_opp += .05
        else:
            edge = (-d + 9 + opp_q) / 150
            if self.style == "interior":
                edge += (0.55 - reb) * .08
            dreb_opp = .70 + (reb - 0.5) * .15
            shooters = None
        pts = 0
        for attempt in range(4):
            # turnover?
            if team == "GT":
                handler = rng.choices(shooters, weights=[p.usage for p in shooters])[0]
                tp = self.tov_prob(handler) + (.05 if scheme == "press" else 0)
            else:
                handler = None
                tp = .16
            if rng.random() < tp:
                stolen = rng.random() < .55
                who = handler.name if handler else "OPP Player"
                self.ev(period, rem, team, "turnover", who if team == "GT" else "", **tag)
                if stolen:
                    stealer = rng.choice(sorted(self.on)) if team == "OPP" else ""
                    self.ev(period, rem, "OPP" if team == "GT" else "GT", "steal", stealer)
                return pts, not stolen
            # shot
            if team == "GT":
                shooter = rng.choices(shooters, weights=[p.usage for p in shooters])[0]
                three = rng.random() < shooter.three_freq + (.08 if scheme.startswith("zone") else 0)
                p3, p2 = shooter.three, shooter.two
                name = shooter.name
            else:
                three = rng.random() < (.45 if self.style == "perimeter" else .30)
                p3, p2 = .34, .50
                name = ""
            if three:
                zone = "corner3" if rng.random() < .3 else "above_break3"
                prob = p3 + edge * .8
            else:
                zone = rng.choices(["rim", "paint", "midrange"], [.5, .25, .25])[0]
                prob = p2 + edge + {"rim": .1, "paint": -.03, "midrange": -.1}[zone]
            x, y = _shot_xy(zone, rng)
            fouled = rng.random() < .11
            made = rng.random() < prob
            shot_kw = dict(shot_zone=zone, shot_x=x, shot_y=y, **tag)
            if fouled and not made:
                self.ev(period, rem, "OPP" if team == "GT" else "GT", "foul",
                        rng.choice(sorted(self.on)) if team == "OPP" else "")
                n_ft = 3 if three else 2
                return pts + self._fts(period, rem, team, name, n_ft, p_make=.72), True
            if made:
                assist = ""
                if team == "GT" and rng.random() < .55:
                    assist = rng.choice([n for n in sorted(self.on) if n != name])
                self.ev(period, rem, team, "shot_made", name, points=3 if three else 2,
                        assist=assist, **shot_kw)
                pts += 3 if three else 2
                self.score[team] += 3 if three else 2
                if fouled:
                    self.ev(period, rem, "OPP" if team == "GT" else "GT", "foul",
                            rng.choice(sorted(self.on)) if team == "OPP" else "")
                    pts += self._fts(period, rem, team, name, 1, p_make=.72)
                return pts, True
            self.ev(period, rem, team, "shot_missed", name, points=3 if three else 2, **shot_kw)
            if team == "OPP" and rng.random() < .35:
                # student-assistant tag: grade the closest GT defender's rotation
                defender = rng.choice(sorted(self.on))
                dp = BY_NAME[defender]
                learn = 0.02 * self.gi if dp.status != "returner" else 0.0
                grade = 0.55 + dp.deff * 0.06 + learn + rng.gauss(0, 0.12) - (0.12 if dp.status != "returner" else 0)
                self.ev(period, rem, "GT", "def_tag", defender, def_grade=round(min(1, max(0, grade)), 2))
            # rebound (last attempt always ends the trip)
            if attempt == 3 or rng.random() < dreb_opp:
                rebounder = "" if team == "GT" else rng.choices(
                    sorted(self.on), weights=[BY_NAME[n].reb for n in sorted(self.on)])[0]
                self.ev(period, rem, "OPP" if team == "GT" else "GT", "rebound_def", rebounder)
                return pts, False
            rebounder = rng.choices(sorted(self.on), weights=[BY_NAME[n].reb for n in sorted(self.on)])[0] \
                if team == "GT" else ""
            self.ev(period, rem, team, "rebound_off", rebounder)
        return pts, False

    def _fts(self, period, rem, team, shooter, n, p_make):
        rng = self.rng
        # Real feeds often list subs *before* the FTs at the same timestamp.
        if team == "GT" and rng.random() < .25:
            subs = self.maybe_sub(period, rem, 0)
            pre_subs = subs
        else:
            pre_subs = []
        pts = 0
        for i in range(1, n + 1):
            made = rng.random() < p_make
            self.ev(period, rem, team, "ft_made" if made else "ft_missed", shooter, ft_num=i, ft_of=n)
            if made:
                pts += 1
                self.score[team] += 1
        if pre_subs:
            # move the sub rows above the FT rows (same clock) to mimic feed ordering
            k = n
            ft_rows = self.events[-k:]
            del self.events[-k:]
            for et, nm in pre_subs:
                self.ev(period, rem, "GT", et, nm)
            self.events.extend(ft_rows)
        if not made:
            # last FT missed -> live rebound, keep it simple: defense gets it
            self.ev(period, rem, "OPP" if team == "GT" else "GT", "rebound_def", "")
        return pts


def generate(seed: int = 7, n_games: int = 28):
    rng = random.Random(seed)
    events, truth = [], []
    schedule = (OPPONENTS + OPPONENTS[4:] + OPPONENTS[:4])[:n_games]   # ACC teams twice
    for gi, opp in enumerate(schedule):
        sim = GameSim(gi, opp, rng)
        e, t = sim.run()
        events += e
        truth += t
    ev = pd.DataFrame(events)
    roster = pd.DataFrame([{
        "player": p.name, "number": p.number, "position": p.pos, "status": p.status,
        "height_in": p.height, "class": {"freshman": "FR", "transfer": "TR", "returner": "RET"}[p.status],
    } for p in ROSTER])
    styles = {o[0]: o[2] for o in OPPONENTS}
    games = (ev.groupby("game_id", sort=False).agg(opponent=("opponent", "first"),
                                                   game_date=("game_date", "first")).reset_index())
    games["opp_style"] = games.opponent.map(styles)
    return ev, pd.DataFrame(truth), roster, games
