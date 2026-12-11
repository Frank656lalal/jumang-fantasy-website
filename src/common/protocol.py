"""自动化结果协议（SYNC_RESULT / RELEASE_RESULT）输出与凭据脱敏。"""

from __future__ import annotations

import json
from typing import Any


def say(msg: str = "") -> None:
    print(msg, flush=True)


def emit_result(prefix: str, result: dict[str, Any]) -> None:
    """按固定单行 JSON 前缀输出，供调度器/WorkBuddy 机器解析。"""
    print(prefix + " " + json.dumps(result, ensure_ascii=False, sort_keys=True), flush=True)


def emit_sync(result: dict[str, Any]) -> None:
    emit_result("SYNC_RESULT", result)


def emit_release(result: dict[str, Any]) -> None:
    emit_result("RELEASE_RESULT", result)


def redact(text: str, *secrets: str) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text
