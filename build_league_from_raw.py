#!/usr/bin/env python3
"""build_league_from_raw.py —— 兼容入口（实现位于 src/league/）。"""

from __future__ import annotations

import sys

from src.common.constants import (
    BENCH_SLOTS,
    BYE_FILE,
    IGNORE_FIELDS,
    INJURY_MAP,
    IR_SLOTS,
    NON_SCORING_SLOTS,
    POSITION_MAP,
    PRO_TEAM,
    PROJ_EPSILON,
    RECON_TOLERANCE,
    SLOT_MAP,
)
from src.common.io import atomic_write
from src.common.protocol import say
from src.espn.checkpoints import resolve_week
from src.league.build_cli import main, make_backup
from src.league.builder import (
    build_league,
    build_matchups,
    build_teams,
    rebuild_matchup,
    sync_projection,
    validate,
)
from src.league.diff import diff_report, substantive_changed
from src.league.friend_report import POS_ABBR, sync_friend_report
from src.league.reconcile import (
    assess_matchups,
    assess_side,
    espn_side_players,
    load_byes,
    release_summary,
)
from src.league.roster import (
    build_roster,
    build_roster_entry,
    canon,
    clean_contributions,
    group_of,
    map_injury,
    pick_stat,
    round2,
    round10,
)
from src.models.odds import recompute as recompute_odds

__all__ = [
    "BENCH_SLOTS",
    "BYE_FILE",
    "IGNORE_FIELDS",
    "INJURY_MAP",
    "IR_SLOTS",
    "NON_SCORING_SLOTS",
    "POSITION_MAP",
    "POS_ABBR",
    "PROJ_EPSILON",
    "PRO_TEAM",
    "RECON_TOLERANCE",
    "SLOT_MAP",
    "assess_matchups",
    "assess_side",
    "atomic_write",
    "build_league",
    "build_matchups",
    "build_roster",
    "build_roster_entry",
    "build_teams",
    "canon",
    "clean_contributions",
    "diff_report",
    "espn_side_players",
    "group_of",
    "load_byes",
    "main",
    "make_backup",
    "map_injury",
    "pick_stat",
    "rebuild_matchup",
    "recompute_odds",
    "release_summary",
    "resolve_week",
    "round2",
    "round10",
    "say",
    "substantive_changed",
    "sync_friend_report",
    "sync_projection",
    "validate",
]

if __name__ == "__main__":
    sys.exit(main())
