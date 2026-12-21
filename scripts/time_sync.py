# coding: utf-8
"""NTP 校时 + 开售前分层刷新节拍（纯标准库，不引入第三方依赖）。

时间语义：offset = 本机时间 - 标准时间；
校准后的当前时间 = 本机时间 - offset。

分层刷新节拍参考 biliTickerBuy 的倒计时上报策略：
距离越近刷新越密，1 小时外每 10 分钟、10 分钟外每 1 分钟、
1 分钟外每 10 秒、最后 10 秒每秒一次。
"""

from __future__ import annotations

import datetime as dt
import json
import socket
import statistics
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

# 最近一次成功的校时结果落盘，网络抽风时还能沿用（NTP 是 UDP，容易被拦）
CACHE_FILE = Path(__file__).resolve().parent.parent / "logs" / "ntp_cache.json"
CACHE_TTL = 7 * 24 * 3600


def _save_cache(offset: float, delay: float, source: str) -> None:
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(
            json.dumps(
                {"offset": offset, "delay": delay, "source": source, "at": time.time()},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass


def _load_cache() -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        if time.time() - float(data.get("at", 0)) <= CACHE_TTL:
            return data
    except (OSError, ValueError, TypeError):
        pass
    return None

DEFAULT_SERVERS = [
    "ntp.aliyun.com",
    "ntp.tencent.com",
    "cn.ntp.org.cn",
    "time.cloudflare.com",
]

NTP_PORT = 123
NTP_UNIX_DELTA = 2208988800  # 1900-01-01 到 1970-01-01 的秒数

# (剩余时间大于等于该值时, 刷新间隔秒数)
LADDER: Sequence[tuple[float, float]] = ((3600, 600), (600, 60), (10, 10), (0, 1))


def _query(server: str, timeout: float = 0.8):
    """向单个 NTP 服务器取一次时间，返回 (offset, delay, server_time)。"""
    packet = b"\x1b" + 47 * b"\x00"
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        t1 = time.time()
        sock.sendto(packet, (server, NTP_PORT))
        data, _ = sock.recvfrom(1024)
        t4 = time.time()
    finally:
        try:
            sock.close()
        except OSError:
            pass
    if len(data) < 48:
        raise ValueError("响应长度不足")
    # 报文偏移 40 起是 transmit timestamp：前 4 字节整秒、后 4 字节小数
    sec = int.from_bytes(data[40:44], "big")
    frac = int.from_bytes(data[44:48], "big")
    if not sec:
        raise ValueError("时间戳为空")
    server_time = sec - NTP_UNIX_DELTA + frac / 2 ** 32
    offset = (t1 + t4) / 2.0 - server_time
    return offset, t4 - t1, server_time


def parse_servers(raw: Any) -> List[str]:
    """把配置里的服务器（数组 / 逗号或换行分隔的字符串）规范成列表。"""
    if not raw:
        return []
    if isinstance(raw, str):
        parts = raw.replace("，", ",").replace(";", ",").replace("\n", ",").split(",")
        return [p.strip() for p in parts if p.strip()]
    if isinstance(raw, (list, tuple, set)):
        return [str(p).strip() for p in raw if str(p).strip()]
    return []


def sync(servers: Optional[Sequence[str]] = None, timeout: float = 0.8, attempts: int = 2) -> Dict[str, Any]:
    """依次尝试多个 NTP 服务器；取延迟最小的若干样本中位数，抗单点抖动。"""
    targets = parse_servers(servers) or list(DEFAULT_SERVERS)
    samples: List[Dict[str, Any]] = []
    errors: List[str] = []

    for server in targets:
        got: Optional[Dict[str, Any]] = None
        for _ in range(max(1, attempts)):
            try:
                offset, delay, _server_time = _query(server, timeout)
            except (OSError, ValueError) as exc:
                errors.append(f"{server}: {exc}")
                continue
            got = {"source": server, "offset": offset, "delay": delay}
            break
        if got is None:
            continue
        samples.append(got)
        # 首选服务器延迟够低就直接采用，少一次往返抖动
        if len(samples) == 1 and float(got["delay"]) <= 0.15:
            break

    if not samples:
        return {
            "ok": False,
            "offset": 0.0,
            "delay": 0.0,
            "source": "local",
            "samples": 0,
            "error": "；".join(errors[:3]) or "无法连接 NTP 服务器",
        }

    low_delay = sorted(samples, key=lambda s: s["delay"])[: max(1, min(3, len(samples)))]
    offset = float(statistics.median(s["offset"] for s in low_delay))
    best = min(low_delay, key=lambda s: s["delay"])
    return {
        "ok": True,
        "offset": offset,
        "delay": float(best["delay"]),
        "source": str(best["source"]),
        "samples": len(samples),
        "error": "",
    }


def describe_offset(offset: float) -> str:
    """把偏移讲成人话：本机快/慢多少秒。"""
    if abs(offset) < 0.005:
        return "本机时间与标准时间一致（偏差小于 5 毫秒）"
    if offset > 0:
        return f"本机比标准时间快 {offset:.3f} 秒（已自动补偿）"
    return f"本机比标准时间慢 {abs(offset):.3f} 秒（已自动补偿）"


class Clock:
    """带偏移的时钟：所有开售判断都走它，避免直接用本机时间。"""

    def __init__(self, servers: Any = None, enable: bool = True, timeout: float = 0.8):
        self.servers: List[str] = parse_servers(servers) or list(DEFAULT_SERVERS)
        self.enable = bool(enable)
        self.timeout = timeout
        self.offset = 0.0
        self.delay = 0.0
        self.source = "local"
        self.synced_at: Optional[float] = None
        self.last_error = ""
        self.rounds = 0

    @property
    def ok(self) -> bool:
        return self.synced_at is not None

    def sync(self, timeout: Optional[float] = None, attempts: int = 2) -> Dict[str, Any]:
        """重新校时；失败时保留上一次的偏移，只用本机时间兜底。"""
        if not self.enable:
            return {
                "ok": False,
                "offset": self.offset,
                "delay": 0.0,
                "source": "local",
                "error": "已关闭自动校时，按本机时间运行",
            }
        self.rounds += 1
        result = sync(self.servers, timeout=timeout or self.timeout, attempts=attempts)
        if result.get("ok"):
            self.offset = float(result["offset"])
            self.delay = float(result["delay"])
            self.source = str(result["source"])
            self.synced_at = time.time()
            self.last_error = ""
            _save_cache(self.offset, self.delay, self.source)
        else:
            self.last_error = str(result.get("error") or "校时失败")
            # 联网失败不代表没法校准：沿用最近一次成功的结果，比直接用慢了的本机时间强
            cached = _load_cache()
            if cached:
                age = max(0.0, time.time() - float(cached.get("at", 0)))
                age_text = f"{age / 60:.0f} 分钟前" if age < 3600 else f"{age / 3600:.1f} 小时前"
                self.offset = float(cached.get("offset") or 0.0)
                self.delay = float(cached.get("delay") or 0.0)
                self.source = f"缓存（{age_text}成功）"
                self.synced_at = time.time()
                return {
                    **result,
                    "ok": True,
                    "offset": self.offset,
                    "delay": self.delay,
                    "source": self.source,
                    "stale": True,
                    "warning": f"联网校时失败，沿用 {age_text}的结果（偏差 {self.offset:+.3f}s）",
                }
            self.source = "local"
            self.synced_at = None
        return result

    def now(self) -> float:
        """校准后的标准时间（epoch 秒）。"""
        return time.time() - self.offset

    def now_dt(self) -> dt.datetime:
        return dt.datetime.fromtimestamp(self.now())

    def summary(self) -> str:
        if not self.ok:
            return f"未校时，按本机时间运行（{self.last_error or 'NTP 不可用'}）"
        return (
            f"{self.source} 偏移 {self.offset:+.3f}s"
            f"（往返 {self.delay * 1000:.0f}ms，第 {self.rounds} 次校时）"
        )


def ladder_interval(remaining: float) -> float:
    """开售前刷新间隔（秒）：1h 内 10min、10min 内 1min、1min 内 10s、10s 内 1s。"""
    for above, step in LADDER:
        if remaining >= above:
            return float(step)
    return 1.0


def ladder_label(step: float) -> str:
    """把刷新间隔讲成人话，方便写进日志。"""
    if step >= 60:
        return f"每 {int(step // 60)} 分钟"
    return f"每 {int(step)} 秒"


def format_remaining(seconds: float) -> str:
    """剩余时长 → 1天02:03:04 / 02:03:04，日志里一眼能读。"""
    total = max(0, int(seconds))
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days}天{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"
