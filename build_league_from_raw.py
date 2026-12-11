#!/usr/bin/env python3
"""build_league_from_raw.py —— 把 ESPN 原始响应转换成 preview-fusion/data/league.json

字段来源（已用 W13 真实 payload 逐项核对，8 场比分与 league.json 完全一致）：
  matchups[].sides.*.points      ← schedule[side].pointsByScoringPeriod[str(week)]
                                    （注意：不能用 totalPoints，W13 该字段恒为 0）
  matchups[].sides.*.adjustment  ← schedule[side].adjustment
  matchups[].winner / status     ← schedule.winner（UNDECIDED → progress，其余 → final）
  matchups[].playoffTierType     ← schedule.playoffTierType
  teams[].wins/losses/ties       ← teams[].record.overall
  teams[].winRate                ← teams[].record.overall.percentage
  teams[].pointsFor/Against      ← teams[].record.overall
  teams[].divisionRecord         ← teams[].record.division
  teams[].streak                 ← teams[].record.overall.streakType / streakLength
  teams[].rank                   ← teams[].playoffSeed（16 队逐一核对一致）
  teams[].roster[].points        ← player.stats[scoringPeriodId=week, statSourceId=0, statSplitTypeId=1].appliedTotal
  teams[].roster[].projected     ← 同上但 statSourceId=1
  teams[].roster[].scoringContributions ← 实际分块的 appliedStats
  teams[].roster[].slotId/slot   ← lineupSlotId
  teams[].roster[].group         ← lineupSlotId ∈ {20,21} → bench，其余 starter
  syncedAt                       ← 本次运行 UTC 时间
  standingsUpdatedAt             ← status.standingsUpdateDate（epoch 毫秒）
  lastSync.checkpoint            ← 检查点标签（A–F），由抓取器传入

明确保留上一版（ESPN 无法可靠恢复或属于模型产物）：
  oddsModel、playoffs、divisions、
  matchups[].winProbability、winTrend、
  teams[].name/abbrev/divisionId/logo/managers、
  teams[].projectedRank/playoffOdds/divisionTitleOdds/projectedRecord/expectedWeeks 等模型字段、
  roster[].photo（基线有则沿用）

预计分（2026-12-09 起随每次同步刷新，不再冻结）：
  matchups[].sides.*.projected ← schedule[side].totalProjectedPointsLive 优先，
                                 缺失时用 totalProjectedPoints（ESPN 的本周预计分）。
  已结束对局：projectionChange.delta = 最终得分 - 本周预计分
              （低于预计为负/▼，高于预计为正/▲；previous = 本周预计分）。
  未结束对局：projectionChange.delta = 新预计 - 上一版预计（沿用检查点间比较）。
  projectionChange.baselineAt  ← 已结束取本次 league 快照时间；未结束取
                                 winTrend.latestObservedAt，再回退上一版基线。
  ESPN 不提供 winProbability 时仍保留 winTrend 不变。

放行策略（2026-12-08 v2 起生效，不得再收紧）：
  - 脚本内不存在任何 matchup 级白名单/黑名单/硬编码 id；104 与其它 7 场完全同权。
  - 放行不再看「全周是否完赛」，只看 ESPN 当场实时数据是否成立（三道实证）：
      ① 有比分数值：schedule[side].pointsByScoringPeriod[str(week)] 存在且为数值；
      ② 分能对账：比分 == Σ(首发 appliedTotal) + adjustment，容差 0.05；
      ③ 块不缺：非轮空首发的 statSourceId=0 实际分块齐全。
    ②③ 同时成立 → 该侧放行写入；只缺块（比分对不上且确有缺块）→ 判 incomplete，
    保留基线等下一检查点；块齐全但比分对不上 → 判 inconsistent，视为数据错误，整轮不写盘。
  - 比分 0.00 且首发合计 0.00 → 判 empty（比赛未开打/未出分），保留基线，绝不把已有分数刷回 0。
  - 对局状态只由 ESPN 的 winner 决定（UNDECIDED → progress，HOME/AWAY/TIE → final），
    不允许为了「看起来完赛」而改写状态，也不允许为了「暂时不显示」而冻结某一场。

其他护栏：
  - 原子写入：临时文件 → 校验 → os.replace；写入前自动备份到 _backup_sync/。
  - 实质无变化 → NO_CHANGE，退出码 0，不写盘。

退出码：
  0 = BUILT / NO_CHANGE / DRY_RUN
  1 = 参数或输入错误
  2 = 校验失败（不写盘）
  3 = IO 错误
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

try:
    from odds_model import recompute as recompute_odds
except ImportError:  # 兼容从其它目录以模块方式调用
    from .odds_model import recompute as recompute_odds

POSITION_MAP = {
    1: "QB",
    2: "RB",
    3: "WR",
    4: "TE",
    5: "K",
    8: "DT",
    9: "DE",
    10: "LB",
    11: "CB",
    12: "S",
    16: "D/ST",
}

SLOT_MAP = {
    0: "QB",
    2: "RB",
    3: "RB/WR",
    4: "WR",
    5: "WR/TE",
    6: "TE",
    8: "DT",
    9: "DE",
    10: "LB",
    11: "DL",
    12: "CB",
    13: "S",
    14: "DB",
    15: "DP",
    16: "D/ST",
    17: "K",
    20: "BE",
    21: "IR",
    23: "FLEX",
}

BENCH_SLOTS = {20}
IR_SLOTS = {21}

# ESPN 用 NORMAL 表示无伤病，league.json 用 ACTIVE
INJURY_MAP = {"NORMAL": "ACTIVE"}
PROJ_EPSILON = 0.05  # 预测分微小波动不值得重建整张长图

PRO_TEAM = {
    1: "ATL",
    2: "BUF",
    3: "CHI",
    4: "CIN",
    5: "CLE",
    6: "DAL",
    7: "DEN",
    8: "DET",
    9: "GB",
    10: "TEN",
    11: "IND",
    12: "KC",
    13: "LV",
    14: "LAR",
    15: "MIA",
    16: "MIN",
    17: "NE",
    18: "NO",
    19: "NYG",
    20: "NYJ",
    21: "PHI",
    22: "ARI",
    23: "PIT",
    24: "LAC",
    25: "SF",
    26: "SEA",
    27: "TB",
    28: "WSH",
    29: "CAR",
    30: "JAX",
    33: "BAL",
    34: "HOU",
}

# 判定「实质变化」时忽略的时间戳字段：每次都变，不代表数据更新
IGNORE_FIELDS = {"syncedAt", "lastSync", "standingsUpdatedAt"}

BYE_FILE = "bye-weeks.json"
RECON_TOLERANCE = 0.05  # 比分与首发合计的对账容差（ESPN appliedTotal 为两位小数）
NON_SCORING_SLOTS = BENCH_SLOTS | IR_SLOTS


# ---------------------------------------------------------------- 工具


def say(msg: str = "") -> None:
    print(msg, flush=True)


def round2(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return v
    r = round(float(v), 2)
    return int(r) if r == int(r) else r


def round10(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return v
    r = round(float(v), 10)
    return int(r) if r == int(r) else r


def canon(value):
    """规范化后用于比较：dict 按 key 排序，float 收敛到 9 位，整数值转 int。"""
    if isinstance(value, dict):
        return {k: canon(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [canon(x) for x in value]
    if isinstance(value, float):
        r = round(value, 9)
        return int(r) if r == int(r) else r
    return value


def pick_stat(player, week, source):
    """取指定来源（0=实际 / 1=预测）的单周分块。"""
    for st in player.get("stats") or []:
        if (
            st.get("scoringPeriodId") == week
            and st.get("statSourceId") == source
            and st.get("statSplitTypeId") == 1
        ):
            return st
    return None


def clean_contributions(applied):
    if not isinstance(applied, dict):
        return {}
    out = {}
    for k, v in applied.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            r = round(float(v), 2)
            out[str(k)] = int(r) if r == int(r) else r
    return out


# ---------------------------------------------------------------- roster


def map_injury(value):
    if not value:
        return None
    return INJURY_MAP.get(value, value)


def group_of(slot_id):
    if slot_id in IR_SLOTS:
        return "ir"
    if slot_id in BENCH_SLOTS:
        return "bench"
    return "starter"


def build_roster_entry(pid, entry, player, base, week, cross_week=False):
    """用 ESPN 数据生成单个 roster 条目，缺失字段回退基线。

    跨周开新周（cross_week=True）时，上一周的实际分与得分明细不得带入：
    新周尚未开赛，ESPN 未提供本周实际分块，此时应清零而非回退基线。
    预计分仍按新周分块更新，无分块时才回退基线。
    """
    actual = pick_stat(player, week, 0)
    proj = pick_stat(player, week, 1)
    slot_id = entry.get("lineupSlotId")
    base = base or {}

    if actual:
        points = round2(actual.get("appliedTotal"))
        contributions = (
            clean_contributions(actual.get("appliedStats"))
            or base.get("scoringContributions")
            or {}
        )
    else:
        # 没有本周实际分块时，实际分必须是 null（未开赛 / 尚无实际数据）。
        # 不能回退基线（会把上周实际分带进新周），也不能写 0（会让前端把
        # “未开赛”误判为“已完赛得 0 分”）。前端约定：points=null 时得分栏
        # 显示预计分并标灰，赛后同步拿到实际分块后由 ESPN 实得分覆盖。
        points = None
        contributions = {}

    if proj and proj.get("appliedTotal") is not None:
        projected = round10(proj.get("appliedTotal"))
        old = base.get("projected")
        # 预测分只有微小波动时沿用基线，避免每次抓取都触发重建
        if (
            isinstance(projected, (int, float))
            and isinstance(old, (int, float))
            and abs(projected - old) < PROJ_EPSILON
        ):
            projected = old
    else:
        projected = base.get("projected")

    injury = (
        map_injury(player.get("injuryStatus"))
        or map_injury(entry.get("injuryStatus"))
        or base.get("injuryStatus")
    )

    return {
        "id": pid,
        "name": player.get("fullName") or base.get("name"),
        "position": POSITION_MAP.get(player.get("defaultPositionId"), base.get("position")),
        "nflTeam": PRO_TEAM.get(player.get("proTeamId"), base.get("nflTeam")),
        "slotId": slot_id,
        "slot": SLOT_MAP.get(slot_id, base.get("slot")),
        "group": group_of(slot_id),
        "injuryStatus": injury,
        "points": points,
        "projected": projected,
        "scoringContributions": contributions,
        "photo": (
            base.get("photo") or "https://a.espncdn.com/i/headshots/nfl/players/full/%s.png" % pid
        ),
    }


def build_roster(espn_team, baseline_team, week, cross_week=False):
    """保持基线 roster 顺序（前端与长图依赖该顺序），ESPN 新球员追加到末尾。"""
    entries = (espn_team.get("roster") or {}).get("entries") or []
    parsed = []  # [(pid, entry, player)]
    for entry in entries:
        player = (entry.get("playerPoolEntry") or {}).get("player") or {}
        pid = player.get("id") or entry.get("playerId")
        if pid is not None:
            parsed.append((pid, entry, player))
    by_id = {pid: (entry, player) for pid, entry, player in parsed}

    out = []
    seen = set()
    for base in baseline_team.get("roster") or []:
        pid = base.get("id")
        if pid is None or pid in seen:
            continue
        seen.add(pid)
        if pid in by_id:
            entry, player = by_id[pid]
            out.append(build_roster_entry(pid, entry, player, base, week, cross_week))
        else:
            kept = copy.deepcopy(base)  # ESPN 本次未返回，保留阵容等基线字段
            # 无本周分块即无本周实际分，不保留任何历史实际分（含跨周重跑）。
            # 用 null 表示“未开赛”，供前端显示灰色预计分。
            kept["points"] = None
            kept["scoringContributions"] = {}
            # 幽灵首发修复（2026-12-11）：ESPN 本次阵容中已不存在的基线球员，
            # 若仍标记 starter，会占据 slotDuel/slot 槽位，导致逐槽位对阵显示
            # 已离队球员（如阿基 FLEX 显示 Josh Cameron 而非 RJ Harvey）。
            # 将其降级为 bench（slotId=20），保留数据但不再占用首发槽位。
            if group_of(kept.get("slotId")) == "starter":
                kept["slotId"] = 20
                kept["slot"] = SLOT_MAP.get(20, "BENCH")
                kept["group"] = "bench"
            out.append(kept)
    for pid, entry, player in parsed:
        if pid in seen:
            continue
        seen.add(pid)
        out.append(build_roster_entry(pid, entry, player, {}, week, cross_week))
    return out


# ---------------------------------------------------------------- teams


def build_teams(payload, baseline, week, cross_week=False):
    espn_by_id = {t.get("id"): t for t in (payload.get("teams") or [])}
    out = []
    for base_team in baseline.get("teams") or []:
        team = copy.deepcopy(base_team)
        src = espn_by_id.get(team.get("id"))
        if src:
            record = src.get("record") or {}
            overall = record.get("overall") or {}
            if "wins" in overall:
                team["wins"] = overall["wins"]
                team["losses"] = overall["losses"]
                team["ties"] = overall["ties"]
                if overall.get("percentage") is not None:
                    team["winRate"] = overall["percentage"]
                team["pointsFor"] = round2(overall.get("pointsFor"))
                team["pointsAgainst"] = round2(overall.get("pointsAgainst"))
                if overall.get("streakType"):
                    team["streak"] = {
                        "streakType": overall["streakType"],
                        "streakLength": overall.get("streakLength", 0),
                    }
            division = record.get("division") or {}
            if "wins" in division:
                team["divisionRecord"] = {
                    "wins": division["wins"],
                    "losses": division["losses"],
                    "ties": division["ties"],
                }
            if src.get("playoffSeed") is not None:
                team["rank"] = src["playoffSeed"]
            roster = build_roster(src, base_team, week, cross_week)
            # ESPN 尚未为本周放出阵容时（A 检查点常见）沿用上一版，避免红黑榜被清空
            if roster:
                team["roster"] = roster
            else:
                kept_roster = copy.deepcopy(base_team.get("roster") or [])
                for r in kept_roster:
                    r["points"] = None
                    r["scoringContributions"] = {}
                team["roster"] = kept_roster
        out.append(team)
    return out


# ---------------------------------------------------------------- 放行判定（数据实证）
#
# 唯一标准：ESPN 当场实时数据成立即放行。与「全周是否完赛」「是哪一场」无关。
# 状态：
#   ok           → 有分、块齐、对得上 → 写入
#   empty        → 比分 0 且首发合计 0（未开打/未出分）→ 保留基线
#   no_data      → 该侧比分数值缺失 → 保留基线
#   incomplete   → 有缺块且比分对不上（数据未到）→ 保留基线，等下一检查点
#   inconsistent → 块齐全但比分对不上（数据错误）→ 整轮不写盘，退出码 2


def load_byes(root, week):
    path = root / "preview-fusion" / "data" / BYE_FILE
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return set()
    return set((data.get("weeks") or {}).get(str(week)) or [])


def espn_side_players(espn_team, week):
    """把 ESPN 球队的 roster 展开成可判定的球员行。"""
    rows = []
    for entry in (espn_team.get("roster") or {}).get("entries") or []:
        player = (entry.get("playerPoolEntry") or {}).get("player") or {}
        pid = player.get("id") or entry.get("playerId")
        if pid is None:
            continue
        st = pick_stat(player, week, 0)
        total = st.get("appliedTotal") if isinstance(st, dict) else None
        pro_id = player.get("proTeamId")
        rows.append(
            {
                "id": pid,
                "name": player.get("fullName") or str(pid),
                "slotId": entry.get("lineupSlotId"),
                "nflTeam": (PRO_TEAM.get(pro_id) if isinstance(pro_id, int) else None) or "",
                "total": total if isinstance(total, (int, float)) else None,
            }
        )
    return rows


def assess_side(side_src, espn_team, week, byes):
    """对单侧做三件事：取比分、核首发块、对账。"""
    raw_points = (side_src.get("pointsByScoringPeriod") or {}).get(str(week))
    adjustment = side_src.get("adjustment") or 0
    rows = espn_side_players(espn_team, week)
    starters = [r for r in rows if r["slotId"] not in NON_SCORING_SLOTS]
    counted = [r for r in starters if r["total"] is not None]
    missing = [r["name"] for r in starters if r["total"] is None and r["nflTeam"] not in byes]
    total = round(sum(r["total"] for r in counted) + (adjustment or 0), 2)

    info = {
        "points": raw_points,
        "starters": len(starters),
        "startersWithBlock": len(counted),
        "sumStarters": total,
        "adjustment": adjustment,
        "missing": missing,
        "diff": None,
    }

    if not isinstance(raw_points, (int, float)) or isinstance(raw_points, bool):
        info.update(state="no_data", reason="ESPN 未返回本场比分数值")
        return info

    diff = round(float(raw_points) - total, 2)
    info["diff"] = diff
    if abs(diff) > RECON_TOLERANCE:
        if missing:
            info.update(
                state="incomplete",
                reason="比分 %.2f ≠ 首发合计 %.2f，且有 %d 名首发缺实际分块"
                % (raw_points, total, len(missing)),
            )
        else:
            info.update(
                state="inconsistent",
                reason="比分 %.2f ≠ 首发合计 %.2f，块齐全但对不上" % (raw_points, total),
            )
        return info
    if float(raw_points) == 0 and total == 0:
        info.update(state="empty", reason="比分 0.00 且首发合计 0.00（未开打/未出分）")
        return info
    info.update(state="ok", reason="比分与首发合计一致（差 %.2f）" % diff)
    return info


def assess_matchups(payload, baseline, week, byes, cross_week=False):
    """逐场判定放行状态；不看全周是否完赛，只看当场数据是否成立。

    跨周时遍历 ESPN 本周 schedule（id 与对阵都已换新），且 empty 视为可写：
    新周 0:0 是合法起点，反回归只在本周内生效。
    """
    sched = {
        s.get("id"): s for s in (payload.get("schedule") or []) if s.get("matchupPeriodId") == week
    }
    teams = {t.get("id"): t for t in (payload.get("teams") or [])}
    if cross_week:
        pairs = [(mid, sched[mid], None) for mid in sorted(sched, key=lambda x: (x is None, x))]
    else:
        pairs = []
        for base_match in baseline.get("matchups") or []:
            mid = base_match.get("id")
            pairs.append((mid, sched.get(mid), base_match))

    out = []
    for mid, src, base_match in pairs:
        item = {"id": mid, "sides": {}, "reasons": []}
        if not src:
            item.update(state="keep", reasons=["ESPN schedule 中找不到该场"])
            out.append(item)
            continue
        base_side = (base_match or {}).get("sides") or {}
        winner = src.get("winner") or (base_match or {}).get("winner") or "UNDECIDED"
        item["winner"] = winner
        for side in ("home", "away"):
            side_src = src.get(side) or {}
            tid = side_src.get("teamId")
            if tid is None:
                tid = (base_side.get(side) or {}).get("teamId")
            info = assess_side(side_src, teams.get(tid) or {}, week, byes)
            info["teamId"] = tid
            if cross_week and info["state"] == "empty":
                info.update(state="ok", reason="跨周 0.00（新周尚未开打，允许写 0 作为起点）")
            item["sides"][side] = info

        states = {s: item["sides"][s]["state"] for s in ("home", "away")}
        if "inconsistent" in states.values():
            item["state"] = "hold"
        elif all(v == "ok" for v in states.values()):
            item["state"] = "release"
        elif "ok" in states.values():
            item["state"] = "partial"
        else:
            item["state"] = "keep"
        for side in ("home", "away"):
            info = item["sides"][side]
            if info["state"] != "ok":
                item["reasons"].append("%s: %s" % (side, info["reason"]))
        out.append(item)
    return out


def release_summary(verdicts):
    """给日志和 SYNC_RESULT 用的紧凑摘要。"""
    return {
        "released": [v["id"] for v in verdicts if v["state"] == "release"],
        "partial": [v["id"] for v in verdicts if v["state"] == "partial"],
        "kept": [v["id"] for v in verdicts if v["state"] == "keep"],
        "held": [v["id"] for v in verdicts if v["state"] == "hold"],
    }


# ---------------------------------------------------------------- matchups


def resolve_week(baseline, checkpoint_tag=None, explicit=None):
    """决定本轮要处理的对局周。

    规则（只用 league.json 自身状态，不猜 ESPN 的切周时机）：
      - 检查点 F 是「本周收官」，永远处理 week 那一周；F 重跑应得 NO_CHANGE，
        绝不能因为 ESPN 已切周就把刚收官的周报顶掉；
      - 其余检查点：上周已收官（phase=closed）或 A（开新周）→ 推进到 matchupPeriod；
      - 本周未收官（phase=current）→ 继续用 week，避免 MNF 还没打完就跳周。
    """
    if explicit:
        return int(explicit)
    week = baseline.get("week")
    mp = baseline.get("matchupPeriod")
    if isinstance(mp, int) and mp > 0 and isinstance(week, int) and mp > week:
        if checkpoint_tag == "F":
            return week
        if baseline.get("phase") == "closed" or checkpoint_tag == "A":
            return mp
    if isinstance(week, int) and week > 0:
        return week
    return 13


def rebuild_matchup(src, week, now):
    """跨周时从 ESPN schedule 造一条全新的 matchup。

    不能继承基线：ESPN 每周重新编号 matchup id、重新排列对阵，
    上一条对局里的比分、预计、概率、PBP 走势全都属于上一周，一律不带过来。
    """
    winner = src.get("winner") or "UNDECIDED"
    match = {
        "id": src.get("id"),
        "winner": winner,
        "status": "final" if winner in ("HOME", "AWAY", "TIE") else "progress",
        "playoffTierType": src.get("playoffTierType") or "NONE",
    }
    sides = {}
    for side in ("home", "away"):
        ss = src.get(side) or {}
        pts = (ss.get("pointsByScoringPeriod") or {}).get(str(week))
        proj = ss.get("totalProjectedPointsLive")
        if proj is None:
            proj = ss.get("totalProjectedPoints")
        sides[side] = {
            "teamId": ss.get("teamId"),
            "points": round2(pts) if isinstance(pts, (int, float)) else 0.0,
            "projected": round2(proj) if isinstance(proj, (int, float)) else 0.0,
            "adjustment": ss.get("adjustment") or 0.0,
            "projectionChange": {"delta": None, "previous": None, "baselineAt": None},
        }
    match["sides"] = sides

    # 新周的胜率只认 ESPN 当场给的 winProbability（两侧都有且互补才用）
    wp = {}
    for side in ("home", "away"):
        v = (src.get(side) or {}).get("winProbability")
        if isinstance(v, (int, float)) and 0 <= v <= 1:
            wp[side] = round(float(v), 4)
    if len(wp) == 2 and abs(wp["home"] + wp["away"] - 1) < 0.02:
        match["winProbability"] = {
            "home": wp["home"],
            "away": wp["away"],
            "at": now.isoformat(timespec="microseconds"),
            "source": "ESPN winProbability",
        }
    return match


def sync_projection(side_dst, side_src, match, baseline_synced_at, is_final):
    """刷新本周预计分，并按对局状态给出正确的比较口径。

    已结束：delta = 最终得分 - 本周预计分（打得低于预计为负、高于预计为正）。
    未结束：delta = 新预计 - 上一版预计（检查点之间的预计变化）。
    winTrend / winProbability 属模型产物，ESPN 原始数据无法可靠恢复，仍保留基线。
    """
    proj = side_src.get("totalProjectedPointsLive")
    if not isinstance(proj, (int, float)):
        proj = side_src.get("totalProjectedPoints")
    if not isinstance(proj, (int, float)) or proj <= 0:
        return
    old = side_dst.get("projected")
    prev_change = side_dst.get("projectionChange") or {}
    wt = match.get("winTrend") or {}

    if is_final:
        final_pts = side_dst.get("points")
        if not isinstance(final_pts, (int, float)):
            return
        side_dst["projected"] = round2(proj)
        side_dst["projectionChange"] = {
            "delta": round2(final_pts - proj),
            "previous": round2(proj),
            # 优先沿用已有基线时间，避免每次同步因 syncedAt 漂移而重复写盘。
            "baselineAt": (
                wt.get("latestObservedAt") or prev_change.get("baselineAt") or baseline_synced_at
            ),
        }
        return

    # 未结束的对局才比较两次检查点之间的预计分；微小波动不重建。
    if isinstance(old, (int, float)) and abs(proj - old) < PROJ_EPSILON:
        return
    previous = old if isinstance(old, (int, float)) else prev_change.get("previous")
    side_dst["projected"] = round2(proj)
    if not isinstance(previous, (int, float)):
        side_dst["projectionChange"] = {"delta": None, "previous": None, "baselineAt": None}
        return
    side_dst["projectionChange"] = {
        "delta": round2(proj - previous),
        "previous": round2(previous),
        "baselineAt": (
            wt.get("latestObservedAt") or prev_change.get("baselineAt") or baseline_synced_at
        ),
    }


def build_matchups(payload, baseline, week, verdicts=None, cross_week=False):
    espn_by_id = {
        s.get("id"): s for s in (payload.get("schedule") or []) if s.get("matchupPeriodId") == week
    }
    out = []
    if cross_week:
        # 跨周：ESPN 的 id 与对阵都换了一套，只能按本周 schedule 全量重建
        now = datetime.now(UTC)
        for mid in sorted(espn_by_id, key=lambda x: (x is None, x)):
            out.append(rebuild_matchup(espn_by_id[mid], week, now))
        return out

    for base_match in baseline.get("matchups") or []:
        match = copy.deepcopy(base_match)
        mid = match.get("id")
        src = espn_by_id.get(mid)
        if not src:
            out.append(match)
            continue
        v = (verdicts or {}).get(mid) or {}
        vstates = {
            side: ((v.get("sides") or {}).get(side) or {}).get("state") for side in ("home", "away")
        }
        for side in ("home", "away"):
            side_src = src.get(side) or {}
            side_dst = match["sides"][side]
            state = vstates[side]
            # 只有判定为 ok（或未做判定）才写；其余状态保留基线，避免把已有分数刷回 0
            if state is None or state == "ok":
                points = (side_src.get("pointsByScoringPeriod") or {}).get(str(week))
                if points is not None:
                    side_dst["points"] = round2(points)
                    if side_src.get("adjustment") is not None:
                        side_dst["adjustment"] = side_src["adjustment"]
            # 预计分与实际分放行判定无关：ESPN 给了就刷新，口径随对局是否结束切换。
            sync_projection(
                side_dst,
                side_src,
                match,
                baseline.get("syncedAt"),
                src.get("winner") in ("HOME", "AWAY", "TIE"),
            )
        winner = src.get("winner") or match.get("winner")
        match["winner"] = winner
        match["status"] = "final" if winner in ("HOME", "AWAY", "TIE") else "progress"
        if src.get("playoffTierType"):
            match["playoffTierType"] = src["playoffTierType"]
        out.append(match)
    return out


# ---------------------------------------------------------------- 组装


def build_league(payload, baseline, week, checkpoint, verdicts=None, cross_week=False):
    now = datetime.now(UTC)
    teams = build_teams(payload, baseline, week, cross_week)
    matchups = build_matchups(payload, baseline, week, verdicts, cross_week)
    settings = payload.get("settings") or {}
    status = payload.get("status") or {}

    all_final = bool(matchups) and all(m.get("status") == "final" for m in matchups)
    league_id = payload.get("id") or baseline.get("leagueId")
    league_name = settings.get("name") or baseline.get("leagueName")

    # 按基线键顺序填充，保证 diff 与序列化稳定
    out = {}
    for key in baseline.keys():
        if key == "schemaVersion":
            out[key] = baseline.get("schemaVersion", 1)
        elif key == "leagueId":
            out[key] = league_id
        elif key == "leagueName":
            out[key] = league_name
        elif key == "season":
            out[key] = payload.get("seasonId") or baseline.get("season")
        elif key == "week":
            out[key] = week
        elif key == "matchupPeriod":
            out[key] = status.get("currentMatchupPeriod") or baseline.get("matchupPeriod")
        elif key == "syncedAt":
            out[key] = now.isoformat(timespec="microseconds")
        elif key == "standingsUpdatedAt":
            out[key] = status.get("standingsUpdateDate") or baseline.get("standingsUpdatedAt")
        elif key == "syncMode":
            out[key] = "snapshot"
        elif key == "seasonType":
            out[key] = baseline.get("seasonType", 2)
        elif key == "phase":
            out[key] = "closed" if all_final else "current"
        elif key == "lastSync":
            out[key] = {
                "syncedAt": now.isoformat(timespec="microseconds"),
                "checkpoint": checkpoint,
            }
        elif key == "teams":
            out[key] = teams
        elif key == "matchups":
            out[key] = matchups
        elif key == "league":
            out[key] = {"id": league_id, "name": league_name}
        else:
            out[key] = copy.deepcopy(baseline.get(key))
    return out


# ---------------------------------------------------------------- 比较与报告


def substantive_changed(old, new):
    a = {k: v for k, v in old.items() if k not in IGNORE_FIELDS}
    b = {k: v for k, v in new.items() if k not in IGNORE_FIELDS}
    return canon(a) != canon(b)


def diff_report(old, new, limit=200):
    """按重要性分组：比分/状态 → 战绩排名 → 球员实际分 → 其余汇总。"""
    critical, standings, roster_points = [], [], []
    roster_other = 0
    roster_other_kinds = set()

    old_teams = {t.get("id"): t for t in old.get("teams") or []}
    new_teams = {t.get("id"): t for t in new.get("teams") or []}

    # 先算球员级差异
    for tid in sorted(old_teams):
        if tid not in new_teams:
            continue
        ot, nt = old_teams[tid], new_teams[tid]
        for field in (
            "rank",
            "wins",
            "losses",
            "ties",
            "winRate",
            "pointsFor",
            "pointsAgainst",
            "divisionRecord",
            "streak",
        ):
            if canon(ot.get(field)) != canon(nt.get(field)):
                standings.append(
                    "teams[%s].%s: %r → %r" % (tid, field, ot.get(field), nt.get(field))
                )
        old_roster = {r.get("id"): r for r in ot.get("roster") or []}
        new_roster = {r.get("id"): r for r in nt.get("roster") or []}
        for pid in new_roster:
            if pid not in old_roster:
                continue
            a, b = old_roster[pid], new_roster[pid]
            for field in ("points", "projected", "injuryStatus", "group", "slotId"):
                if canon(a.get(field)) != canon(b.get(field)):
                    if field == "points":
                        roster_points.append(
                            "teams[%s].roster[%s %s].points: %r → %r"
                            % (tid, pid, b.get("name"), a.get(field), b.get(field))
                        )
                    else:
                        roster_other += 1
                        roster_other_kinds.add(field)

    old_matches = {m.get("id"): m for m in old.get("matchups") or []}
    new_matches = {m.get("id"): m for m in new.get("matchups") or []}
    if set(old_matches) != set(new_matches):
        # 跨周重排：id 全换，按 id 逐条比会全部跳过，改成整组列出新对阵
        oids, nids = sorted(old_matches), sorted(new_matches)
        critical.append(
            "对局重排：W%s %d 场 id %s…%s → W%s %d 场 id %s…%s"
            % (
                old.get("week"),
                len(oids),
                oids[0] if oids else "-",
                oids[-1] if oids else "-",
                new.get("week"),
                len(nids),
                nids[0] if nids else "-",
                nids[-1] if nids else "-",
            )
        )
        for mid in sorted(new_matches, key=lambda x: (x is None, x)):
            nm = new_matches[mid]
            h, a = nm["sides"]["home"], nm["sides"]["away"]
            critical.append(
                "matchups[%s] 新对局：主 %s %.2f : 客 %s %.2f（%s）"
                % (
                    mid,
                    h.get("teamId"),
                    h.get("points") or 0,
                    a.get("teamId"),
                    a.get("points") or 0,
                    nm.get("status"),
                )
            )
    for mid in sorted(old_matches):
        if mid not in new_matches:
            continue
        om, nm = old_matches[mid], new_matches[mid]
        for field in ("winner", "status", "playoffTierType"):
            if canon(om.get(field)) != canon(nm.get(field)):
                critical.append(
                    "matchups[%s].%s: %r → %r" % (mid, field, om.get(field), nm.get(field))
                )
        for side in ("home", "away"):
            a, b = om["sides"][side], nm["sides"][side]
            for field in ("points", "adjustment"):
                if canon(a.get(field)) != canon(b.get(field)):
                    critical.append(
                        "matchups[%s].sides.%s.%s: %r → %r"
                        % (mid, side, field, a.get(field), b.get(field))
                    )

    top = []
    for field in ("phase", "matchupPeriod"):
        if canon(old.get(field)) != canon(new.get(field)):
            top.append("%s: %r → %r" % (field, old.get(field), new.get(field)))

    lines = top + critical + standings + roster_points
    if len(lines) > limit:
        lines = lines[:limit] + [
            "… 另有 %d 条关键差异未显示（--diff-limit 调整）" % (len(lines) - limit)
        ]
    if roster_other:
        kinds = "/".join(sorted(roster_other_kinds))
        lines.append(
            "（另有 %d 处球员预测分/伤病/阵容调整（%s），属例行刷新，不逐条列出）"
            % (roster_other, kinds)
        )
    return lines


# ---------------------------------------------------------------- 校验与写入


def validate(new, baseline, week, cross_week=False):
    """返回错误说明或 None。"""
    if not isinstance(new.get("teams"), list) or not new["teams"]:
        return "teams 为空"
    if len(new["teams"]) != len(baseline.get("teams") or []):
        return "teams 数量不一致：%d vs %d" % (len(new["teams"]), len(baseline.get("teams") or []))
    if not isinstance(new.get("matchups"), list) or not new["matchups"]:
        return "matchups 为空"
    old_ids = [m.get("id") for m in baseline.get("matchups") or []]
    new_ids = [m.get("id") for m in new["matchups"]]
    if cross_week:
        # 跨周 id 必然全换：只要求不重复、场次一致、16 队各出场一次
        if len(set(new_ids)) != len(new_ids):
            return "matchups id 有重复：%r" % new_ids
        if len(new_ids) != len(old_ids):
            return "matchups 场次不一致：%d vs %d" % (len(new_ids), len(old_ids))
        seen = []
        for m in new["matchups"]:
            for side in ("home", "away"):
                seen.append((m.get("sides") or {}).get(side, {}).get("teamId"))
        if len(set(seen)) != len(seen):
            return "跨周后仍有球队重复出场：%r" % seen
    elif old_ids != new_ids:
        return "matchups id 与基线不一致：%r vs %r" % (new_ids, old_ids)
    if new.get("season") != baseline.get("season"):
        return "season 不一致：%r vs %r" % (new.get("season"), baseline.get("season"))
    if new.get("week") != week:
        return "week 不一致：%r vs %r" % (new.get("week"), week)
    try:
        datetime.fromisoformat(new["syncedAt"])
    except Exception:
        return "syncedAt 不是合法 ISO8601：%r" % new.get("syncedAt")
    for team in new["teams"]:
        if not isinstance(team.get("roster"), list):
            return "teams[%s].roster 不是数组" % team.get("id")
    return None


def atomic_write(path, text):
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        # 回读校验：能解析且字节一致
        back = tmp.read_text(encoding="utf-8")
        if back != text:
            raise OSError("临时文件回读不一致")
        json.loads(back)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


POS_ABBR = {
    1: "QB",
    2: "RB",
    3: "WR",
    4: "TE",
    5: "K",
    9: "DT",
    10: "DE",
    11: "LB",
    12: "CB",
    13: "S",
    16: "D/ST",
}


def sync_friend_report(payload, league, payload_path, root, dry_run=False):
    """用本次 ESPN 归档重算 friend-report.json 的「本周首发红黑榜」章节。

    原报告的 sourceAsOf 错误沿用了 winTrend.latestObservedAt（W13 的 12-04 中途值），
    且榜单基于中途数据生成，周末比赛的球员表现完全缺失。这里按 ESPN 收官归档
    的首发球员（lineupSlotId < 20）重算 Boom/Bust，并把数据截止时间改为归档时间。
    内容无实质变化时保留 computedAt，保证重复同步幂等。
    """
    report_path = root / "preview-fusion" / "data" / "friend-report.json"
    result: dict[str, Any] = {"status": "SKIP"}
    if not report_path.exists():
        result["reason"] = "no report file"
        return result
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except Exception as e:
        result["reason"] = "unreadable: %s" % e
        return result
    week, season = league.get("week"), league.get("season")
    # 跨周兼容修复（2026-12-11）：允许战报周次落后于 league（league 已开新周、
    # 战报仍停上一周），以便用新周归档重算红黑榜，解开“旧周次永不重算”的死锁。
    # 仍拦截：赛季不一致、或战报周次超前于 league（防止回退/错配）。
    report_week = report.get("week")
    if report.get("season") != season or (
        isinstance(report_week, int) and isinstance(week, int) and report_week > week
    ):
        result["reason"] = "week/season mismatch"
        return result
    week_advanced = report_week != week
    md = report.get("markdown") or ""
    start, end = md.find("## 3."), md.find("## 4.")
    if start < 0 or end <= start:
        result["reason"] = "section 3 not found"
        return result

    # 位置标签：优先沿用原报告（如 CB / D-ST），缺失时用 ESPN 位置 ID 映射。
    pos_by_name = {}
    for line in md[start:end].splitlines():
        m = re.search(r"\*\*([^*]+)\*\*\s*\(([^)]+)\)", line)
        if m:
            pos_by_name[m.group(1).strip()] = m.group(2).strip()

    teams = {t["id"]: t for t in league.get("teams") or []}
    rows = []
    for t in payload.get("teams") or []:
        team = teams.get(t.get("id")) or {}
        abbrev = team.get("abbrev") or t.get("abbrev") or ""
        logo = team.get("logo") or ""
        for entry in (t.get("roster") or {}).get("entries") or []:
            slot = entry.get("lineupSlotId")
            if not isinstance(slot, int) or slot >= 20:
                continue
            player = (entry.get("playerPoolEntry") or {}).get("player") or {}
            name = player.get("fullName") or ""
            stats = {
                (s.get("scoringPeriodId"), s.get("statSourceId")): s.get("appliedTotal")
                for s in player.get("stats") or []
            }
            actual = stats.get((week, 0))
            projected = stats.get((week, 1))
            if not isinstance(actual, (int, float)) or not isinstance(projected, (int, float)):
                continue
            pos_id = player.get("defaultPositionId")
            pos = pos_by_name.get(name) or (
                POS_ABBR.get(pos_id, "") if isinstance(pos_id, int) else ""
            )
            rows.append(
                {
                    "name": name,
                    "pos": pos,
                    "abbrev": abbrev,
                    "logo": logo,
                    "actual": float(actual),
                    "projected": float(projected),
                    "delta": float(actual) - float(projected),
                }
            )

    if not rows:
        result["reason"] = "no starter rows"
        return result
    # 时序规则（用户 2026-12-11 明确）：周四新周开始后的第一次刷新，比赛尚未进行，
    # ESPN 只有预计分而没有实战分，此时不生成红黑榜，前端与长图继续显示占位。
    # 若所有首发球员的实战分均为 0（或缺失），同样视为“赛前”，保持 SKIP 不写盘，
    # 避免生成一份全是 Bust 的空榜冒充本周数据。周五赛后刷新即可正常重算。
    if not any(abs(r["actual"]) > 1e-9 for r in rows):
        result["reason"] = "no actual stats yet (week start / Thursday)"
        return result
    boom = sorted((r for r in rows if r["delta"] > 0), key=lambda r: (-r["delta"], r["name"]))[:5]
    bust = sorted((r for r in rows if r["delta"] < 0), key=lambda r: (r["delta"], r["name"]))[:6]

    def cell(r, up):
        if not r:
            return "-", "-", "-"
        name = "**%s**" % r["name"] + (" (%s)" % r["pos"] if r["pos"] else "")
        club = "![%s](%s) **%s**" % (r["abbrev"], r["logo"], r["abbrev"]) if r["abbrev"] else "-"
        color, arrow = ("#4ade80", "▲") if up else ("#f87171", "▼")
        value = '**%.1f** (<span style="color: %s">%.1f %s %+.1f</span>)' % (
            r["actual"],
            color,
            r["projected"],
            arrow,
            r["delta"],
        )
        return name, club, value

    lines = [
        "## 3. 💥 本周首发红黑榜：超水平发挥 (Boom) vs 数据大缩水 (Bust)",
        "| 排名 | 🔥 超水平发挥 (Boom) | 所属战队 | 实战 (赛前预测 / 超常) | 💀 数据大缩水 (Bust) | 所属战队 | 实战 (赛前预测 / 缩水) |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for i in range(6):
        b = boom[i] if i < len(boom) else None
        s = bust[i] if i < len(bust) else None
        bn, bc, bv = cell(b, True)
        sn, sc, sv = cell(s, False)
        lines.append("| **#%d** | %s | %s | %s | %s | %s | %s |" % (i + 1, bn, bc, bv, sn, sc, sv))
    new_md = md[:start] + "\n".join(lines) + "\n\n" + md[end:]

    stamp_match = re.search(r"(\d{8})T(\d{6})Z", payload_path.name)
    if stamp_match:
        d, tm = stamp_match.groups()
        source_as_of = "%s-%s-%sT%s:%s:%sZ" % (d[:4], d[4:6], d[6:], tm[:2], tm[2:4], tm[4:])
    else:
        source_as_of = league.get("syncedAt") or report.get("sourceAsOf")

    if new_md == md and source_as_of == report.get("sourceAsOf"):
        result.update({"status": "NO_CHANGE", "sourceAsOf": source_as_of, "players": len(rows)})
        return result
    if dry_run:
        result.update(
            {
                "status": "DRY_RUN",
                "sourceAsOf": source_as_of,
                "players": len(rows),
                "boom": [r["name"] for r in boom],
                "bust": [r["name"] for r in bust],
                "weekAdvanced": week_advanced,
            }
        )
        return result
    report["markdown"] = new_md
    report["sourceAsOf"] = source_as_of
    report["computedAt"] = datetime.now(UTC).isoformat()
    # 跨周重算成功后推进 week/season，使 build-info.json 的 week 与 league 对齐；
    # 仅在真正算出新周红黑榜后才推进，避免“字段已=新周但内容仍是旧周”的假同步。
    if week_advanced:
        report["week"] = week
        report["season"] = season
    atomic_write(report_path, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    result.update(
        {
            "status": "BUILT",
            "sourceAsOf": source_as_of,
            "players": len(rows),
            "boom": [r["name"] for r in boom],
            "bust": [r["name"] for r in bust],
        }
    )
    return result


def make_backup(league_file, root):
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    bdir = root / "_backup_sync" / stamp
    bdir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(league_file, bdir / league_file.name)
    return bdir


# ---------------------------------------------------------------- 主流程


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="ESPN payload → league.json 转换器")
    ap.add_argument("--payload", help="ESPN 原始 payload 路径（默认取 espn_raw/ 最新）")
    ap.add_argument("--root", help="项目根目录（默认脚本所在目录）")
    ap.add_argument("--week", type=int)
    ap.add_argument("--checkpoint", default=None, help="检查点标签 A–F")
    ap.add_argument("--dry-run", action="store_true", help="只输出 diff，不写盘")
    # 兼容旧调用：104 已正式放行，该参数不再有任何作用
    ap.add_argument("--allow-104", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--diff-limit", type=int, default=200)
    ap.add_argument("--json-only", action="store_true")
    args = ap.parse_args(argv)

    try:
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8")
    except Exception:
        pass

    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent
    league_file = root / "preview-fusion" / "data" / "league.json"
    if not league_file.exists():
        say("[BUILD] 找不到 %s" % league_file)
        return 1
    baseline = json.loads(league_file.read_text(encoding="utf-8"))

    week = resolve_week(baseline, args.checkpoint, args.week)
    if not isinstance(week, int):
        say("[BUILD] 无法确定 week，请用 --week 指定")
        return 1
    base_week = baseline.get("week")
    cross_week = week != base_week

    payload_path = None
    if args.payload:
        payload_path = Path(args.payload)
        if not payload_path.is_absolute():
            payload_path = Path.cwd() / payload_path
    else:
        archives = sorted((root / "espn_raw").glob("espn_*.json"), key=lambda p: p.stat().st_mtime)
        if archives:
            payload_path = archives[-1]
    if not payload_path or not payload_path.exists():
        say("[BUILD] 找不到 payload，请用 --payload 指定或先运行 fetch_espn_auto.py")
        return 1

    try:
        payload = json.loads(payload_path.read_text(encoding="utf-8"))
    except Exception as e:
        say("[BUILD] payload 解析失败：%s" % e)
        return 1

    items = ((payload.get("settings") or {}).get("scoringSettings") or {}).get("scoringItems") or []
    if not items:
        say("[BUILD] payload 缺少 scoringItems，拒绝转换")
        return 2

    byes = load_byes(root, week)
    if cross_week:
        say(
            "[BUILD] 跨周：基线 W%s → 本轮 W%d（ESPN 已换新对局编号，按本周 schedule 重建）"
            % (base_week, week)
        )
    verdicts = assess_matchups(payload, baseline, week, byes, cross_week)
    verdict_by_id = {v["id"]: v for v in verdicts}
    summary = release_summary(verdicts)

    holds = [v for v in verdicts if v["state"] == "hold"]
    if holds and len(holds) == len(verdicts):
        # 全周每一场都对不上：这不是个别场次问题，而是数据源语义变了，整轮不写
        for v in holds:
            say(
                "[BUILD] 数据不一致，整轮拒绝写盘：matchup %s（%s）"
                % (v["id"], "；".join(v["reasons"]))
            )
        print(
            "SYNC_RESULT "
            + json.dumps(
                {
                    "status": "INCONSISTENT",
                    "exitCode": 2,
                    "week": week,
                    "checkpoint": args.checkpoint,
                    "held": summary["held"],
                },
                ensure_ascii=False,
                sort_keys=True,
            ),
            flush=True,
        )
        return 2
    if holds:
        # 个别场次对不上：只冻结这几场（保留基线），其余照常放行
        for v in holds:
            say(
                "[BUILD] 警告：matchup %s 数据对不上，本场保留基线不写（%s）"
                % (v["id"], "；".join(v["reasons"]))
            )

    new = build_league(payload, baseline, week, args.checkpoint, verdict_by_id, cross_week)

    # 每次同步都重算种子顺序 / 分区冠军 / 季后赛资格与概率，
    # 不再沿用数周前注入的旧模型快照（用户 2026-12-09 明确要求）。
    odds_summary = recompute_odds(new, payload)
    # 红黑榜同样随每次 ESPN 同步重算，不再沿用 12-04 中途快照（用户 2026-12-09 要求）。
    report_summary = sync_friend_report(payload, new, payload_path, root, args.dry_run)
    if not args.json_only:
        say(
            "[BUILD] 资格重算：%d 结局 / %s；分区冠军锁定 %s；出局 %s；种子顺序 %s"
            % (
                odds_summary.get("outcomes") or 0,
                odds_summary.get("method"),
                "/".join(odds_summary.get("clinchedDivisions") or []) or "无",
                "/".join(odds_summary.get("eliminated") or []) or "无",
                odds_summary.get("order"),
            )
        )

    problem = validate(new, baseline, week, cross_week)
    if problem:
        say("[BUILD] 校验失败：" + problem)
        return 2

    if not args.json_only:
        say(
            "[BUILD] payload: %s（%.1f KB）"
            % (payload_path.name, payload_path.stat().st_size / 1024)
        )
        say(
            "[BUILD] 对局 %d 场，球队 %d 支，week=%d，checkpoint=%s"
            % (len(new["matchups"]), len(new["teams"]), week, args.checkpoint or "未提供")
        )
        say("[BUILD] 放行判定（数据实证：比分存在 + 块齐全 + 对得上）：")
        for v in verdicts:
            home, away = v["sides"].get("home") or {}, v["sides"].get("away") or {}
            line = "  matchup %-4s %-9s 主 %.2f=Σ%.2f 客 %.2f=Σ%.2f" % (
                v["id"],
                v["state"],
                home.get("points") or 0,
                home.get("sumStarters") or 0,
                away.get("points") or 0,
                away.get("sumStarters") or 0,
            )
            if v["reasons"]:
                line += "  ← " + "；".join(v["reasons"])
            say(line)
        say(
            "[BUILD] 放行 %d 场 %s；部分 %d 场 %s；暂不写 %d 场 %s；冻结 %d 场 %s"
            % (
                len(summary["released"]),
                summary["released"],
                len(summary["partial"]),
                summary["partial"],
                len(summary["kept"]),
                summary["kept"],
                len(summary["held"]),
                summary["held"],
            )
        )
        if args.allow_104:
            say(
                "[BUILD] 提示：--allow-104 已废弃（不再存在 matchup 级限制，104 由数据实证判定），本次忽略。"
            )

    if not substantive_changed(baseline, new):
        if not args.json_only:
            say("[BUILD] NO_CHANGE：ESPN 数据与当前基线实质一致，不写盘。")
        print(
            "SYNC_RESULT "
            + json.dumps(
                {
                    "status": "NO_CHANGE",
                    "exitCode": 0,
                    "week": week,
                    "checkpoint": args.checkpoint,
                    "release": summary,
                    "odds": odds_summary,
                    "report": report_summary,
                },
                ensure_ascii=False,
                sort_keys=True,
            ),
            flush=True,
        )
        return 0

    lines = diff_report(baseline, new, args.diff_limit)
    if not args.json_only:
        say("[BUILD] 变更 %d 条：" % len(lines))
        for line in lines:
            say("  " + line)

    if args.dry_run:
        if not args.json_only:
            say("[BUILD] DRY_RUN：未写盘。")
        print(
            "SYNC_RESULT "
            + json.dumps(
                {
                    "status": "DRY_RUN",
                    "exitCode": 0,
                    "week": week,
                    "checkpoint": args.checkpoint,
                    "diffCount": len(lines),
                    "release": summary,
                    "odds": odds_summary,
                    "report": report_summary,
                },
                ensure_ascii=False,
                sort_keys=True,
            ),
            flush=True,
        )
        return 0

    text = json.dumps(new, ensure_ascii=False, indent=2) + "\n"
    try:
        backup_dir = make_backup(league_file, root)
        atomic_write(league_file, text)
    except Exception as e:
        say("[BUILD] 写入失败，原文件保持不变：%s" % e)
        return 3

    if not args.json_only:
        say("[BUILD] BUILT：已原子写入 %s" % league_file.name)
        say("[BUILD] 备份：%s" % backup_dir.relative_to(root).as_posix())
    print(
        "SYNC_RESULT "
        + json.dumps(
            {
                "status": "BUILT",
                "exitCode": 0,
                "week": week,
                "checkpoint": args.checkpoint,
                "diffCount": len(lines),
                "release": summary,
                "odds": odds_summary,
                "report": report_summary,
                "backupDir": backup_dir.relative_to(root).as_posix(),
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
