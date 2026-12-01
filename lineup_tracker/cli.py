"""Command line entry point.

    lineup-tracker update               # pull the real GT roster + every completed game (default)
    lineup-tracker demo                 # load the synthetic sample season instead
    lineup-tracker load events.csv      # load canonical event CSV(s)
    lineup-tracker load-ncaa raw.csv --game-id 2026-11-04_UNF --opponent "North Florida"
    lineup-tracker load-espn --season 2027 --roster data/real/roster.csv   # all completed GT games from ESPN
    lineup-tracker roster roster.csv    # load/refresh roster (player,number,position,status,class,height_in)
    lineup-tracker tag 2026-11-04_UNF 1 12:31 zone_23 --by "Jordan"
    lineup-tracker build                # re-derive possessions/stints/tags
    lineup-tracker report               # print top lineups / pairs / gems
    lineup-tracker serve                # dashboard at http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import pandas as pd

DEFAULT_DB = os.environ.get("LINEUP_DB", str(Path(__file__).resolve().parent.parent / "data" / "lineups.db"))
CACHE = str(Path(DEFAULT_DB).parent / "real" / "raw")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="lineup-tracker", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=DEFAULT_DB)
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("update", help="fetch the official GT roster and all completed games from ESPN")
    u.add_argument("--season", type=int, help="year the season ends (default: current season)")
    d = sub.add_parser("demo"); d.add_argument("--seed", type=int, default=7)
    d.add_argument("--export", help="also write sample CSVs to this folder")
    l = sub.add_parser("load"); l.add_argument("paths", nargs="+")
    n = sub.add_parser("load-ncaa"); n.add_argument("path"); n.add_argument("--game-id", required=True)
    n.add_argument("--opponent", default=""); n.add_argument("--date", default="")
    e = sub.add_parser("load-espn", help="load every completed game for a season from ESPN")
    e.add_argument("--season", type=int, required=True, help="year the season ends, e.g. 2027 for 2026-27")
    e.add_argument("--roster", help="roster CSV to load first (names are matched to it)")
    e.add_argument("--team-id", default="59", help="ESPN team id (Georgia Tech = 59)")
    e.add_argument("--cache", default=str(Path(DEFAULT_DB).parent / "real" / "raw"))
    r = sub.add_parser("roster"); r.add_argument("path")
    t = sub.add_parser("tag"); t.add_argument("game_id"); t.add_argument("period", type=int)
    t.add_argument("clock"); t.add_argument("scheme"); t.add_argument("--by", default="")
    sub.add_parser("build")
    sub.add_parser("report")
    s = sub.add_parser("serve"); s.add_argument("--host", default="127.0.0.1"); s.add_argument("--port", type=int, default=8000)
    a = ap.parse_args(argv)

    from .db.store import Store
    from .parser.events import load_csv
    from .pipeline import Season, build

    if a.cmd == "serve":
        import uvicorn
        os.environ["LINEUP_DB"] = a.db
        st = Store(a.db)
        if st.games().empty:
            print("No data yet — loading the real Georgia Tech season (first run only)…")
            try:
                from .pipeline import update_real_data
                update_real_data(st, cache_dir=CACHE)
            except Exception as exc:  # offline etc. — still start the server
                print(f"Couldn't fetch real data ({exc}). Run `lineup-tracker update` when online, "
                      f"or `lineup-tracker demo` for the synthetic season.")
        print(f"Dashboard → http://{a.host}:{a.port}")
        uvicorn.run("lineup_tracker.api:app", host=a.host, port=a.port)
        return

    st = Store(a.db)
    if a.cmd == "update":
        from .pipeline import update_real_data
        update_real_data(st, a.season, cache_dir=CACHE)
    elif a.cmd == "demo":
        from .sample import generate
        ev, _, roster, games = generate(seed=a.seed)
        st.delete_games("espn")
        st.replace_roster(roster)
        if a.export:
            out = Path(a.export); out.mkdir(parents=True, exist_ok=True)
            ev.to_csv(out / "events.csv", index=False)
            roster.to_csv(out / "roster.csv", index=False)
            games.to_csv(out / "games.csv", index=False)
            print(f"wrote sample CSVs to {out}/")
        st.upsert_roster(roster)
        st.load_events(ev, games, source="synthetic")
        _report_build(build(st))
    elif a.cmd == "load":
        for p in a.paths:
            ev = load_csv(p)
            st.load_events(ev, source="csv")
            print(f"loaded {p}: {ev.game_id.nunique()} games, {len(ev)} events")
        _report_build(build(st))
    elif a.cmd == "load-ncaa":
        from .parser.ncaa_text import parse_ncaa_csv
        ev, un = parse_ncaa_csv(a.path, a.game_id, opponent=a.opponent, game_date=a.date)
        st.load_events(ev, source="ncaa_text")
        print(f"loaded {len(ev)} events; {len(un)} lines could not be parsed")
        if len(un):
            print(un.head(20).to_string(index=False))
        _report_build(build(st))
    elif a.cmd == "load-espn":
        from .parser.espn import box_check, fetch_game, fetch_schedule, game_to_events
        if a.roster:
            roster = pd.read_csv(a.roster)
        else:
            from .parser.gt_roster import fetch_roster
            roster = fetch_roster(a.season)
        st.replace_roster(roster)
        sch = fetch_schedule(a.season, a.team_id)
        done = sch[sch.completed]
        games = []
        for g in done.itertuples():
            raw = fetch_game(g.event_id, a.cache)
            ev = game_to_events(raw, roster if len(roster) else None, a.team_id)
            bc = box_check(raw, ev, a.team_id)
            ok = "✓" if bc["final"] == bc["parsed"] else f"✗ parsed {bc['parsed']}"
            print(f"{g.date} vs {g.opponent:<18} final {bc['final']['GT']}-{bc['final']['OPP']} {ok}")
            games.append({"game_id": ev.game_id.iloc[0], "opponent": g.opponent, "game_date": g.date,
                          "venue": g.venue})
            st.load_events(ev, pd.DataFrame(games[-1:]), source="espn")
        print(f"loaded {len(done)} completed games ({len(sch) - len(done)} still to play)")
        _report_build(build(st))
    elif a.cmd == "roster":
        st.upsert_roster(pd.read_csv(a.path))
        print("roster updated")
    elif a.cmd == "tag":
        st.add_scheme_tag(a.game_id, a.period, a.clock, a.scheme, a.by)
        _report_build(build(st))
    elif a.cmd == "build":
        _report_build(build(st))
    elif a.cmd == "report":
        S = Season(st)
        pd.set_option("display.width", 200)
        cols = ["poss", "minutes", "ortg", "drtg", "net", "synergy", "adj_net"]
        print("\nTop lineups (40+ poss) by Adjusted Net\n" +
              S.lineups(min_poss=40).sort_values("adj_net", ascending=False)[cols].head(10).round(1).to_string())
        print("\nBest 2-man synergy\n" + S.pairs.sort_values("synergy", ascending=False)
              [["player_a", "player_b", "poss", "synergy", "apart_share"]].head(8).round(2).to_string(index=False))
        print("\nHidden gems\n" + S.hidden_gems()[["minutes", "poss", "net", "adj_net"]].head(5).round(1).to_string())


def _report_build(issues):
    print(f"build complete — {len(issues)} data-quality notes")
    for m in issues[:15]:
        print("  •", m)


if __name__ == "__main__":
    main()
