# GT Lineup Lab — Team Handoff

## Fall 2026 Progress

- Integrated real Georgia Tech basketball play-by-play data.
- Developed possession-level lineup reconstruction.
- Implemented ridge regression-based player impact and lineup synergy.
- Built newcomer acclimatization and opponent matchup analytics.
- Developed an interactive analytics dashboard.

## Spring 2027 Priorities

- Continue importing and validating regular-season games.
- Establish recurring feedback sessions with coaching staff.
- Validate lineup synergy and matchup recommendations.
- Expand opponent lineup tracking and contextual tagging.
- Integrate player-tracking data for spatial analysis.

## Validation Considerations

Final-score reconciliation verifies scoring consistency but does not
independently establish lineup reconstruction accuracy.

Early-season lineup ratings and player on/off comparisons should be
interpreted cautiously due to limited sample sizes and confounding factors.

## Local Development and Validation

- Install dependencies using pip install -e ".[dev]".
- Launch the dashboard using lineup-tracker serve.
- Refresh completed games using lineup-tracker update.
- Run pytest to validate the implementation.