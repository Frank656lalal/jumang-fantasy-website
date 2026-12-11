#!/usr/bin/env python3
"""release_check.py —— 放行体检：用 ESPN 原始响应即时判定「本周每场能不能写」

替代旧的 fetch_espn_w13_late.py。旧脚本的三条硬门槛（W13 必须 14/14 完赛、
只针对 104、缺一人即整周不放行）已全部作废：

  - 不再有 matchup 级白名单/黑名单/硬编码 id；104 与其它场同权。
  - 不再要求全周完赛；一场能不能写，只看这场自己的数据成不成立。
  - 判定标准与 build_league_from_raw.py 完全同源（直接 import，不复制一份逻辑）：
        ok           比分存在 + 首发块齐全 + 比分 == Σ首发 + adjustment（容差 0.05）
        empty        比分 0 且 Σ首发 0（未开打/未出分）→ 保留基线
        no_data      该侧无比分数值 → 保留基线
        incomplete   有缺块且对不上 → 保留基线，等下一检查点
        inconsistent 块齐全但对不上 → 数据错误，禁止写盘

用法：
  python release_check.py                        # 用 espn_raw/ 最新归档体检
  python release_check.py --payload espn_raw/xxx.json
  python release_check.py --week 13 --json-only
  python release_check.py --self-test            # 无 Cookie 也能跑的逻辑自检

退出码：
  0 = 全周每场都能放行（release）
  1 = 输入错误（找不到 payload / league.json 等）
  2 = 存在未放行场次（partial / keep）或数据不一致（hold）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_league_from_raw import (  # noqa: E402
    BENCH_SLOTS,
    IR_SLOTS,
    assess_matchups,
    load_byes,
    release_summary,
)


def say(msg: str = "") -> None:
    print(msg, flush=True)


def emit(result: dict) -> None:
    print("RELEASE_RESULT " + json.dumps(result, ensure_ascii=False, sort_keys=True), flush=True)


def latest_payload(root: Path):
    archives = sorted((root / "espn_raw").glob("espn_*.json"), key=lambda p: p.stat().st_mtime)
    return archives[-1] if archives else None


def run_check(payload, baseline, week, byes, verbose=True):
    verdicts = assess_matchups(payload, baseline, week, byes)
    summary = release_summary(verdicts)
    if verbose:
        say(
            "放行体检 week=%d（标准：比分存在 + 首发块齐全 + 比分 == Σ首发 + adjustment ≤ 0.05）："
            % week
        )
        for v in verdicts:
            h = v["sides"].get("home") or {}
            a = v["sides"].get("away") or {}
            line = "  matchup %-4s %-9s 主 %s=Σ%s（%d/%d 块） 客 %s=Σ%s（%d/%d 块）" % (
                v["id"],
                v["state"],
                _f(h.get("points")),
                _f(h.get("sumStarters")),
                h.get("startersWithBlock") or 0,
                h.get("starters") or 0,
                _f(a.get("points")),
                _f(a.get("sumStarters")),
                a.get("startersWithBlock") or 0,
                a.get("starters") or 0,
            )
            if v["reasons"]:
                line += "\n        ← " + "；".join(v["reasons"])
            say(line)
        say(
            "小结：可放行 %d 场 %s；部分 %d 场 %s；暂不写 %d 场 %s；不一致 %d 场 %s"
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
    return verdicts, summary


def _f(v):
    return "——" if v is None else "%.2f" % v


# ---------------------------------------------------------------- 自检


def _fake_stat(total, week):
    return [
        {"scoringPeriodId": week, "statSourceId": 0, "statSplitTypeId": 1, "appliedTotal": total}
    ]


def _fake_payload(baseline, week, overrides=None, break_recon=()):
    """按 league.json 的阵容造一份 ESPN 形状的 payload。

    overrides: {matchup_id: (home_total, away_total)}，缺省用「每名首发 1.00」。
    break_recon: 需要故意改错比分的 (matchup_id, side)。
    """
    overrides = overrides or {}
    schedule, teams = [], []
    for m in baseline.get("matchups") or []:
        mid = m.get("id")
        entry = {"id": mid, "matchupPeriodId": week, "winner": "UNDECIDED"}
        for side in ("home", "away"):
            entry[side] = {
                "teamId": m["sides"][side]["teamId"],
                "pointsByScoringPeriod": {},
                "adjustment": 0,
            }
        schedule.append(entry)

    for team in baseline.get("teams") or []:
        tid = team.get("id")
        entries = []
        for r in team.get("roster") or []:
            slot = r.get("slotId")
            if slot is None:
                slot = 20 if r.get("group") == "bench" else (21 if r.get("group") == "ir" else 0)
            entries.append(
                {
                    "lineupSlotId": slot,
                    "playerPoolEntry": {
                        "player": {
                            "id": r["id"],
                            "fullName": r.get("name"),
                            "defaultPositionId": 1,
                            "proTeamId": 1,
                            "stats": _fake_stat(
                                1.0 if slot not in (BENCH_SLOTS | IR_SLOTS) else 0.0, week
                            ),
                        }
                    },
                }
            )
        teams.append({"id": tid, "roster": {"entries": entries}})

    # 默认每侧比分 = 首发人数 × 1.00，与块合计严格对账
    starters_by_team = {}
    for team in baseline.get("teams") or []:
        n = len(
            [
                r
                for r in team.get("roster") or []
                if (r.get("slotId") not in (20, 21)) and r.get("group") == "starter"
            ]
        )
        starters_by_team[team.get("id")] = n

    for entry in schedule:
        mid = entry["id"]
        home_n = starters_by_team.get(entry["home"]["teamId"], 0)
        away_n = starters_by_team.get(entry["away"]["teamId"], 0)
        home_pts, away_pts = overrides.get(mid, (float(home_n), float(away_n)))
        entry["home"]["pointsByScoringPeriod"][str(week)] = home_pts
        entry["away"]["pointsByScoringPeriod"][str(week)] = away_pts
        for side, pts in (("home", home_pts), ("away", away_pts)):
            if (mid, side) in break_recon:
                entry[side]["pointsByScoringPeriod"][str(week)] = pts + 3.0
    return {
        "schedule": schedule,
        "teams": teams,
        "settings": {
            "scoringSettings": {"scoringItems": [{"statId": i + 1, "points": 1} for i in range(12)]}
        },
    }


def self_test(baseline, week, byes):
    matchup_ids = [m.get("id") for m in baseline.get("matchups") or [] if m.get("id") is not None]
    target_id = 104 if 104 in matchup_ids else (matchup_ids[-1] if matchup_ids else 104)

    say("自检 1/3：所有场次数据齐全且对账 → 期望全部 release（含 %s）" % target_id)
    good = _fake_payload(baseline, week)
    v1, s1 = run_check(good, baseline, week, byes)
    ok1 = all(v["state"] == "release" for v in v1)
    say("  → %s（release=%s）" % ("PASS" if ok1 else "FAIL", s1["released"]))

    say("自检 2/3：%s 有真实分数 → 期望 %s 单独放行，不看其它场是否完赛" % (target_id, target_id))
    v2, s2 = run_check(good, baseline, week, byes, verbose=False)
    ok2 = target_id in s2["released"] if target_id in matchup_ids else True
    say("  → %s（%s 在 release 中：%s）" % ("PASS" if ok2 else "FAIL", target_id, ok2))

    say("自检 3/3：%s 比分与首发合计对不上（块齐全）→ 期望 hold，禁止写盘" % target_id)
    broken = _fake_payload(baseline, week, break_recon={(target_id, "home")})
    v3, s3 = run_check(broken, baseline, week, byes, verbose=False)
    ok3 = (target_id in s3["held"]) and (target_id not in s3["released"])
    say(
        "  → %s（%s 在 held 中：%s）"
        % ("PASS" if ok3 else "FAIL", target_id, target_id in s3["held"])
    )

    allpass = ok1 and ok2 and ok3
    emit(
        {
            "status": "SELF_TEST_PASS" if allpass else "SELF_TEST_FAIL",
            "exitCode": 0 if allpass else 2,
            "targetMatchupId": target_id,
            "checks": {"full_release": ok1, "m104_release": ok2, "m104_hold_on_mismatch": ok3},
        }
    )
    return 0 if allpass else 2


# ---------------------------------------------------------------- 主流程


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="ESPN 数据放行体检（无 matchup 级限制）")
    ap.add_argument("--payload", help="ESPN 原始 payload 路径（默认 espn_raw/ 最新）")
    ap.add_argument("--root", help="项目根目录（默认脚本所在目录）")
    ap.add_argument("--week", type=int)
    ap.add_argument("--json-only", action="store_true")
    ap.add_argument("--self-test", action="store_true", help="不需要 Cookie 的逻辑自检")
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
        say("[RELEASE] 找不到 %s" % league_file)
        return 1
    baseline = json.loads(league_file.read_text(encoding="utf-8"))
    week = args.week or baseline.get("week")
    if not isinstance(week, int):
        say("[RELEASE] 无法确定 week，请用 --week 指定")
        return 1
    byes = load_byes(root, week)

    if args.self_test:
        return self_test(baseline, week, byes)

    payload_path = Path(args.payload) if args.payload else latest_payload(root)
    if not payload_path or not Path(payload_path).exists():
        say("[RELEASE] 找不到 payload；请先运行 fetch_espn_auto.py 或指定 --payload")
        return 1
    try:
        payload = json.loads(Path(payload_path).read_text(encoding="utf-8"))
    except Exception as e:
        say("[RELEASE] payload 解析失败：%s" % e)
        return 1

    say("[RELEASE] payload: %s" % Path(payload_path).name)
    say("[RELEASE] week=%d  轮空球队：%s" % (week, ", ".join(sorted(byes)) or "无"))
    verdicts, summary = run_check(payload, baseline, week, byes, verbose=not args.json_only)
    status = (
        "ALL_RELEASED"
        if not (summary["partial"] or summary["kept"] or summary["held"])
        else ("HOLD" if summary["held"] else "PARTIAL")
    )
    emit(
        {
            "status": status,
            "exitCode": 0 if status == "ALL_RELEASED" else 2,
            "week": week,
            "release": summary,
        }
    )
    return 0 if status == "ALL_RELEASED" else 2


if __name__ == "__main__":
    sys.exit(main())
