#!/usr/bin/env python3
"""fetch_espn_auto.py —— 兼容入口（实现位于 src/espn/）。"""

from __future__ import annotations

import sys
from datetime import timezone

from src.common.config import load_dotenv_if_present
from src.common.constants import BJT
from src.common.protocol import emit_sync as emit
from src.common.protocol import redact, say
from src.espn.archive import KEEP_ARCHIVES
from src.espn.archive import archive_payload as _archive_payload
from src.espn.checkpoints import (
    CHECKPOINTS,
    WINDOW_AFTER,
    WINDOW_BEFORE,
    find_checkpoint,
    next_checkpoint,
)
from src.espn.cli import DEFAULT_LEAGUE_ID, assess_release, fail, main
from src.espn.client import fetch_league_payload, fetch_scoreboard
from src.espn.credentials import (
    EXPECTED_SCORING_ITEMS_MIN,
    EXPECTED_TEAMS,
    check_credentials,
    cookie_problem,
    read_cookies,
)


def archive_payload(root, season, week, raw, now_utc, keep_archives=None):
    limit = KEEP_ARCHIVES if keep_archives is None else keep_archives
    return _archive_payload(root, season, week, raw, now_utc, keep_archives=limit)


__all__ = [
    "BJT",
    "CHECKPOINTS",
    "DEFAULT_LEAGUE_ID",
    "EXPECTED_SCORING_ITEMS_MIN",
    "EXPECTED_TEAMS",
    "KEEP_ARCHIVES",
    "WINDOW_AFTER",
    "WINDOW_BEFORE",
    "archive_payload",
    "assess_release",
    "check_credentials",
    "cookie_problem",
    "emit",
    "fail",
    "fetch_league_payload",
    "fetch_scoreboard",
    "find_checkpoint",
    "load_dotenv_if_present",
    "main",
    "next_checkpoint",
    "read_cookies",
    "redact",
    "say",
    "timezone",
]

if __name__ == "__main__":
    sys.exit(main())
