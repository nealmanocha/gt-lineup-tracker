import pytest
from fastapi.testclient import TestClient

from lineup_tracker.db.store import Store
from lineup_tracker.pipeline import Season, build
from lineup_tracker.sample import HIDDEN_GEM, generate


@pytest.fixture(scope="module")
def season(tmp_path_factory):
    db = tmp_path_factory.mktemp("db") / "t.db"
    st = Store(db)
    ev, _, roster, games = generate()
    st.upsert_roster(roster)
    st.load_events(ev, games, source="synthetic")
    assert build(st) == []
    return Season(st)


def test_sql_view_matches_pandas(season):
    sql = season.store.con.execute(
        "SELECT ortg FROM v_lineup_ratings ORDER BY poss_off DESC LIMIT 1").fetchone()[0]
    top = season.lineups().sort_values("poss_off", ascending=False).iloc[0]
    assert abs(sql - top.ortg) < 1e-6


def test_hidden_gem_is_found(season):
    gem = " | ".join(sorted(HIDDEN_GEM))
    assert season.hidden_gems().index[0] == gem
    assert season.lineup_syn.sort_values("synergy", ascending=False).index[0] == gem


def test_planted_pair_ranks_high(season):
    pairs = season.pairs.sort_values("synergy", ascending=False).reset_index(drop=True)
    hit = pairs[(pairs.player_a == "Andre Whitaker") & (pairs.player_b == "Devin Carter")]
    assert hit.index[0] < 5 and hit.synergy.iloc[0] > 0


def test_freshman_turnovers_trend_down(season):
    assert season.newcomers().loc["Jalen Okafor", "trend_tov"] < 0


def test_filters(season):
    zone = season.lineups(defense="zone")
    clutch = season.lineups(situation="clutch")
    assert zone.poss.sum() < season.lineups().poss.sum()
    assert clutch.poss.sum() > 0


def test_matchup_respects_constraints(season):
    res = season.matchup("interior", constraints={"min_shooters": 3, "max_bigs": 1})
    assert len(res) and (res.shooters >= 3).all() and (res.bigs <= 1).all()


def test_scheme_tag_rebuild(season):
    st = season.store
    gid = season.games.game_id.iloc[0]
    before = season.lineups(defense="zone_131").poss.sum()
    tid = st.add_scheme_tag(gid, 1, "19:59", "zone_131", "test")
    build(st)
    after = Season(st).lineups(defense="zone_131").poss.sum()
    st.delete_scheme_tag(tid)
    build(st)
    assert after > before


def test_api_smoke(season, monkeypatch):
    from lineup_tracker import api
    api._state.clear()
    api._state["store"] = season.store
    c = TestClient(api.app)
    assert c.get("/api/summary").json()["games"] == 28
    assert len(c.get("/api/lineups?min_poss=50").json()) > 0
    assert c.get("/api/pairs").status_code == 200
    assert c.get("/api/newcomers").status_code == 200
    assert c.get("/api/gems").status_code == 200
    assert c.get("/api/shots").json()["fga"] > 0
    assert c.post("/api/matchup", json={"profile": "zone"}).status_code == 200
    assert c.post("/api/schemes", json={"game_id": "x", "period": 1, "clock": "1:00", "scheme": "bogus"}).status_code == 400
    assert c.get("/").status_code == 200
