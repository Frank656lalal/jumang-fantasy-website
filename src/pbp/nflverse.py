"""NFLverse GitHub Releases parquet 下载、SHA256 缓存与缓存回退。"""

from __future__ import annotations

import os
from pathlib import Path

from src.common.io import sha256_file
from src.common.protocol import say

GITHUB_API = "https://api.github.com/repos/nflverse/nflverse-data"
RELEASE_TAG = {"pbp": "pbp", "games": "schedules", "players": "players"}
ASSET_NAME = {
    "pbp": "play_by_play_{season}.parquet",
    "games": "games.parquet",
    "players": "players.parquet",
}
CACHE_DIR = "_pbp_cache"


def check_deps() -> bool:
    for m in ("pandas", "pyarrow", "duckdb"):
        try:
            __import__(m)
        except ImportError:
            return False
    return True


def download_asset(session, tag: str, name: str, dest: Path) -> bool:
    """通过 GitHub Releases API 的 asset 通道下载，返回是否为新文件。"""
    rel = session.get(
        GITHUB_API + "/releases/tags/" + tag,
        timeout=30,
        headers={"User-Agent": "Mozilla/5.0", "Accept": "application/vnd.github+json"},
    )
    rel.raise_for_status()
    assets = rel.json().get("assets") or []
    asset = next((a for a in assets if a["name"] == name), None)
    if not asset:
        raise OSError("asset 未找到: " + name + " @ " + tag)

    if dest.exists() and asset.get("digest", "").startswith("sha256:"):
        want = asset["digest"].split(":", 1)[1]
        if sha256_file(dest) == want:
            return False

    resp = session.get(
        GITHUB_API + "/releases/assets/%d" % asset["id"],
        timeout=(15, 180),
        stream=True,
        headers={"User-Agent": "Mozilla/5.0", "Accept": "application/octet-stream"},
    )
    resp.raise_for_status()
    tmp = dest.with_name(dest.name + ".tmp")
    n = 0
    with tmp.open("wb") as f:
        for chunk in resp.iter_content(262144):
            if chunk:
                f.write(chunk)
                n += len(chunk)
    if asset.get("size") and n != asset["size"]:
        tmp.unlink(missing_ok=True)
        raise OSError("下载长度不符: %d vs %d" % (n, asset["size"]))
    os.replace(tmp, dest)
    return True


def ensure_parquet(root: Path, season: int, force: bool):
    """下载/缓存三类 parquet，返回 (paths, changed, meta)。"""
    import requests

    cache = root / CACHE_DIR
    cache.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    paths, changed, meta = {}, {}, {}
    last_err = None
    for key in ("pbp", "games", "players"):
        name = ASSET_NAME[key].format(season=season)
        dest = cache / name
        try:
            was_new = download_asset(session, RELEASE_TAG[key], name, dest)
        except Exception as e:
            if not dest.exists():
                raise
            last_err = e
            was_new = False
            say("[PBP] %s 下载失败(%s)，回退本地缓存" % (key, type(e).__name__))
        changed[key] = was_new
        paths[key] = dest
        meta[key] = {
            "file": dest.relative_to(root).as_posix(),
            "sha256": sha256_file(dest),
            "bytes": dest.stat().st_size,
        }
        say(
            "[PBP] %s %s sha=%s%s"
            % (key, meta[key]["bytes"], meta[key]["sha256"][:12], " (新)" if was_new else " (缓存)")
        )
    if last_err is not None:
        meta["_cacheFallback"] = True
        meta["_cacheFallbackReason"] = "%s: %s" % (type(last_err).__name__, last_err)
    return paths, changed, meta
