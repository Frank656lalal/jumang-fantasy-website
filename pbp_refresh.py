#!/usr/bin/env python3
"""pbp_refresh.py —— 兼容入口（实现位于 src/pbp/）。"""

from __future__ import annotations

from src.common.constants import BJT
from src.common.io import atomic_write, read_json
from src.common.io import sha256_file as sha256
from src.pbp.baseline import content_hash, inherit_events, rebuild_baseline
from src.pbp.nflverse import (
    ASSET_NAME,
    CACHE_DIR,
    GITHUB_API,
    RELEASE_TAG,
    check_deps,
    ensure_parquet,
)
from src.pbp.refresh import _build_ns, emit, main, run_export

__all__ = [
    "ASSET_NAME",
    "BJT",
    "CACHE_DIR",
    "GITHUB_API",
    "RELEASE_TAG",
    "_build_ns",
    "atomic_write",
    "check_deps",
    "content_hash",
    "emit",
    "ensure_parquet",
    "inherit_events",
    "main",
    "read_json",
    "rebuild_baseline",
    "run_export",
    "sha256",
]

if __name__ == "__main__":
    raise SystemExit(main())
