"""生成腾讯云部署 zip，并校验文件完整与无凭据泄露。"""

from __future__ import annotations

import argparse
import json
import os
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from src.common.config import REPO_ROOT
from src.common.constants import BJT
from src.common.io import sha256_file

FILES = [
    "app.js",
    "build-info.json",
    "dual-sync.js",
    "fusion.js",
    "index.html",
    "match-card.js",
    "pbp-chart.js",
    "playoffs.js",
    "seat-status.js",
    "skin-classic.css",
    "skin-friend.css",
    "style.css",
    "theme.css",
    "weekly-report.js",
    "win-trend.js",
    "周报长图.png",
]

DIRS = ["assets", "data"]


def default_out_path(root: Path, site: Path) -> Path:
    week = None
    league_path = site / "data" / "league.json"
    if league_path.is_file():
        try:
            week = json.loads(league_path.read_text(encoding="utf-8")).get("week")
        except Exception:
            week = None
    week_tag = f"W{week}" if isinstance(week, int) else "W0"
    stamp = datetime.now(BJT).strftime("%Y%m%d")
    return root / f"JFFL_{week_tag}_腾讯云部署包_{stamp}.zip"


def collect(site: Path) -> list[str]:
    rel: list[str] = list(FILES)
    for d in DIRS:
        base = site / d
        for root_dir, _, names in os.walk(base):
            for n in sorted(names):
                full = Path(root_dir) / n
                rel.append(full.relative_to(site).as_posix())
    return sorted(set(rel))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="生成腾讯云部署包 zip")
    ap.add_argument("--root", help="项目根目录（默认脚本所在目录）")
    ap.add_argument("--out", help="输出 zip 路径")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve() if args.root else REPO_ROOT
    site = root / "preview-fusion"
    out = Path(args.out).resolve() if args.out else default_out_path(root, site)

    rel = collect(site)
    missing = [r for r in rel if not (site / r).is_file()]
    if missing:
        print("MISSING:", missing)
        sys.exit(1)

    # 拒绝任何 Cookie / 凭据泄露
    bad = []
    for r in rel:
        if r.lower().endswith((".json", ".js", ".html", ".css", ".txt", ".py", ".env")):
            b = (site / r).read_bytes()
            for pat in (b"espn_s2", b"SWID=", b"cookie", b"Cookie"):
                if pat in b:
                    bad.append(f"{r}:{pat.decode()}")
    if bad:
        print("CREDENTIAL_RISK:", bad)
        sys.exit(2)

    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for r in rel:
            z.write(site / r, r)
    digest = sha256_file(out)
    size = out.stat().st_size
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        crc_ok = z.testzip() is None
    print(
        json.dumps(
            {
                "entries": len(names),
                "bytes": size,
                "sha256": digest,
                "crc_ok": crc_ok,
                "out": out.name,
            },
            ensure_ascii=False,
        )
    )
    for key in (
        "index.html",
        "pbp-chart.js",
        "fusion.js",
        "data/pbp-snapshot.json",
        "data/pbp-manifest.json",
        "skin-friend.css",
        "skin-classic.css",
        "周报长图.png",
    ):
        print("  ", "OK " if key in names else "MISS", key)
