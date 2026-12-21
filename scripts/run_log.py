# coding: utf-8
"""运行记录：每次任务结束追加一行到 logs/mobile/runs.jsonl，首页用来展示「最近战绩」。

为什么单独落盘：任务状态只在内存里，服务一重启就什么都不剩；小白最常问的就是
「我上一次到底抢到没有、卡在哪」，所以每次都留一条可回看的记录。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List

RUN_FILE = Path(__file__).resolve().parent.parent / "logs" / "mobile" / "runs.jsonl"
MAX_LINES = 300


def append(record: Dict[str, Any]) -> None:
    """追加一条运行记录；出任何问题都静默跳过，不能影响抢票结果。"""
    try:
        RUN_FILE.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False)
        with RUN_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        _trim()
    except Exception:  # noqa: BLE001
        pass


def _trim() -> None:
    """只保留最近 MAX_LINES 条，避免文件无限增长。"""
    try:
        lines = RUN_FILE.read_text(encoding="utf-8").splitlines()
        if len(lines) <= MAX_LINES:
            return
        RUN_FILE.write_text("\n".join(lines[-MAX_LINES:]) + "\n", encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def recent(limit: int = 5) -> List[Dict[str, Any]]:
    """最近的运行记录（新的在前）。"""
    try:
        if not RUN_FILE.exists():
            return []
        lines = RUN_FILE.read_text(encoding="utf-8").splitlines()
    except Exception:  # noqa: BLE001
        return []
    out: List[Dict[str, Any]] = []
    for raw in reversed(lines):
        raw = raw.strip()
        if not raw:
            continue
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
        if len(out) >= max(1, int(limit)):
            break
    return out


def stats() -> Dict[str, Any]:
    """简单统计：总次数 / 成功次数 / 最近一次结果。"""
    try:
        lines = RUN_FILE.read_text(encoding="utf-8").splitlines() if RUN_FILE.exists() else []
    except Exception:  # noqa: BLE001
        lines = []
    total = success = 0
    for raw in lines:
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        if item.get("dry_run"):
            continue
        total += 1
        if item.get("status") == "completed":
            success += 1
    return {"total": total, "success": success, "file": str(RUN_FILE), "now": time.strftime("%Y-%m-%d %H:%M:%S")}
