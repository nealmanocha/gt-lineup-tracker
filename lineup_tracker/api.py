"""FastAPI backend + static dashboard.

Run:  lineup-tracker serve        (or: uvicorn lineup_tracker.api:app --reload)
"""

from __future__ import annotations

import io
import math
import os
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .db.store import VALID_SCHEMES, Store
from .metrics.analytics import PROFILES
from .metrics.ratings import FILTERS
from .parser.events import normalize
from .parser.ncaa_text import parse_ncaa_frame
from .pipeline import Season, build

DB_PATH = os.environ.get("LINEUP_DB", str(Path(__file__).resolve().parent.parent / "data" / "lineups.db"))
WEB = Path(__file__).resolve().parent.parent / "web"

app = FastAPI(title="GT Lineup Synergy Tracker")
_state: dict = {}


def store() -> Store:
    if "store" not in _state:
        _state["store"] = Store(DB_PATH)
    return _state["store"]


def season() -> Season:
    if "season" not in _state:
        _state["season"] = Season(store())
    return _state["season"]


def refresh():
    build(store())
    _state.pop("season", None)


def clean(x):
    """Make pandas/numpy output JSON-safe (NaN -> null)."""
    if isinstance(x, pd.DataFrame):
        return [clean(r) for r in x.reset_index().to_dict("records")]
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.floating, float)):
        return None if math.isnan(x) or math.isinf(x) else round(float(x), 3)
    if isinstance(x, np.bool_):
        return bool(x)
    if x is pd.NA:
        return None
    return x


# --------------------------------------------------------------------- reads
@app.get("/api/summary")
def summary():
    S = season()
    p = S.poss
    if p.empty:
        return {"games": 0, "possessions": 0, "empty": True}
    o, d = p[p.offense == "GT"], p[p.offense == "OPP"]
    return clean({
        "games": int(p.game_id.nunique()), "possessions": len(p),
        "ortg": 100 * o.points.mean(), "drtg": 100 * d.points.mean(),
        "net": 100 * o.points.mean() - 100 * d.points.mean(),
        "lineups_used": int(p[p.lineup_size == 5].lineup_id.nunique()),
        "issues": len(store().issues()),
        "situations": list(FILTERS), "schemes": sorted(VALID_SCHEMES),
        "profiles": list(PROFILES), "game_list": clean(S.games),
        "roster": clean(S.roster),
        "sources": sorted(set(S.games.source.dropna())),
    })


@app.get("/api/lineups")
def lineups(situation: str = "all", defense: str = "", min_poss: int = 0, game: str = ""):
    S = season()
    t = S.lineups(situation, defense or None, min_poss, [game] if game else None)
    return clean(t.drop(columns=[c for c in t.columns if c.startswith("opp_") and c not in
                                 ("opp_tov_pct", "opp_three_rate")], errors="ignore"))


@app.get("/api/players")
def players():
    return clean(season().players())


@app.get("/api/pairs")
def pairs():
    S = season()
    return {"pairs": clean(S.pairs), "players": sorted(S.model.off.index)}


@app.get("/api/gems")
def gems(max_minutes: float | None = None, min_poss: int = 25):
    return clean(season().hidden_gems(max_minutes, min_poss))


@app.get("/api/newcomers")
def newcomers():
    S = season()
    return {"summary": clean(S.newcomers()), "trajectory": clean(S.trajectory),
            "elevation": clean(S.elevation())}


@app.get("/api/shots")
def shots(lineup_id: str = "", team: str = "GT"):
    return clean(season().shots(lineup_id or None, team))


class MatchupReq(BaseModel):
    profile: str = "balanced"
    weights: dict[str, float] = {}
    constraints: dict[str, int] = {}
    top: int = 15


@app.post("/api/matchup")
def matchup(req: MatchupReq):
    return {"profile": PROFILES.get(req.profile), "results":
            clean(season().matchup(req.profile, req.weights, req.constraints, req.top))}


@app.get("/api/issues")
def issues():
    return store().issues()


@app.get("/api/tags")
def tags():
    return clean(store().tag_counts())


# -------------------------------------------------------------------- writes
class SchemeTag(BaseModel):
    game_id: str
    period: int
    clock: str
    scheme: str
    tagged_by: str = ""
    note: str = ""


@app.get("/api/schemes")
def list_schemes(game_id: str = ""):
    return clean(store().scheme_log(game_id or None))


@app.post("/api/schemes")
def add_scheme(tag: SchemeTag):
    try:
        tid = store().add_scheme_tag(**tag.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    refresh()
    return {"id": tid}


@app.delete("/api/schemes/{tag_id}")
def delete_scheme(tag_id: int):
    store().delete_scheme_tag(tag_id)
    refresh()
    return {"ok": True}


@app.post("/api/upload")
async def upload(file: UploadFile = File(...), fmt: str = Form("canonical"), game_id: str = Form(""),
                 opponent: str = Form(""), game_date: str = Form("")):
    raw = pd.read_csv(io.BytesIO(await file.read()), dtype={"clock": str})
    unparsed = []
    try:
        if fmt == "ncaa_text":
            if not game_id:
                raise HTTPException(400, "game_id is required for NCAA text uploads")
            ev, un = parse_ncaa_frame(raw, game_id, opponent=opponent, game_date=game_date)
            unparsed = clean(un)
        else:
            ev = normalize(raw)
    except ValueError as e:
        raise HTTPException(400, str(e))
    store().load_events(ev, source=fmt)
    refresh()
    return {"games": sorted(ev.game_id.unique()), "events": len(ev), "unparsed": unparsed,
            "issues": store().issues()[:50]}


@app.post("/api/refresh")
def refresh_real():
    """Pull the latest roster + completed games from ramblinwreck.com / ESPN."""
    from .pipeline import update_real_data
    log: list[str] = []
    try:
        res = update_real_data(store(), cache_dir=str(Path(DB_PATH).parent / "real" / "raw"), log=log.append)
    except Exception as e:
        raise HTTPException(502, f"couldn't reach the data source: {e}")
    _state.pop("season", None)
    return {**res, "log": log}


@app.post("/api/rebuild")
def rebuild():
    refresh()
    return {"issues": len(store().issues())}


# -------------------------------------------------------------------- static
app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")
