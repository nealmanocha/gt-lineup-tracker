"""Substitution tracking + possession segmentation.

Walks one game's canonical events in order and produces:

* ``possessions`` – one row per possession with the GT 5-man unit on the floor,
  offense team, points, start/end time, how it started, and context tags.
* ``stints``      – one row per uninterrupted stretch of the same GT five,
  with exact on-court seconds.
* ``issues``      – data-quality notes (inferred starters, impossible lineups,
  players logging stats while "on the bench", ...).

Rules worth knowing
-------------------
* Subs recorded at the same clock time as free throws are applied *after* the
  free throws (the shooter's unit gets credit for the trip), which is how
  substitutions actually work at the scorer's table.
* A possession ends on: made FG (unless an and-1 FT follows), the last FT of a
  trip if made, a defensive rebound by the other team, a turnover, or the end
  of the period. The lineup credited is the one on the floor at the ending
  event (snapshotted before any dead-ball subs that follow it).
* Starters for each period come from an explicit ``lineup`` on the
  ``period_start`` row if present, otherwise they are inferred: anyone whose
  first event of the period is not a ``sub_in`` was on the floor at the tip.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .events import period_length, period_start_elapsed

GT = "GT"
OPP = "OPP"
SUB_EVENTS = {"sub_in", "sub_out"}
DEADBALL_FOLLOWERS = {"foul", "ft_made", "ft_missed", "sub_in", "sub_out", "timeout"}
LIVE_START = {"rebound_def", "steal"}


def other(team: str) -> str:
    return OPP if team == GT else GT


def lineup_key(players) -> str:
    return " | ".join(sorted(players))


@dataclass
class GameResult:
    possessions: pd.DataFrame
    stints: pd.DataFrame
    issues: list = field(default_factory=list)
    event_context: pd.DataFrame = None   # src_order -> lineup_id, poss_num, scheme


# --------------------------------------------------------------------------- #
# Starters
# --------------------------------------------------------------------------- #
def infer_starters(period_events: pd.DataFrame, prev_lineup: set, issues: list,
                   game_id: str, period: int) -> set:
    explicit = period_events[(period_events.event_type == "period_start")
                             & (period_events.lineup != "")]
    if len(explicit):
        players = {p.strip() for p in explicit.iloc[0].lineup.split(";") if p.strip()}
        if len(players) == 5:
            return players
        issues.append(f"{game_id} P{period}: declared lineup has {len(players)} players; inferring")

    gt = period_events[(period_events.team == GT) & (period_events.player != "")]
    starters, subbed_in = [], set()
    for row in gt.itertuples():
        p = row.player
        if p in subbed_in or p in starters:
            continue
        if row.event_type == "sub_in":
            subbed_in.add(p)
        else:
            starters.append(p)
    if len(starters) > 5:
        issues.append(f"{game_id} P{period}: {len(starters)} apparent starters "
                      f"({', '.join(starters)}); keeping first five")
        starters = starters[:5]
    if len(starters) < 5:
        fill = [p for p in sorted(prev_lineup) if p not in starters and p not in subbed_in]
        need = 5 - len(starters)
        if fill:
            issues.append(f"{game_id} P{period}: only {len(starters)} starters visible; "
                          f"filled from previous period: {', '.join(fill[:need])}")
        starters += fill[:need]
    if len(starters) < 5:
        issues.append(f"{game_id} P{period}: could not identify 5 starters ({starters})")
    return set(starters)


# --------------------------------------------------------------------------- #
# Ordering fix-ups
# --------------------------------------------------------------------------- #
def defer_subs_past_free_throws(events: pd.DataFrame) -> pd.DataFrame:
    """Within each timestamp that has free throws, move subs after the last FT."""
    out = []
    for _, grp in events.groupby(["period", "elapsed_s"], sort=False):
        if grp.event_type.isin(["ft_made", "ft_missed"]).any() and grp.event_type.isin(SUB_EVENTS).any():
            is_ft = grp.event_type.isin(["ft_made", "ft_missed"]).to_numpy()
            last_ft = max(i for i, f in enumerate(is_ft) if f)
            # a rebound of a missed final FT belongs to the same trip
            types = grp.event_type.to_list()
            while last_ft + 1 < len(types) and types[last_ft + 1] in ("rebound_def", "rebound_off"):
                last_ft += 1
            subs_before = grp.iloc[:last_ft + 1][grp.iloc[:last_ft + 1].event_type.isin(SUB_EVENTS)]
            rest_before = grp.iloc[:last_ft + 1][~grp.iloc[:last_ft + 1].event_type.isin(SUB_EVENTS)]
            grp = pd.concat([rest_before, subs_before, grp.iloc[last_ft + 1:]])
        out.append(grp)
    return pd.concat(out) if out else events


# --------------------------------------------------------------------------- #
# Main walk
# --------------------------------------------------------------------------- #
def process_game(events: pd.DataFrame) -> GameResult:
    game_id = events.game_id.iloc[0]
    issues: list[str] = []
    poss_rows, stint_rows, ctx_rows = [], [], []
    score = {GT: 0, OPP: 0}
    prev_lineup: set = set()
    stint_counter = 0
    poss_counter = 0

    for period, pev in events.groupby("period", sort=True):
        pev = defer_subs_past_free_throws(pev.reset_index(drop=True))
        rows = list(pev.itertuples(index=False))
        p_start = period_start_elapsed(period)
        p_end = p_start + period_length(period)

        on_court = infer_starters(pev, prev_lineup, issues, game_id, period)

        # stint state
        stint_counter += 1
        stint = {"stint_id": f"{game_id}#{stint_counter}", "lineup": frozenset(on_court),
                 "start_s": p_start, "period": period}
        lineup_dirty = False
        last_sub_time = p_start

        # possession state
        seg_start = p_start
        seg_start_type = "period_start"
        seg = _new_segment()
        pending = None          # deferred made-shot ending
        scheme = ""

        def close_stint(at: float):
            nonlocal stint, stint_counter
            stint_rows.append({
                "game_id": game_id, "stint_id": stint["stint_id"], "period": stint["period"],
                "lineup_id": lineup_key(stint["lineup"]), "n_players": len(stint["lineup"]),
                "start_s": stint["start_s"], "end_s": at, "seconds": at - stint["start_s"],
            })

        def open_stint(at: float):
            nonlocal stint, stint_counter
            stint_counter += 1
            stint = {"stint_id": f"{game_id}#{stint_counter}", "lineup": frozenset(on_court),
                     "start_s": at, "period": period}

        def emit(offense: str, end_s: float, end_type: str, snap_lineup, snap_stint):
            nonlocal seg, seg_start, seg_start_type, poss_counter
            poss_counter += 1
            pts = seg["pts"][offense]
            stray = seg["pts"][other(offense)]
            if stray:
                issues.append(f"{game_id} P{period} @{_fmt(end_s, period)}: {stray} pts by "
                              f"{other(offense)} inside a {offense} possession (tech FTs?)")
            margin_start = seg["margin_start"]
            start_clock = p_end - seg_start
            poss_rows.append({
                "game_id": game_id, "poss_num": poss_counter, "period": period,
                "offense": offense, "points": pts, "stray_points": stray,
                "start_s": seg_start, "end_s": end_s, "duration": end_s - seg_start,
                "start_type": seg_start_type, "end_type": end_type,
                "lineup_id": lineup_key(snap_lineup), "lineup_size": len(snap_lineup),
                "stint_id": snap_stint,
                "gt_margin_start": margin_start,
                "start_clock_s": start_clock,
                "opp_defense": seg["scheme"] or scheme,
                "play_type": seg["play_type"],
                "ato": bool(seg["timeout_by"] == offense and not seg["shot_before_timeout"]),
                "fga": seg["fga"][offense], "fg3a": seg["fg3a"][offense],
                "fta": seg["fta"][offense], "orb": seg["orb"][offense],
                "tov": int(end_type == "turnover"),
            })
            seg_start = end_s
            seg_start_type = {"rebound_def": "def_rebound", "turnover": seg["last_tov_type"],
                              "shot_made": "made_fg", "ft_made": "made_ft"}.get(end_type, end_type)
            seg = _new_segment()
            seg["margin_start"] = score[GT] - score[OPP]
            seg["scheme"] = scheme

        seg["margin_start"] = score[GT] - score[OPP]

        for i, ev in enumerate(rows):
            et, team, t = ev.event_type, ev.team, ev.elapsed_s

            # 1. resolve a pending made-shot ending if this event isn't part of the dead ball
            if pending is not None:
                same_dead_ball = (t == pending["t"] and et in DEADBALL_FOLLOWERS)
                and_one = same_dead_ball and et in ("ft_made", "ft_missed") and team == pending["team"]
                if and_one:
                    pending = None   # the FT trip will end the possession
                elif not same_dead_ball:
                    emit(pending["team"], pending["t"], "shot_made", pending["lineup"], pending["stint"])
                    pending = None

            # 2. lineup changes take effect at the next non-sub event
            if et in SUB_EVENTS:
                if team == GT and ev.player:
                    if et == "sub_in":
                        on_court.add(ev.player)
                    else:
                        if ev.player not in on_court:
                            issues.append(f"{game_id} P{period} @{ev.clock}: {ev.player} subbed out "
                                          f"but was not tracked on court")
                        on_court.discard(ev.player)
                    lineup_dirty = True
                    last_sub_time = t
                continue
            if lineup_dirty:
                if frozenset(on_court) != stint["lineup"]:
                    if len(on_court) != 5:
                        issues.append(f"{game_id} P{period} @{ev.clock}: GT has {len(on_court)} "
                                      f"on court after subs: {sorted(on_court)}")
                    close_stint(last_sub_time)
                    open_stint(last_sub_time)
                lineup_dirty = False

            # 3. sanity: a GT player logging a stat must be on the floor
            if team == GT and ev.player and et not in ("timeout", "period_start", "period_end", "scheme_change") \
                    and ev.player not in on_court:
                issues.append(f"{game_id} P{period} @{ev.clock}: {ev.player} recorded '{et}' "
                              f"while not tracked on court (missing sub?)")

            if ev.opp_defense:
                scheme = ev.opp_defense
            ctx_rows.append((ev.src_order, lineup_key(on_court), poss_counter + 1, scheme))
            if ev.opp_defense:
                if not seg["any_action"]:
                    seg["scheme"] = scheme
            if ev.play_type and not seg["play_type"]:
                seg["play_type"] = ev.play_type

            # 4. scoring + box counts
            if et in ("shot_made", "ft_made"):
                score[team] += ev.points
                seg["pts"][team] += ev.points
            if et in ("shot_made", "shot_missed"):
                seg["fga"][team] += 1
                if ev.shot_zone in ("corner3", "above_break3") or ev.points == 3:
                    seg["fg3a"][team] += 1
                seg["any_action"] = True
                seg["shot_taken"] = True
            if et in ("ft_made", "ft_missed"):
                seg["fta"][team] += 1
                seg["any_action"] = True
            if et == "rebound_off":
                seg["orb"][team] += 1
            if et == "timeout" and team in (GT, OPP):
                seg["timeout_by"] = team
                seg["shot_before_timeout"] = seg["shot_taken"]
            if et == "foul":
                seg["any_action"] = True

            # 5. possession endings
            if et == "shot_made":
                pending = {"team": team, "t": t, "lineup": set(on_court), "stint": stint["stint_id"]}
            elif et in ("ft_made", "ft_missed") and _last_ft_of_trip(rows, i):
                if et == "ft_made":
                    emit(team, t, "ft_made", on_court, stint["stint_id"])
            elif et == "rebound_def" and team in (GT, OPP):
                if seg["any_action"]:
                    emit(other(team), t, "rebound_def", on_court, stint["stint_id"])
            elif et == "turnover" and team in (GT, OPP):
                seg["last_tov_type"] = "steal" if _adjacent_steal(rows, i) else "dead_ball_tov"
                emit(team, t, "turnover", on_court, stint["stint_id"])
            elif et == "period_end":
                break

        if pending is not None:
            emit(pending["team"], pending["t"], "shot_made", pending["lineup"], pending["stint"])
        trailing = _trailing_offense(rows)
        if seg["any_action"] and trailing:
            emit(trailing, p_end, "period_end", on_court, stint["stint_id"])
        close_stint(p_end)
        prev_lineup = set(on_court)

    poss = pd.DataFrame(poss_rows)
    stints = pd.DataFrame(stint_rows)
    if len(stints):
        stints = stints[stints.seconds > 0].reset_index(drop=True)
    if len(poss):
        poss["clutch"] = (poss.period >= 2) & (poss.start_clock_s <= 300) & (poss.gt_margin_start.abs() <= 5)
        poss["transition"] = poss.start_type.isin(["def_rebound", "steal"]) & (poss.duration <= 8)
        poss.loc[poss.play_type == "transition", "transition"] = True
        poss.loc[poss.play_type == "ato", "ato"] = True
    ctx = pd.DataFrame(ctx_rows, columns=["src_order", "lineup_id", "poss_num", "scheme"])
    return GameResult(poss, stints, issues, ctx)


# --------------------------------------------------------------------------- #
def _new_segment():
    return {"pts": {GT: 0, OPP: 0}, "fga": {GT: 0, OPP: 0}, "fg3a": {GT: 0, OPP: 0},
            "fta": {GT: 0, OPP: 0}, "orb": {GT: 0, OPP: 0},
            "any_action": False, "shot_taken": False, "timeout_by": None,
            "shot_before_timeout": False, "scheme": "", "play_type": "",
            "last_tov_type": "", "margin_start": 0}


def _last_ft_of_trip(rows, i) -> bool:
    ev = rows[i]
    if pd.notna(ev.ft_num) and pd.notna(ev.ft_of):
        return int(ev.ft_num) >= int(ev.ft_of)
    for nxt in rows[i + 1:]:
        if nxt.event_type in SUB_EVENTS or nxt.event_type in ("timeout", "foul"):
            continue
        return not (nxt.event_type in ("ft_made", "ft_missed") and nxt.team == ev.team)
    return True


def _adjacent_steal(rows, i) -> bool:
    """Was this turnover a live-ball steal? (steal logged just before or after it)"""
    ev = rows[i]
    for j in (i - 1, i + 1, i + 2):
        if 0 <= j < len(rows) and rows[j].elapsed_s == ev.elapsed_s \
                and rows[j].event_type == "steal" and rows[j].team != ev.team:
            return True
    return False


def _trailing_offense(rows):
    """Team holding the ball when the period ended (for the final partial possession)."""
    for ev in reversed(rows):
        if ev.event_type in ("shot_missed", "rebound_off", "ft_missed", "foul", "jump_ball"):
            if ev.event_type == "foul":
                return other(ev.team) if ev.team in (GT, OPP) else None
            return ev.team if ev.team in (GT, OPP) else None
        if ev.event_type in ("shot_made", "ft_made", "rebound_def", "turnover"):
            return None   # possession already closed; nothing trailing
    return None


def _fmt(elapsed, period):
    rem = period_start_elapsed(period) + period_length(period) - elapsed
    return f"{int(rem // 60)}:{int(rem % 60):02d}"


def process_events(events: pd.DataFrame) -> GameResult:
    """Process every game in a canonical event frame."""
    results = [process_game(g) for _, g in events.groupby("game_id", sort=False)]
    poss = pd.concat([r.possessions for r in results], ignore_index=True) if results else pd.DataFrame()
    stints = pd.concat([r.stints for r in results], ignore_index=True) if results else pd.DataFrame()
    issues = [msg for r in results for msg in r.issues]
    ctx = pd.concat([r.event_context for r in results], ignore_index=True) if results else pd.DataFrame()
    return GameResult(poss, stints, issues, ctx)
