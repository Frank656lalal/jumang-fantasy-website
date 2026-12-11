#!/usr/bin/env python3
"""release_check.py —— 兼容入口（实现位于 src/league/release_cli.py）。"""

from __future__ import annotations

import sys

from src.common.protocol import emit_release as emit
from src.common.protocol import say
from src.league.release_cli import (
    _f,
    _fake_payload,
    _fake_stat,
    latest_payload,
    main,
    run_check,
    self_test,
)

__all__ = [
    "_f",
    "_fake_payload",
    "_fake_stat",
    "emit",
    "latest_payload",
    "main",
    "run_check",
    "say",
    "self_test",
]

if __name__ == "__main__":
    sys.exit(main())
