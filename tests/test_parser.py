import pandas as pd
import pytest

from lineup_tracker.parser.events import normalize
from lineup_tracker.parser.ncaa_text import normalize_name, parse_line
from lineup_tracker.parser.possessions import process_events
from lineup_tracker.sample import generate

FIVE = ["A", "B", "C", "D", "E"]


def ev(rows):
    base = {"game_id": "g1", "period": 1, "team": "GT", "player": ""}
    return normalize(pd.DataFrame([{**base, **r} for r in rows]))


def start(lineup=FIVE):
    return [{"clock": "20:00", "team": "", "event_type": "period_start", "lineup": ";".join(lineup)}]


@pytest.fixture(scope="module")
def season():
    events, truth, roster, games = generate(n_games=10)
    return process_events(normalize(events)), truth


def test_matches_simulation_ground_truth(season):
    res, truth = season
    p = res.possessions
    assert len(p) == len(truth)
    truth = truth.assign(k=truth.groupby("game_id").cumcount())
    p = p.assign(k=p.groupby("game_id").cumcount())
    m = truth.merge(p, on=["game_id", "k"], suffixes=("_t", "_p"))
    assert (m.lineup_id_t == m.lineup_id_p).all()
    assert (m.offense_t == m.offense_p).all()
    assert (m.points_t == m.points_p).all()
    assert res.issues == []


def test_possessions_alternate_roughly(season):
    p = season[0].possessions
    counts = p.groupby(["game_id", "offense"]).size().unstack()
    assert ((counts.GT - counts.OPP).abs() <= 3).all()


def test_stint_seconds_sum_to_game_length(season):
    st = season[0].stints
    assert st.groupby("game_id").seconds.sum().eq(2400).all()


def test_and_one_is_one_possession():
    r = process_events(ev(start() + [
        {"clock": "19:40", "event_type": "shot_made", "player": "A", "points": 2},
        {"clock": "19:40", "team": "OPP", "event_type": "foul"},
        {"clock": "19:40", "event_type": "ft_made", "player": "A", "ft_num": 1, "ft_of": 1},
        {"clock": "19:20", "team": "OPP", "event_type": "turnover"},
        {"clock": "0:00", "team": "", "event_type": "period_end"},
    ]))
    p = r.possessions
    assert list(p.offense) == ["GT", "OPP"]
    assert p.points.iloc[0] == 3


def test_subs_during_free_throws_credit_shooting_unit():
    r = process_events(ev(start() + [
        {"clock": "15:00", "team": "OPP", "event_type": "foul"},
        {"clock": "15:00", "event_type": "sub_out", "player": "E"},   # feed lists subs first
        {"clock": "15:00", "event_type": "sub_in", "player": "F"},
        {"clock": "15:00", "event_type": "ft_made", "player": "A", "ft_num": 1, "ft_of": 2},
        {"clock": "15:00", "event_type": "ft_made", "player": "A", "ft_num": 2, "ft_of": 2},
        {"clock": "14:40", "team": "OPP", "event_type": "shot_made", "points": 2},
        {"clock": "0:00", "team": "", "event_type": "period_end"},
    ]))
    p = r.possessions
    assert p.iloc[0].lineup_id == "A | B | C | D | E" and p.iloc[0].points == 2
    assert p.iloc[1].lineup_id == "A | B | C | D | F"


def test_infers_second_half_starters_without_declared_lineup():
    rows = start() + [
        {"clock": "0:00", "team": "", "event_type": "period_end"},
        {"period": 2, "clock": "20:00", "team": "", "event_type": "period_start"},
        {"period": 2, "clock": "19:30", "event_type": "shot_made", "player": "F", "points": 2},
        {"period": 2, "clock": "19:00", "event_type": "rebound_def", "player": "B"},
        {"period": 2, "clock": "18:00", "event_type": "sub_out", "player": "C"},
        {"period": 2, "clock": "18:00", "event_type": "sub_in", "player": "G"},
        {"period": 2, "clock": "0:00", "team": "", "event_type": "period_end"},
    ]
    r = process_events(ev(rows))
    first = r.stints[r.stints.period == 2].iloc[0]
    # F and B and C seen first without subbing in; remaining two filled from 1st-half unit
    assert set(first.lineup_id.split(" | ")) >= {"F", "B", "C"}
    assert first.n_players == 5
    assert any("filled from previous period" in i for i in r.issues)


def test_flags_player_not_on_court():
    r = process_events(ev(start() + [
        {"clock": "19:00", "event_type": "shot_made", "player": "Z", "points": 2},
        {"clock": "0:00", "team": "", "event_type": "period_end"},
    ]))
    assert any("Z recorded" in i for i in r.issues)


def test_clutch_tag():
    rows = [{"period": 2, "clock": "20:00", "team": "", "event_type": "period_start", "lineup": ";".join(FIVE)},
            {"period": 2, "clock": "4:00", "event_type": "shot_made", "player": "A", "points": 2},
            {"period": 2, "clock": "0:00", "team": "", "event_type": "period_end"}]
    p = process_events(ev(rows)).possessions
    assert not p.iloc[0].clutch  # started at 20:00
    rows.insert(1, {"period": 2, "clock": "4:30", "team": "OPP", "event_type": "turnover"})
    p = process_events(ev(rows)).possessions
    assert p.iloc[1].clutch


def test_ncaa_text_lines():
    assert normalize_name("SMITH,JOHN") == "John Smith"
    r = parse_line("SMITH,JOHN made Three Point Jumper (Assisted by DOE,JANE)")
    assert r["event_type"] == "shot_made" and r["points"] == 3 and r["assist"] == "Jane Doe"
    assert parse_line("John Smith Substitution In")["event_type"] == "sub_in"
    ft = parse_line("SMITH,JOHN missed Free Throw 2 of 2")
    assert ft["event_type"] == "ft_missed" and ft["ft_num"] == 2 and ft["ft_of"] == 2
    assert parse_line("something weird happened") == "UNPARSED"


def test_roster_page_parsing():
    from lineup_tracker.parser.gt_roster import _bucket, current_season_end_year, parse_roster_html
    from datetime import date
    card = ('<a class="roster-card-item__title-link" data-testid="roster-card-item-link">{n}</a>'
            '<span>{h}</span><span>{w} lbs</span><span>{c}</span><span>{p}</span><span>#{num}</span>')
    page = '<div class="roster-players__group">' + "".join(
        card.format(n=n, h=h, w=w, c=c, p=p, num=num) for n, h, w, c, p, num in [
            ("Colby Garland", "6′1″", 195, "Senior", "Guard", 1),
            ("Jackson McVey", "7′1″", 250, "Sophomore", "Center", 30)]) + "</div>"
    df = parse_roster_html(page)
    assert list(df.player) == ["Colby Garland", "Jackson McVey"]
    assert list(df.height_in) == [73, 85] and list(df.number) == [1, 30]
    assert _bucket("Forward", 79) == "W" and _bucket("Forward", 82) == "B" and _bucket("Guard/Forward", 78) == "W"
    assert current_season_end_year(date(2026, 12, 1)) == 2027 and current_season_end_year(date(2027, 3, 1)) == 2027
