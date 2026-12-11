"""跨平台文件读写、二进制原子写盘、SHA256 与备份工具。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


def configure_utf8_stdout() -> None:
    try:
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8")
    except Exception:
        pass


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def sha256_file(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def atomic_write(path: Path, text: str, *, validate_json: bool = False) -> None:
    """二进制写盘并回读校验，避免 Windows 下换行转换导致字节/哈希漂移。"""
    tmp = path.with_name(path.name + ".tmp")
    data = text.encode("utf-8")
    try:
        with tmp.open("wb") as fh:
            fh.write(data)
        if tmp.read_bytes() != data:
            raise OSError("临时文件回读不一致: " + str(tmp))
        if validate_json:
            json.loads(data.decode("utf-8"))
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def make_backup(src_file: Path, root: Path, backup_subdir: str = "_backup_sync") -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    bdir = root / backup_subdir / stamp
    bdir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_file, bdir / src_file.name)
    return bdir
