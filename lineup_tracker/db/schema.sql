-- Lineup Synergy & Player Acclimatization Tracker — SQLite schema
--
-- Layers
--   1. Raw / reference : games, players, events            (what the feed + taggers say)
--   2. Derived          : stints, possessions, lineups       (rebuilt by `lineup-tracker build`)
--   3. Context tags     : scheme_log, possession_tags        (zone vs man, clutch, ATO, BLOB/SLOB...)
--
-- Derived tables are disposable: delete them and rebuild from events at any time.
-- Raw tables and scheme_log are the source of truth and are never rewritten by the pipeline.

PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------- reference
CREATE TABLE IF NOT EXISTS games (
    game_id      TEXT PRIMARY KEY,           -- "2026-11-04_NorthFlorida"
    game_date    TEXT,
    opponent     TEXT,
    opp_style    TEXT,                        -- interior | perimeter | balanced | halfcourt ...
    venue        TEXT,                        -- home | away | neutral
    source       TEXT,                        -- ncaa_text | sportradar | manual | synthetic
    loaded_at    TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS players (
    player       TEXT PRIMARY KEY,           -- display name used in the feed
    number       INTEGER,
    position     TEXT,                        -- G | W | B
    status       TEXT,                        -- returner | transfer | freshman
    class        TEXT,
    height_in    INTEGER
);

-- -------------------------------------------------------------------- raw
CREATE TABLE IF NOT EXISTS events (
    game_id      TEXT NOT NULL REFERENCES games(game_id) ON DELETE CASCADE,
    src_order    INTEGER NOT NULL,            -- order within the source feed
    period       INTEGER NOT NULL,
    clock        TEXT NOT NULL,               -- time remaining "MM:SS"
    elapsed_s    REAL NOT NULL,               -- seconds since tip
    team         TEXT,                        -- GT | OPP
    event_type   TEXT NOT NULL,
    player       TEXT,
    points       INTEGER DEFAULT 0,
    assist       TEXT,
    shot_zone    TEXT,
    shot_x       REAL,
    shot_y       REAL,
    ft_num       INTEGER,
    ft_of        INTEGER,
    opp_defense  TEXT,
    play_type    TEXT,
    def_grade    REAL,
    lineup       TEXT,
    PRIMARY KEY (game_id, src_order)
);
CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type);

-- Manual scheme log from student assistants (film room or live).
-- Merged into the event stream as `scheme_change` rows at build time.
CREATE TABLE IF NOT EXISTS scheme_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id      TEXT NOT NULL REFERENCES games(game_id) ON DELETE CASCADE,
    period       INTEGER NOT NULL,
    clock        TEXT NOT NULL,               -- scheme takes effect from this time
    scheme       TEXT NOT NULL,               -- zone_23 | zone_32 | zone_131 | man_drop | man_switch | man_hedge | press
    tagged_by    TEXT,
    note         TEXT,
    created_at   TEXT DEFAULT CURRENT_TIMESTAMP
);

-- ---------------------------------------------------------------- derived
CREATE TABLE IF NOT EXISTS lineups (
    lineup_id    TEXT PRIMARY KEY,            -- "A | B | C | D | E" (sorted)
    p1 TEXT, p2 TEXT, p3 TEXT, p4 TEXT, p5 TEXT
);

CREATE TABLE IF NOT EXISTS stints (
    stint_id     TEXT PRIMARY KEY,            -- "<game_id>#<n>"
    game_id      TEXT NOT NULL REFERENCES games(game_id) ON DELETE CASCADE,
    period       INTEGER,
    lineup_id    TEXT,
    n_players    INTEGER,
    start_s      REAL,
    end_s        REAL,
    seconds      REAL,
    duration_bucket TEXT                      -- <1m | 1-3m | 3-5m | 5m+
);
CREATE INDEX IF NOT EXISTS idx_stints_lineup ON stints(lineup_id);

CREATE TABLE IF NOT EXISTS possessions (
    game_id      TEXT NOT NULL REFERENCES games(game_id) ON DELETE CASCADE,
    poss_num     INTEGER NOT NULL,
    period       INTEGER,
    offense      TEXT,                        -- GT | OPP
    points       INTEGER,
    stray_points INTEGER,
    start_s      REAL,
    end_s        REAL,
    duration     REAL,
    start_type   TEXT,                        -- period_start | made_fg | made_ft | def_rebound | steal | dead_ball_tov
    end_type     TEXT,
    lineup_id    TEXT,
    lineup_size  INTEGER,
    stint_id     TEXT,
    gt_margin_start INTEGER,
    start_clock_s REAL,
    opp_defense  TEXT,
    play_type    TEXT,
    ato          INTEGER,
    clutch       INTEGER,
    transition   INTEGER,
    fga INTEGER, fg3a INTEGER, fta INTEGER, orb INTEGER, tov INTEGER,
    PRIMARY KEY (game_id, poss_num)
);
CREATE INDEX IF NOT EXISTS idx_poss_lineup ON possessions(lineup_id);
CREATE INDEX IF NOT EXISTS idx_poss_def ON possessions(opp_defense);

-- Long-form tags so new situation types can be added without a migration.
CREATE TABLE IF NOT EXISTS possession_tags (
    game_id      TEXT NOT NULL,
    poss_num     INTEGER NOT NULL,
    tag          TEXT NOT NULL,               -- clutch | ato | blob | slob | transition | zone | man | press | stint:<bucket>
    PRIMARY KEY (game_id, poss_num, tag),
    FOREIGN KEY (game_id, poss_num) REFERENCES possessions(game_id, poss_num) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_tags_tag ON possession_tags(tag);

CREATE TABLE IF NOT EXISTS data_issues (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id      TEXT,
    message      TEXT,
    created_at   TEXT DEFAULT CURRENT_TIMESTAMP
);

-- Handy view: lineup ratings straight from SQL.
CREATE VIEW IF NOT EXISTS v_lineup_ratings AS
SELECT lineup_id,
       SUM(offense = 'GT')                                         AS poss_off,
       SUM(CASE WHEN offense = 'GT'  THEN points ELSE 0 END)       AS pts_for,
       SUM(offense = 'OPP')                                        AS poss_def,
       SUM(CASE WHEN offense = 'OPP' THEN points ELSE 0 END)       AS pts_against,
       100.0 * SUM(CASE WHEN offense = 'GT' THEN points ELSE 0 END) / NULLIF(SUM(offense = 'GT'), 0)  AS ortg,
       100.0 * SUM(CASE WHEN offense = 'OPP' THEN points ELSE 0 END) / NULLIF(SUM(offense = 'OPP'), 0) AS drtg
FROM possessions
WHERE lineup_size = 5
GROUP BY lineup_id;
