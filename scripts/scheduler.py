# coding: utf-8
"""预约开抢：到开售前 N 分钟自动把抢票任务拉起来（网页可以关掉）。

小白的真实痛点不是「怎么点开始」，而是「我到底要不要提前守着」。
所以这里提供预约：填好开售时间点一次，到点前自动进入分层等待，人只要在场就行。
"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from .task_runner import runner as default_runner


def parse_sale(text: Any) -> Optional[datetime]:
    """解析开售时间；兼容 2026-12-31 20:00 / 12-31 20:00 / 2026/12/31 20:00。"""
    raw = str(text or "").strip().replace("/", "-")
    if not raw:
        return None
    if len(raw.split("-")[0]) <= 2:  # 缺年份：补当年
        raw = f"{datetime.now().year}-{raw}"
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%m-%d %H:%M:%S", "%m-%d %H:%M"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


class Scheduler:
    """单实例预约器：同一时间只保留一个预约。"""

    def __init__(self, task_runner=None) -> None:
        self._runner = task_runner or default_runner
        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.reset()

    # ---------------- 状态 ----------------
    def reset(self) -> None:
        with self._lock if hasattr(self, "_lock") else _NullLock():
            self.enabled = False
            self.sale_at: Optional[float] = None
            self.sale_text = ""
            self.pre_minutes = 10
            self.state = "idle"
            self.message = ""
            self.task_id = ""
            self.updated_at = time.time()

    def status(self) -> Dict[str, Any]:
        with self._lock:
            now = time.time()
            start_at = (self.sale_at - self.pre_minutes * 60) if self.sale_at else None
            return {
                "enabled": self.enabled,
                "state": self.state,
                "message": self.message,
                "sale_text": self.sale_text,
                "sale_at": self.sale_at,
                "pre_minutes": self.pre_minutes,
                "start_at": start_at,
                "task_id": self.task_id,
                "now": now,
                "remaining": round((start_at - now), 1) if start_at else None,
                "to_sale": round((self.sale_at - now), 1) if self.sale_at else None,
            }

    # ---------------- 操作 ----------------
    def schedule(self, sale_time: Any, pre_minutes: int = 10) -> Dict[str, Any]:
        at = parse_sale(sale_time)
        if not at:
            return {"ok": False, "error": "开售时间看不懂，示例：2026-12-31 20:00"}
        stamp = at.timestamp()
        if stamp <= time.time():
            return {"ok": False, "error": "这个开售时间已经过了，请填下一次开售时间"}
        try:
            pre = int(pre_minutes)
        except (TypeError, ValueError):
            pre = 10
        pre = max(1, min(120, pre))

        with self._lock:
            self.enabled = True
            self.sale_at = stamp
            self.sale_text = at.strftime("%Y-%m-%d %H:%M:%S")
            self.pre_minutes = pre
            self.state = "waiting"
            self.task_id = ""
            self.message = f"已预约：{self.sale_text} 开售，提前 {pre} 分钟自动开抢"
            self.updated_at = time.time()
        self._ensure_thread()
        return {"ok": True, **self.status()}

    def cancel(self) -> Dict[str, Any]:
        with self._lock:
            self.reset()
            self.message = "已取消预约"
            self._stop.set()
        return {"ok": True, **self.status()}

    # ---------------- 内部 ----------------
    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="scheduler", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(1.0):
            with self._lock:
                if not self.enabled:
                    return
                if self.state not in ("waiting", "starting"):
                    return  # 已启动/已过期/已跳过：本线程收工
                if not self.sale_at:
                    return
                start_at = self.sale_at - self.pre_minutes * 60
                now = time.time()
                sale_at = self.sale_at

            if now >= start_at:
                self._fire(start_at, sale_at)
                continue
            if now > sale_at + 1800:  # 开售后半小时还没启动就算过期
                with self._lock:
                    self.state = "expired"
                    self.message = "预约已过期（开售超过 30 分钟未启动）"
                return

    def _fire(self, start_at: float, sale_at: float) -> None:
        with self._lock:
            if self.state != "waiting":
                return
            self.state = "starting"
            self.message = "到点了，正在自动开抢…"

        if self._runner.is_busy():
            with self._lock:
                self.state = "skipped"
                self.message = "到点时已有任务在跑，预约没有重复启动"
            return

        try:
            result = self._runner.start_ticket(None, dry_run=False, backend=None)
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self.state = "error"
                self.message = f"自动开抢启动失败：{exc}"
            return

        with self._lock:
            if result.get("status") == "started":
                self.state = "started"
                self.task_id = str(result.get("task_id") or "")
                self.message = f"已自动开抢（提前 {self.pre_minutes} 分钟）"
            else:
                self.state = "error"
                self.message = str(result.get("message") or "启动失败")
            self.updated_at = time.time()


class _NullLock:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


scheduler = Scheduler()
