#!/usr/bin/env python3
"""_pack_deploy.py —— 兼容入口（实现位于 src/deploy/pack.py）。"""

from __future__ import annotations

from src.common.constants import BJT
from src.deploy.pack import DIRS, FILES, collect, default_out_path, main

__all__ = ["BJT", "DIRS", "FILES", "collect", "default_out_path", "main"]

if __name__ == "__main__":
    main()
