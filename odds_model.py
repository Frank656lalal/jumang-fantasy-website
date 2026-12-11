#!/usr/bin/env python3
"""odds_model.py —— 兼容入口（实现位于 src/models/odds.py）。"""

from __future__ import annotations

import sys

from src.models.odds import (
    CORE_FIELDS,
    DIVISIONS,
    ENUM_LIMIT,
    MC_SAMPLES,
    PLAYOFF_TEAMS,
    WILDCARDS,
    _apply_outcome,
    _build_states,
    _canon,
    _evaluate,
    _mode,
    _rate,
    _remaining_games,
    _state_key,
    main,
    recompute,
)

__all__ = [
    "CORE_FIELDS",
    "DIVISIONS",
    "ENUM_LIMIT",
    "MC_SAMPLES",
    "PLAYOFF_TEAMS",
    "WILDCARDS",
    "_apply_outcome",
    "_build_states",
    "_canon",
    "_evaluate",
    "_mode",
    "_rate",
    "_remaining_games",
    "_state_key",
    "main",
    "recompute",
]

if __name__ == "__main__":
    sys.exit(main())
