"""项目配置文件与根目录 .env 加载（进程环境变量优先级始终最高）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]


def load_league_config(root: Path | None = None) -> dict[str, Any]:
    """读取 config/league.json；若目标工作目录无 config/ 则回退到仓库默认配置。"""
    candidates = []
    if root is not None:
        candidates.append(root / "config" / "league.json")
    candidates.append(REPO_ROOT / "config" / "league.json")
    for path in candidates:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    return {}


def load_dotenv_if_present(root: Path) -> bool:
    """若项目根目录存在 .env，将其中的键值对注入当前进程环境变量（不覆盖已有变量）。"""
    env_file = root / ".env"
    if not env_file.is_file():
        return False
    try:
        content = env_file.read_text(encoding="utf-8")
    except OSError:
        return False
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key:
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        os.environ.setdefault(key, val)
    return True
