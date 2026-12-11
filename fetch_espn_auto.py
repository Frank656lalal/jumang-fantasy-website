#!/usr/bin/env python3
"""fetch_espn_auto.py —— JFFL Fantasy 的 ESPN 定时抓取器（检查点窗口驱动）

设计约束（与项目 v1.0 指令一致，不可放宽）：
  1. Cookie 只从环境变量 ESPN_SWID / ESPN_S2 读取，永不打印、永不写入任何文件。
  2. 检查点窗口外不请求 ESPN，直接 SKIP_OUTSIDE_WINDOW（退出码 0）。
  3. 任何真实错误都以非零退出码上报，绝不包装成 NO_CHANGE。
  4. 本脚本只负责抓取与归档，不修改 preview-fusion/data/ 下任何文件。
  5. 不按对局做任何筛选：一次抓取覆盖当周全部对局。任何 matchup 级白名单/黑名单
     （含历史上对 104 的单独限制）都不得再加入——唯一的门是检查点时间窗口。

检查点时间表（北京时间，来自 dual-sync.js；ESPN 两个时间对应美东夏令时/冬令时）：
  A 周四 18:00          开新周
  B 周五 11:55 / 12:55  周四夜赛
  C 周一 08:45 / 09:45  周日下午场
  D 周一 12:30 / 13:30  周日夜赛
  E 周二 12:30 / 13:30  周一夜赛
  F 周二 20:00          全周收官

用法：
  python fetch_espn_auto.py                  # 定时任务入口：窗口内才真正抓取
  python fetch_espn_auto.py --force          # 跳过窗口判断（手动补抓）
  python fetch_espn_auto.py --dry-run        # 只判断窗口 + 查公开赛程，不抓 Cookie payload
  python fetch_espn_auto.py --check-credentials  # 只体检凭据：已读取/缺失/失效；不输出 Cookie 值
  python fetch_espn_auto.py --season 2026 --week 13
  python fetch_espn_auto.py --json-only      # 只输出最后一行 SYNC_RESULT JSON

退出码：
  0 = FETCHED / SKIP_OUTSIDE_WINDOW / DRY_RUN_OK / CREDENTIAL_READY
  3 = COOKIE_MISSING / COOKIE_INVALID / CREDENTIAL_MISSING / CREDENTIAL_INVALID_FORMAT
  4 = AUTH_FAILED / CREDENTIAL_EXPIRED
  4 = AUTH_FAILED（HTTP 401/403）
  5 = NOT_FOUND（HTTP 404）
  6 = NETWORK_ERROR（超时/连接失败）
  7 = INVALID_PAYLOAD（scoringItems 为空或球队数异常）
  8 = IO_ERROR（归档写盘失败）
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
import zlib
from typing import Any, cast

try:  # 优先用 requests：自动处理 gzip/分块/重试，大响应比 urllib 稳得多
    import requests
except ImportError:  # 极端情况下退回标准库
    requests = None
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

# 周次状态机与转换器共用一份实现，避免抓取与写入两边算出不同的周
sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_league_from_raw import resolve_week  # noqa: E402

# 北京时间固定 UTC+8（中国无夏令时），避免依赖系统 tzdata
BJT = timezone(timedelta(hours=8))

# (标签, 内容, [(weekday, hour, minute)])；weekday: 周一=0 … 周日=6
CHECKPOINTS = [
    ("A", "开新周", [(3, 18, 0)]),
    ("B", "周四夜赛", [(4, 11, 55), (4, 12, 55)]),
    ("C", "周日下午场", [(0, 8, 45), (0, 9, 45)]),
    ("D", "周日夜赛", [(0, 12, 30), (0, 13, 30)]),
    ("E", "周一夜赛", [(1, 12, 30), (1, 13, 30)]),
    ("F", "全周收官", [(1, 20, 0)]),
]

WINDOW_BEFORE = timedelta(minutes=15)  # 检查点前 15 分钟开始接受
WINDOW_AFTER = timedelta(minutes=180)  # 检查点后 3 小时结束（覆盖赛后数据更新延迟）
KEEP_ARCHIVES = 24  # espn_raw/ 下最多保留的原始响应个数
EXPECTED_TEAMS = 16
EXPECTED_SCORING_ITEMS_MIN = 10

DEFAULT_LEAGUE_ID = 1669256142


# ---------------------------------------------------------------- 输出与脱敏


def say(msg: str = "") -> None:
    print(msg, flush=True)


def emit(result: dict) -> None:
    """最后一行输出机器可读摘要，供 WorkBuddy 自动化判断。"""
    print("SYNC_RESULT " + json.dumps(result, ensure_ascii=False, sort_keys=True), flush=True)


def redact(text: str, *secrets: str) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "[REDACTED]")
    return text


# ---------------------------------------------------------------- 检查点窗口


def find_checkpoint(now_local: datetime):
    """返回 (标签, 内容, 目标时间) 或 None。

    以「本周 / 上周 / 下周」三个偏移各检查一次，保证跨周也能命中。
    """
    best = None
    for tag, label, times in CHECKPOINTS:
        for weekday, hh, mm in times:
            for shift in (-7, 0, 7):
                days = (weekday - now_local.weekday()) + shift
                target = (now_local + timedelta(days=days)).replace(
                    hour=hh, minute=mm, second=0, microsecond=0
                )
                if target - WINDOW_BEFORE <= now_local <= target + WINDOW_AFTER:
                    dist = abs((now_local - target).total_seconds())
                    if best is None or dist < best[3]:
                        best = (tag, label, target, dist)
    if best is None:
        return None
    return best[0], best[1], best[2]


def next_checkpoint(now_local: datetime):
    """窗口外时给出下一次检查点，便于日志与调度排障。"""
    candidates = []
    for tag, label, times in CHECKPOINTS:
        for weekday, hh, mm in times:
            for shift in (0, 7):
                days = (weekday - now_local.weekday()) + shift
                target = (now_local + timedelta(days=days)).replace(
                    hour=hh, minute=mm, second=0, microsecond=0
                )
                if target > now_local:
                    candidates.append((target, tag, label))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0])
    target, tag, label = candidates[0]
    return tag, label, target


# ---------------------------------------------------------------- 网络


def fetch_scoreboard(season: int, week: int):
    """公开 ESPN 赛程，统计 final/total 与未完赛清单。失败返回 (None, [])。"""
    url = (
        "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
        f"?dates={season}&seasons={season}&week={week}"
    )
    if requests is not None:
        resp = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
            timeout=(10, 60),
        )
        resp.raise_for_status()
        data = resp.json()
    else:
        req = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.load(resp)
    events = data.get("events") or []
    pending = []
    for ev in events:
        state = (ev.get("status") or {}).get("type") or {}
        if state.get("name") != "STATUS_FINAL":
            pending.append(ev.get("shortName") or str(ev.get("id")))
    return len(events), pending


def fetch_league_payload(season: int, week: int, league_id: int, swid: str, espn_s2: str):
    """需要 Cookie 的 league 端点，返回原始 bytes。错误由调用方分类。"""
    url = (
        "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/"
        f"seasons/{season}/segments/0/leagues/{league_id}"
    )
    params = [
        ("view", "mSettings"),
        ("view", "mRoster"),
        ("view", "mMatchupScore"),
        ("view", "mTeam"),
        ("scoringPeriodId", str(week)),
    ]
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    say("[SYNC] 正在请求 ESPN 联赛数据（约 1–2 分钟）...")

    if requests is not None:
        resp = requests.get(
            url,
            params=params,
            headers=headers,
            cookies={"SWID": swid, "espn_s2": espn_s2},
            timeout=(20, 180),
        )
        if resp.status_code >= 400:
            # 转成 urllib 的 HTTPError，让调用方沿用同一套 401/403/404 分类
            raise urllib.error.HTTPError(
                url, resp.status_code, resp.reason or "", cast(Any, resp.headers), None
            )
        return resp.content

    body = urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url + "?" + body,
        headers=dict(headers, **{"Cookie": "SWID=%s; espn_s2=%s" % (swid, espn_s2)}),
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        raw = resp.read()
        declared = resp.headers.get("Content-Length")
        encoding = (resp.headers.get("Content-Encoding") or "").lower()
    if declared and declared.isdigit() and len(raw) != int(declared):
        raise OSError("响应长度不完整：收到 %d 字节，声明 %s 字节" % (len(raw), declared))
    if "gzip" in encoding:
        raw = gzip.decompress(raw)
    elif "deflate" in encoding:
        raw = zlib.decompress(raw)
    return raw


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


def read_cookies():
    swid = urllib.parse.unquote((os.environ.get("ESPN_SWID") or "").strip())
    espn_s2 = (os.environ.get("ESPN_S2") or "").strip()
    return swid, espn_s2


def cookie_problem(swid, espn_s2):
    """检查 Cookie 里是否残留中文占位符 / 全角字符（HTTP 头只接受 latin-1）。"""
    for name, value in (("ESPN_SWID", swid), ("ESPN_S2", espn_s2)):
        if not value:
            return None  # 缺失由 COOKIE_MISSING 处理
        bad = [(i, c) for i, c in enumerate(value) if ord(c) > 127]
        if bad:
            pos = bad[0][0]
            return (
                "%s 第 %d 个字符起含非 ASCII 字符（常见于未替换的中文占位符或全角符号）；"
                "请重新从浏览器复制纯英文/数字的 Cookie 值。" % (name, pos + 1)
            )
    return None


def check_credentials(season: int, league_id: int, json_only: bool) -> int:
    """凭据体检：只报告「已读取/缺失/格式错/失效」，不写文件、不输出 Cookie 值。

    供自动化与人工排障共用。存在性判断本地完成；有效性通过一次最小化的
    mSettings/mTeam 请求验证，401/403 明确归类为失效。
    """
    swid, espn_s2 = read_cookies()
    present = {"ESPN_SWID": bool(swid), "ESPN_S2": bool(espn_s2)}
    if not swid or not espn_s2:
        return fail(
            3,
            "CREDENTIAL_MISSING",
            "凭据状态：缺失。请在运行环境环境变量或项目根目录 .env 中"
            "设置 ESPN_SWID / ESPN_S2（不要写入任务提示词、代码或网站）。",
            json_only,
            credentialStatus="MISSING",
            present=present,
            swidUrlDecoded=bool(swid),
        )
    problem = cookie_problem(swid, espn_s2)
    if problem:
        return fail(
            3,
            "CREDENTIAL_INVALID_FORMAT",
            "凭据状态：格式错误。" + problem,
            json_only,
            credentialStatus="INVALID_FORMAT",
            present=present,
            swidUrlDecoded=True,
        )

    url = (
        "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/"
        f"seasons/{season}/segments/0/leagues/{league_id}"
    )
    params = [("view", "mSettings"), ("view", "mTeam")]
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    status, raw = None, b""
    try:
        if requests is not None:
            resp = requests.get(
                url,
                params=params,
                headers=headers,
                cookies={"SWID": swid, "espn_s2": espn_s2},
                timeout=(10, 30),
            )
            status, raw = resp.status_code, resp.content
        else:
            body = urllib.parse.urlencode(params)
            req = urllib.request.Request(
                url + "?" + body,
                headers=dict(headers, **{"Cookie": "SWID=%s; espn_s2=%s" % (swid, espn_s2)}),
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        status = e.code
    except Exception as e:
        return fail(
            6,
            "NETWORK_ERROR",
            "凭据状态：无法校验（网络错误 %s）；未写任何数据。" % type(e).__name__,
            json_only,
            credentialStatus="UNVERIFIED",
            present=present,
            swidUrlDecoded=True,
        )

    if status in (401, 403):
        return fail(
            4,
            "CREDENTIAL_EXPIRED",
            "凭据状态：失效（ESPN 返回 HTTP %d）。保留上次成功数据，"
            "请在用户级环境变量中更新后重启 WorkBuddy。" % status,
            json_only,
            credentialStatus="EXPIRED",
            present=present,
            swidUrlDecoded=True,
        )
    if status == 404:
        return fail(
            5,
            "NOT_FOUND",
            "凭据状态：已读取，但联赛端点返回 404（非 Cookie 问题）。",
            json_only,
            credentialStatus="NOT_FOUND",
            present=present,
            swidUrlDecoded=True,
        )
    if status is None or status >= 400:
        return fail(
            6,
            "NETWORK_ERROR",
            "凭据状态：无法校验（HTTP %s）。" % status,
            json_only,
            credentialStatus="UNVERIFIED",
            present=present,
            swidUrlDecoded=True,
        )

    try:
        data = json.loads(raw.decode("utf-8"))
        items = ((data.get("settings") or {}).get("scoringSettings") or {}).get(
            "scoringItems"
        ) or []
        ok = (
            len(items) >= EXPECTED_SCORING_ITEMS_MIN
            and len(data.get("teams") or []) >= EXPECTED_TEAMS
        )
    except Exception:
        ok = False
    if not ok:
        return fail(
            7,
            "INVALID_PAYLOAD",
            "凭据状态：响应结构异常，无法确认可用；未写任何数据。",
            json_only,
            credentialStatus="UNVERIFIED",
            present=present,
            swidUrlDecoded=True,
        )

    return (
        emit(
            {
                "status": "CREDENTIAL_READY",
                "exitCode": 0,
                "credentialStatus": "READY",
                "present": present,
                "swidUrlDecoded": True,
                "season": season,
                "leagueId": league_id,
                "checkedAt": datetime.now(BJT).isoformat(timespec="seconds"),
            }
        )
        or 0
    )


# ---------------------------------------------------------------- 归档


def archive_payload(root: Path, season: int, week: int, raw: bytes, now_utc: datetime):
    outdir = root / "espn_raw"
    outdir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(raw).hexdigest()
    stamp = now_utc.strftime("%Y%m%dT%H%M%SZ")
    name = "espn_%dw%02d_%s_%s.json" % (season, week, digest[:12], stamp)
    path = outdir / name
    if not path.exists():
        tmp = outdir / (name + ".tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, path)
    # 只保留最近 KEEP_ARCHIVES 个，避免无限增长
    olds = sorted(outdir.glob("espn_*w*.json"), key=lambda p: p.stat().st_mtime)
    for old in olds[:-KEEP_ARCHIVES]:
        try:
            old.unlink()
        except OSError:
            pass
    return path, digest


# ---------------------------------------------------------------- 放行体检


def assess_release(root: Path, week: int, data: dict, baseline: dict) -> dict:
    """复用转换器的判定逻辑，给出本次抓取的逐场放行结论（失败不影响抓取结果）。"""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from build_league_from_raw import assess_matchups, load_byes, release_summary

        verdicts = assess_matchups(data, baseline, week, load_byes(root, week))
        summary = release_summary(verdicts)
        summary["detail"] = [
            {"id": v["id"], "state": v["state"], "reasons": v["reasons"]} for v in verdicts
        ]
        return summary
    except Exception as e:
        return {"error": "%s: %s" % (type(e).__name__, e)}


# ---------------------------------------------------------------- 主流程


def fail(code: int, status: str, detail: str, json_only: bool, secrets=(), **extra) -> int:
    msg = status + ": " + redact(detail, *secrets)
    if not json_only:
        say("[SYNC] " + msg)
    payload = {"status": status, "detail": redact(detail, *secrets), "exitCode": code}
    payload.update(extra)
    emit(payload)
    return code


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="ESPN Fantasy 定时抓取器")
    ap.add_argument("--root", help="项目根目录（默认脚本所在目录）")
    ap.add_argument("--season", type=int)
    ap.add_argument("--week", type=int)
    ap.add_argument("--league-id", type=int)
    ap.add_argument("--force", action="store_true", help="跳过检查点窗口判断")
    ap.add_argument("--dry-run", action="store_true", help="只判断窗口与查公开赛程")
    ap.add_argument(
        "--check-credentials",
        action="store_true",
        help="只体检凭据状态（已读取/缺失/失效），不写数据、不输出 Cookie 值",
    )
    ap.add_argument("--json-only", action="store_true", help="只输出 SYNC_RESULT 一行")
    args = ap.parse_args(argv)

    try:
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8")
    except Exception:
        pass

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent
    load_dotenv_if_present(root)
    league_file = root / "preview-fusion" / "data" / "league.json"
    baseline = {}
    if league_file.exists():
        try:
            baseline = json.loads(league_file.read_text(encoding="utf-8"))
        except Exception as e:
            return fail(8, "IO_ERROR", "league.json 解析失败：%s" % e, args.json_only)

    season = args.season or baseline.get("season") or 2026
    week = args.week or baseline.get("week") or 13  # 先给个初值，窗口判断后按状态机重算
    league_id = args.league_id or baseline.get("leagueId") or DEFAULT_LEAGUE_ID

    if args.check_credentials:
        return check_credentials(season, league_id, args.json_only)

    now_bjt = datetime.now(BJT)
    now_utc = now_bjt.astimezone(UTC)

    checkpoint = find_checkpoint(now_bjt)
    if checkpoint is None and not args.force:
        nxt = next_checkpoint(now_bjt)
        if not args.json_only:
            say(
                "[SYNC] 当前 %s 不在任何检查点窗口内，跳过且不请求 ESPN。"
                % now_bjt.strftime("%Y-%m-%d %H:%M %a")
            )
            if nxt:
                say(
                    "[SYNC] 下一次检查点：%s %s（%s）"
                    % (nxt[0], nxt[1], nxt[2].strftime("%Y-%m-%d %H:%M"))
                )
        return (
            emit(
                {
                    "status": "SKIP_OUTSIDE_WINDOW",
                    "exitCode": 0,
                    "season": season,
                    "week": week,
                    "nowBjt": now_bjt.isoformat(timespec="seconds"),
                    "nextCheckpoint": (nxt[0] if nxt else None),
                    "nextAt": (nxt[2].isoformat(timespec="minutes") if nxt else None),
                }
            )
            or 0
        )

    cp_tag = checkpoint[0] if checkpoint else "MANUAL"
    cp_label = checkpoint[1] if checkpoint else "手动触发"
    cp_at = checkpoint[2] if checkpoint else now_bjt

    # 周次按 league.json 状态机推进（与转换器同一套规则，避免两边分叉）
    week = resolve_week(baseline, cp_tag, args.week)
    if not args.json_only:
        say(
            "[SYNC] 检查点 %s（%s）%s  现在 %s  目标 W%d"
            % (
                cp_tag,
                cp_label,
                cp_at.strftime("%m-%d %H:%M"),
                now_bjt.strftime("%m-%d %H:%M"),
                week,
            )
        )

    # 公开赛程：失败不算致命错误（仅用于统计 final 数），但要如实标注
    board_total, board_pending, board_error = None, [], None
    for _attempt in range(2):  # 公开接口偶发 IncompleteRead，重试一次
        try:
            board_total, board_pending = fetch_scoreboard(season, week)
            board_error = None
            break
        except Exception as e:
            board_error = type(e).__name__ + ": " + str(e)
    if not args.json_only:
        if board_error is None and board_total is not None:
            say(
                "[SYNC] ESPN 公开赛程：%d/%d 场 final"
                % (board_total - len(board_pending), board_total)
            )
            for g in board_pending:
                say("[SYNC]   未完赛：" + g)
        else:
            say("[SYNC] 公开赛程查询失败（不阻断抓取）：" + (board_error or "未知错误"))

    if args.dry_run:
        if not args.json_only:
            say("[SYNC] DRY_RUN：已跳过 Cookie 抓取与归档。")
        return (
            emit(
                {
                    "status": "DRY_RUN_OK",
                    "exitCode": 0,
                    "checkpoint": cp_tag,
                    "season": season,
                    "week": week,
                    "scoreboardTotal": board_total,
                    "scoreboardPending": board_pending,
                    "scoreboardError": board_error,
                }
            )
            or 0
        )

    swid, espn_s2 = read_cookies()
    if not swid or not espn_s2:
        return fail(
            3,
            "COOKIE_MISSING",
            "缺少 ESPN_SWID / ESPN_S2；请在运行环境变量或项目根目录 .env 中设置，"
            "不要写入脚本或对话。",
            args.json_only,
            checkpoint=cp_tag,
            season=season,
            week=week,
        )
    problem = cookie_problem(swid, espn_s2)
    if problem:
        return fail(
            3,
            "COOKIE_INVALID",
            problem,
            args.json_only,
            checkpoint=cp_tag,
            season=season,
            week=week,
        )

    try:
        for attempt in range(3):
            try:
                raw = fetch_league_payload(season, week, league_id, swid, espn_s2)
                break
            except urllib.error.HTTPError:
                raise  # 401/403/404 不是网络抖动，立即分类
            except Exception as e:
                if attempt < 2:
                    say(
                        "[SYNC] 联赛数据请求中断（%s），第 %d/3 次重试..."
                        % (type(e).__name__, attempt + 2)
                    )
                    continue
                raise
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return fail(
                4,
                "AUTH_FAILED",
                "HTTP %d：Cookie 无效或已过期，请重新登录 ESPN Fantasy 后更新环境变量。" % e.code,
                args.json_only,
                checkpoint=cp_tag,
                season=season,
                week=week,
            )
        if e.code == 404:
            return fail(
                5,
                "NOT_FOUND",
                "HTTP 404：leagueId=%s 或端点地址有误（不是 Cookie 问题）。" % league_id,
                args.json_only,
                checkpoint=cp_tag,
                season=season,
                week=week,
            )
        return fail(
            6,
            "NETWORK_ERROR",
            "HTTP %d：%s" % (e.code, e.reason),
            args.json_only,
            checkpoint=cp_tag,
            season=season,
            week=week,
        )
    except Exception as e:
        return fail(
            6,
            "NETWORK_ERROR",
            "%s: %s" % (type(e).__name__, e),
            args.json_only,
            checkpoint=cp_tag,
            season=season,
            week=week,
        )

    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as e:
        return fail(
            7,
            "INVALID_PAYLOAD",
            "响应不是合法 JSON：%s" % e,
            args.json_only,
            checkpoint=cp_tag,
            season=season,
            week=week,
        )

    items = ((data.get("settings") or {}).get("scoringSettings") or {}).get("scoringItems") or []
    teams = data.get("teams") or []
    if len(items) < EXPECTED_SCORING_ITEMS_MIN or len(teams) < EXPECTED_TEAMS:
        return fail(
            7,
            "INVALID_PAYLOAD",
            "结构不符：scoringItems=%d、teams=%d（预期 ≥%d 与 %d）"
            % (len(items), len(teams), EXPECTED_SCORING_ITEMS_MIN, EXPECTED_TEAMS),
            args.json_only,
            checkpoint=cp_tag,
            season=season,
            week=week,
        )

    try:
        path, digest = archive_payload(root, season, week, raw, now_utc)
    except Exception as e:
        return fail(
            8,
            "IO_ERROR",
            "归档失败：%s" % e,
            args.json_only,
            checkpoint=cp_tag,
            season=season,
            week=week,
        )

    rel = path.relative_to(root).as_posix()
    if not args.json_only:
        say("[SYNC] payload %.1f KB  sha256=%s" % (len(raw) / 1024, digest[:16]))
        say("[SYNC] 已归档 " + rel)

    # 逐场放行体检：不看全周是否完赛，只看当场数据是否成立（104 与其它场同权）
    release = assess_release(root, week, data, baseline)
    if not args.json_only and "error" not in release:
        say(
            "[SYNC] 放行体检：可写 %s；部分 %s；暂不写 %s；数据不一致 %s"
            % (
                release.get("released"),
                release.get("partial"),
                release.get("kept"),
                release.get("held"),
            )
        )
        for item in release.get("detail") or []:
            if item["state"] in ("partial", "keep", "hold"):
                say(
                    "[SYNC]   matchup %s → %s（%s）"
                    % (item["id"], item["state"], "；".join(item["reasons"]))
                )

    return (
        emit(
            {
                "status": "FETCHED",
                "exitCode": 0,
                "checkpoint": cp_tag,
                "checkpointLabel": cp_label,
                "checkpointAt": cp_at.isoformat(timespec="minutes"),
                "season": season,
                "week": week,
                "leagueId": league_id,
                "scoreboardTotal": board_total,
                "scoreboardFinal": (
                    None if board_total is None else board_total - len(board_pending)
                ),
                "scoreboardPending": board_pending,
                "scoreboardError": board_error,
                "payloadBytes": len(raw),
                "payloadSha256": digest,
                "archivedTo": rel,
                "release": release,
                "fetchedAt": now_utc.isoformat(timespec="seconds"),
            }
        )
        or 0
    )


if __name__ == "__main__":
    sys.exit(main())
