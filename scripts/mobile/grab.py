# -*- coding: utf-8 -*-
"""大麦半自动抢票主流程（真机通用）。

设计原则（重要）：
  1. 半自动 —— 你手动把 App 停在演出详情页，脚本只负责开售瞬间的连点。
  2. 不绕验证 —— 检测到滑块/点选验证码立即停下，等人工处理。
  3. 不自动付款 —— 停在支付页，钱由你自己确认。
  4. 不注入不改包 —— 只通过 ADB 读界面、点坐标。

本文件移植自 Gitee henryyyu/damai-ticket-helper，为接入 Web 控制台做了三点改造：
  - 可注入 log_cb / phase_cb：日志与阶段实时回传给 web_server
  - 可注入 stop_event：网页「停止」在等待与轮询中立即生效
  - 去掉交互式 input()：参数由调用方传入（保留 CLI 便于单独调试）

用法（单独调试）：
    py -m scripts.mobile.grab --dry          # 只识别不点击
    py -m scripts.mobile.grab --now          # 立即开始
    py -m scripts.mobile.grab --at "12:20:00"
"""

import argparse
import datetime as dt
import json
import os
import random
import re
import sys
import threading
import time

try:  # 包内导入（python -m scripts.mobile.grab 或 Web 后端调用）
    from .adbkit import Adb, AdbError
    from .ui import Ui
    from .vision import Vision
    from ..time_sync import Clock, ladder_interval, ladder_label, format_remaining
except ImportError:  # 直接运行文件时兜底
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    from scripts.mobile.adbkit import Adb, AdbError
    from scripts.mobile.ui import Ui
    from scripts.mobile.vision import Vision
    from scripts.time_sync import Clock, ladder_interval, ladder_label, format_remaining


def load_config(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------- 场次 / 票档文本归一化（优先级匹配与页面扫描共用） ----------------
_FULL_DATE_RE = re.compile(r"(20\d{2})\s*[.\-/年]\s*(\d{1,2})\s*[.\-/月]\s*(\d{1,2})\s*日?")
_SHORT_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[.\-/月]\s*(\d{1,2})\s*日?(?!\d)")
_CLOCK_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[:：]\s*(\d{2})(?!\d)")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
SOLDOUT_WORDS = ("缺货", "售罄", "无票", "已结束", "不可售")

# 页面状态判定规则：顺序即优先级（限购 > 缺观演人 > 缺地址 > 售罄 > 排队）
# 注意：不能只写「限购」，因为票档页正常会显示「每笔订单限购8张」
PAGE_RULES = (
    ("limit", ("超出限购", "超过限购", "购买上限", "已达上限", "限购数量不足", "超过最大购买", "超过可购")),
    ("attendee", ("请选择观演人", "选择实名观演人", "请添加观演人")),
    ("address", ("请选择收货地址", "请添加收货地址", "收货地址")),
    ("soldout", ("已售罄", "售完", "缺货", "暂无余票", "已抢光")),
    ("queue", ("排队", "前方拥挤", "人数过多", "正在努力", "请稍候")),
)

PAGE_HINTS = {
    "soldout": "当前票档暂无余票，继续等回流票…",
    "queue": "正在排队（前方拥挤），保持网络畅通，别切后台…",
    "attendee": "这单需要先选观演人：请在手机上预选好观演人，或在设置里填观演人优先级",
    "address": "这单需要收货地址：请先在手机大麦里添加并设为默认地址",
    "limit": "页面提示限购：继续点也没用，已停下",
}


def classify_blob(blob: str) -> str:
    """按界面文案判断当前处于什么状态；空串表示看起来正常。"""
    if not blob:
        return ""
    for kind, words in PAGE_RULES:
        if any(w in blob for w in words):
            return kind
    return ""


def page_evidence(blob: str) -> dict:
    """每类规则分别命中了哪些词，用于真机校准词表。"""
    return {kind: [w for w in words if w in blob] for kind, words in PAGE_RULES}

_SALE_YMD = re.compile(r"(20\d{2})\s*[.\-/年]\s*(\d{1,2})\s*[.\-/月]\s*(\d{1,2})\s*日?\s*(\d{1,2}):(\d{2})")
_SALE_MD = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*(\d{1,2}):(\d{2})")
_SALE_DELTA = re.compile(r"(?:(\d+)\s*天)?\s*(?:(\d+)\s*小时)?\s*(\d{1,2}):(\d{2}):(\d{2})")


def parse_sale_time_text(text, now=None):
    """从详情页文案读出开售时刻，支持三种常见写法：

    - ``2026-12-31 20:00`` / ``2026.12.31 20:00`` / ``2026年12月31日 20:00``
    - ``12月31日 20:00 开抢``（省略年份）
    - ``距开抢 1天 02:31:10`` / ``距开售 12:03:04``（倒计时）
    """
    if not text:
        return None
    raw = text.replace("\u3000", " ").strip()
    now = now or dt.datetime.now()

    m = _SALE_YMD.search(raw)
    if m:
        year, month, day, hour, minute = (int(x) for x in m.groups())
        try:
            return dt.datetime(year, month, day, hour, minute)
        except ValueError:
            return None

    m = _SALE_MD.search(raw)
    if m:
        month, day, hour, minute = (int(x) for x in m.groups())
        try:
            target = dt.datetime(now.year, month, day, hour, minute)
        except ValueError:
            return None
        if target < now - dt.timedelta(days=1):
            target = target.replace(year=now.year + 1)
        return target

    if re.search(r"距|倒计时|开抢|开售", raw):
        m = _SALE_DELTA.search(raw)
        if m:
            days = int(m.group(1) or 0)
            hours = int(m.group(2) or 0)
            hour, minute, second = int(m.group(3)), int(m.group(4)), int(m.group(5))
            return now + dt.timedelta(days=days, hours=hours + hour, minutes=minute, seconds=second)
    return None


def date_parts(text):
    """抽 (年, 月, 日)；只有月日时年为 None，抽不到返回 None。"""
    text = text or ""
    m = _FULL_DATE_RE.search(text)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    m = _SHORT_DATE_RE.search(text)
    if m:
        return None, int(m.group(1)), int(m.group(2))
    return None


def time_parts(text):
    m = _CLOCK_RE.search(text or "")
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    return (hour, minute) if hour <= 23 and minute <= 59 else None


def normalize_date(text, today=None):
    """归一化成 YYYY-MM-DD；只有月日时按当前年份补全，明显已过去的月份顺延到明年。"""
    parts = date_parts(text)
    if not parts:
        return ""
    year, month, day = parts
    if year is not None:
        try:
            return dt.date(year, month, day).strftime("%Y-%m-%d")
        except ValueError:
            return ""
    base = today or dt.date.today()
    try:
        guess = dt.date(base.year, month, day)
        if (guess - base).days < -30:
            guess = dt.date(base.year + 1, month, day)
    except ValueError:
        return ""
    return guess.strftime("%Y-%m-%d")


def normalize_time(text):
    parts = time_parts(text)
    return f"{parts[0]:02d}:{parts[1]:02d}" if parts else ""


def extract_price(text):
    """从票档文本里抽价格（「A类 380」「¥1,280」）；抽不到返回 None。"""
    cleaned = re.sub(r"[,，\s¥￥]", "", text or "")
    m = _NUMBER_RE.search(cleaned)
    if not m:
        return None
    value = float(m.group())
    return int(value) if value == int(value) else value


_SLOT_RE = re.compile(r"^第\s*(\d+)\s*[档场个]?$")

# 卡片里会混进按钮文案（预售显示「已预约/可预约」、售罄显示「缺货登记」），
# 这些词只说明这档能不能点，不是票档信息
CARD_ACTION_WORDS = (
    "可预约",
    "已预约",
    "立即预约",
    "去预约",
    "预约抢票",
    "预售",
    "预约",
    "立即购买",
    "立即购票",
    "立即抢购",
    "立即预订",
    "特惠购买",
    "特惠选座",
    "去选座",
    "一键下单",
    "立即提交",
    "提交订单",
    "确认订单",
    "缺货登记",
    "缺货",
    "已售罄",
    "售罄",
    "暂无余票",
    "有票",
)
CARD_TAG_WORDS = ("可预约", "预售", "缺货登记", "缺货", "售罄", "有票", "无票", "已结束")


def clean_card_text(text):
    """去掉卡片里的按钮文案，只留下场次/票档本身的信息。"""
    out = str(text or "")
    for word in CARD_ACTION_WORDS:
        out = out.replace(word, " ")
    return " ".join(out.split())


def parse_slot(keyword):
    """「第3档 / 第2场」这种按位置指定的优先级；不是这种写法返回 None。

    预约页的日期和价格是 App 自绘的图片，读不到文字，只能按屏幕顺序记「第N档」。
    """
    m = _SLOT_RE.match(str(keyword or "").strip())
    return int(m.group(1)) if m else None


def session_matches(keyword, text):
    """场次关键字匹配：日期/时间归一化后比较，纯文字关键字退回包含匹配。"""
    kw = (keyword or "").strip()
    if not kw:
        return False
    k_date, k_time = date_parts(kw), time_parts(kw)
    if k_date is None and k_time is None:
        return kw.lower() in (text or "").lower()
    c_date, c_time = date_parts(text), time_parts(text)
    if k_date:
        if c_date is None:
            return False
        k_year, k_month, k_day = k_date
        c_year, c_month, c_day = c_date
        if (k_month, k_day) != (c_month, c_day):
            return False
        if k_year is not None and c_year is not None and k_year != c_year:
            return False
    if k_time and c_time != k_time:
        return False
    return True


def tier_matches(keyword, text):
    """票档关键字匹配：纯数字按价格相等，否则按文本包含。"""
    kw = (keyword or "").strip()
    if not kw:
        return False
    try:
        want = float(kw)
    except ValueError:
        return kw.lower() in (text or "").lower()
    price = extract_price(text)
    return price is not None and abs(float(price) - want) < 0.01


class Grabber:
    PHASE_NAMES = {
        0: "详情页/待开售",
        1: "选票档",
        2: "选数量",
        3: "选观演人",
        4: "提交订单",
        5: "待支付",
    }

    def __init__(self, cfg, adb, ui, dry=False, log_cb=None, phase_cb=None, stop_event=None,
                 log_dir=None, clock=None, meta_cb=None):
        self.cfg = cfg
        self.adb = adb
        self.ui = ui
        self.dry = dry
        self._meta_cb = meta_cb
        self.clock = clock or Clock(
            servers=cfg.get("ntp_servers"),
            enable=bool(cfg.get("ntp_enable", True)),
        )
        self._next_sync_at = 0.0
        self.phase = 0
        self.attempt = 0
        self.t0 = None
        self.last_note = ""
        self.buy_point = None
        self.sale_at = None
        self.order_tier_done = False
        self.submitted = False
        self._submit_tries = 0        # 订单页点了多少次「提交」还没离开
        self.t_sale = None            # 实际出手时刻，用来算各阶段耗时
        self.halt_reason = None       # 需要人工介入的原因（非验证码类）
        self.last_dialog = ""         # 最近一次读到的弹窗/提示文案
        self.noted_no_submit = False
        self.last_activity = None
        self.learned = {}
        self.learn_mode = False
        self.rec = None
        self.rec_remote = "/data/local/tmp/damai_run.mp4"
        self.shots = []
        self.dry_hits = 0  # dry-run 下命中的目标元素数，用于「只识别」模式判定
        # 优先级降级：selected_* 记录最终点中的候选，_failed 记录点了没反应的候选
        self.selected_session = None
        self.selected_tier = None
        self._failed = {"session": set(), "tier": set()}
        self._last_sku_pick = None
        self._no_priority_hits = 0
        self._last_next_in = -1
        # Web 控制台注入点
        self._log_cb = log_cb
        self._phase_cb = phase_cb
        self._stop = stop_event or threading.Event()
        self.stop_requested = False
        base = os.path.dirname(os.path.abspath(__file__))
        self.log_dir = log_dir or os.path.join(base, cfg.get("log_dir", "logs"))
        os.makedirs(self.log_dir, exist_ok=True)
        self.log_file = os.path.join(self.log_dir, f"run_{time.strftime('%Y%m%d_%H%M%S')}.log")
        self.vision = None
        if cfg.get("vision", {}).get("enabled", True):
            try:
                self.vision = Vision(adb, self.log_dir)
            except Exception as exc:  # noqa: BLE001 - 缺 numpy/Pillow 时降级
                self.log(f"⚠ 图像通道不可用，降级为界面树识别：{exc}")

    # ---------------- 基础工具 ----------------
    @staticmethod
    def _level_of(msg):
        if "★" in msg or "成功" in msg:
            return "SUCCESS"
        if "⚠" in msg or "失败" in msg or "退回" in msg:
            return "WARNING"
        if msg.startswith("=="):
            return "SYSTEM"
        return "INFO"

    def log(self, msg):
        extra = f" +{time.time() - self.t0:5.2f}s" if self.t0 else ""
        line = f"[{time.strftime('%H:%M:%S')}]{extra} {msg}"
        print(line, flush=True)
        try:
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
        if self._log_cb:
            try:
                self._log_cb(self._level_of(msg), msg)
            except Exception:  # noqa: BLE001 - 回调异常不能影响抢票主流程
                pass

    # ---------------- 停止控制 ----------------
    def stopped(self):
        if self._stop.is_set():
            self.stop_requested = True
        return self.stop_requested

    def sleep(self, seconds):
        """可被 stop_event 打断的 sleep。"""
        end = time.time() + max(0.0, seconds)
        while time.time() < end:
            if self.stopped():
                return False
            time.sleep(min(0.05, max(0.0, end - time.time())))
        return not self.stopped()

    # ---------------- 实战监控：截图 / 录屏 / 复盘 ----------------
    def shot(self, tag):
        try:
            path = os.path.join(self.log_dir, f"{time.strftime('%H%M%S')}_{tag}.png")
            path = self.adb.screenshot(path)
            self.shots.append(path)
            return path
        except AdbError:
            return None

    def start_record(self, seconds=180):
        """后台录屏，实战全程留证（Android 单次上限 180 秒）。"""
        import subprocess

        cmd = [
            self.adb.adb_path,
            "-s", self.adb.serial,
            "shell",
            f"screenrecord --time-limit {int(seconds)} --bit-rate 4000000 {self.rec_remote}",
        ]
        try:
            self.rec = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.log(f"已开始录屏（上限 {seconds}s）")
        except OSError as e:
            self.log(f"录屏启动失败：{e}")

    def stop_record(self):
        import subprocess

        if not self.rec:
            return
        for cmd in ("pkill -2 screenrecord", "pkill -f screenrecord", "killall screenrecord"):
            try:
                self.adb.shell(cmd)
                break
            except AdbError:
                continue
        try:
            self.rec.wait(timeout=6)
        except Exception:
            try:
                self.rec.terminate()
            except Exception:
                pass
        time.sleep(3.0)  # 等设备把 mp4 的索引写完整
        local = os.path.join(self.log_dir, f"run_{time.strftime('%Y%m%d_%H%M%S')}.mp4")
        for _ in range(2):
            try:
                r = subprocess.run(
                    [self.adb.adb_path, "-s", self.adb.serial, "pull", self.rec_remote, local],
                    capture_output=True, timeout=90,
                )
                if r.returncode == 0 and os.path.exists(local) and os.path.getsize(local) > 2000:
                    self.log(f"录屏已保存：{local}（{os.path.getsize(local) // 1024} KB）")
                    self.rec = None
                    return
            except Exception as e:
                self.log(f"录屏拉取失败：{e}")
            time.sleep(2.0)
        self.log("录屏未取回（部分机型限制 screenrecord），本次以日志+截图为准")
        self.rec = None

    def summary(self, code):
        """结束时输出一份可复盘的执行摘要。"""
        elapsed = time.time() - self.t0 if self.t0 else 0
        result = {
            0: "已到支付页，等你付款",
            1: "轮询耗尽，未成功",
            2: "遇到验证码，需人工处理",
            5: "停在订单页没进支付（页面有提示，见日志），已停手避免触发风控",
            130: "手动中断",
        }.get(code, f"退出码 {code}")
        self.log("=" * 46)
        self.log(f"执行结束：{result}")
        self.log(f"总耗时：{elapsed:.2f}s  轮询次数：{self.attempt}  最终阶段：{self.PHASE_NAMES.get(self.phase, '-')}")
        self.log(f"日志：{self.log_file}")
        if self.shots:
            self.log(f"关键截图 {len(self.shots)} 张：{os.path.dirname(self.shots[0])}")
        self.log("=" * 46)

    @staticmethod
    def pause(base=0.12):
        time.sleep(base + random.random() * 0.08)

    def tap_node(self, node, tag=""):
        if self.dry:
            return False
        x, y = node.center
        j = self.cfg.get("click_jitter", 0)
        if j:
            x += random.randint(-j, j)
            y += random.randint(-j, j)
        self.adb.tap(x, y)
        if tag:
            self.learned[tag] = [node.center[0], node.center[1]]
        return True

    # ---------------- 坐标缓存 ----------------
    @property
    def coords_path(self):
        return os.path.join(self.log_dir, "coords.json")

    def save_coords(self):
        if not self.learned:
            return
        w, h = self.adb.screen_size()
        data = {}
        if os.path.exists(self.coords_path):
            try:
                with open(self.coords_path, "r", encoding="utf-8") as f:
                    old = json.load(f)
                if old.get("size") == [w, h]:
                    data = old
            except (OSError, ValueError):
                data = {}
        data.update(self.learned)
        data["size"] = [w, h]
        data["package"] = self.cfg["package"]
        with open(self.coords_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        self.log(f"已缓存点击坐标（累计 {len(data) - 2} 个）→ {self.coords_path}")

    def load_coords(self):
        if not os.path.exists(self.coords_path):
            return None
        try:
            with open(self.coords_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return None
        w, h = self.adb.screen_size()
        if data.get("size") != [w, h]:
            self.log("缓存的坐标系与当前分辨率不符，忽略（请重新 --learn）")
            return None
        return data

    def wait_activity(self, target, timeout=1.5, tick=0.1):
        """轮询当前 Activity，比抓整棵界面树快一个数量级。"""
        end = time.time() + timeout
        while time.time() < end:
            if self.stopped():
                return False
            if self.activity() == target:
                return True
            time.sleep(tick)
        return False

    def wait_leave(self, page, timeout=2.5, tick=0.12):
        """只要离开了指定页面就算跳转成功（比精确匹配目标页更鲁棒）。"""
        end = time.time() + timeout
        while time.time() < end:
            if self.stopped():
                return False
            if self.activity() != page:
                return True
            time.sleep(tick)
        return False

    # ---------------- 拥挤弹窗 ----------------
    def clear_crowd_dialog(self, deep=True):
        """处理「前方拥挤，请稍后再试」这类居中弹窗。

        deep=True 会先抓一次界面找关闭按钮；deep=False 只用当前已抓到的界面 + 视觉兜底。
        """
        if self.dry:
            return False
        if deep:
            try:
                self.ui.refresh()
            except AdbError:
                self.ui.nodes = []
        label, _ = self.ui.locate(None, self.cfg.get("crowd_texts"))
        if label:
            for t in self.cfg.get("crowd_close_texts", []):
                n = self.ui.find(text=t) or self.ui.find(contains=t)
                if n:
                    self.adb.tap(*n.center)
                    self.log(f"检测到「{label}」，点击「{t}」关闭")
                    time.sleep(0.25)
                    return True
            self.log(f"检测到「{label}」，但没找到关闭按钮")
        if not deep or not self.vision:
            return False
        info = self.vision.modal_dialog()
        if not info:
            return False
        self.log("图像识别到居中弹窗，点击其底部按钮关闭")
        self.adb.tap(*info["close"])
        time.sleep(0.3)
        return True

    def hit(self, rids=None, texts=None, tag="", note=""):
        """按 id 优先、文字兜底定位并点击。返回是否真的点了。"""
        label, node = self.ui.locate(rids, texts)
        if not node:
            return False
        if label in self.cfg.get("ignore_texts", []):
            return False
        if self.dry:
            if label != self.last_note:
                self.last_note = label
                self.log(f"[dry] 命中「{label}」@ {node.center} {note}")
                self.dry_hits += 1
            return False
        self.tap_node(node, tag)
        self.log(f"点击「{label}」@ {node.center} {note}")
        return True

    def hit_orange(self, note=""):
        """图像通道兜底：底部主按钮是自绘 View，界面树里没有，只能认颜色。"""
        if not self.vision:
            return False
        cfg = self.cfg.get("vision", {})
        try:
            info = self.vision.find_main_button(
                top_ratio=cfg.get("top_ratio", 0.62),
                left_ratio=cfg.get("left_ratio", 0.30),
            )
        except (AdbError, RuntimeError) as e:
            self.log(f"图像识别失败：{str(e).splitlines()[0]}")
            return False
        if not info or info.get("x") is None or info["ratio"] < cfg.get("min_ratio", 0.03):
            return False
        if self.dry:
            self.log(f"[dry] 图像命中橙色主按钮 ({info['x']},{info['y']}) 占比 {info['ratio']:.2f} {note}")
            self.dry_hits += 1
            return False
        self.adb.tap(info["x"], info["y"])
        self.learned["buy"] = [info["x"], info["y"]]
        self.log(f"图像通道点击橙色按钮 ({info['x']},{info['y']}) 占比 {info['ratio']:.2f} {note}")
        return True

    def meta(self, **extra):
        """把阶段/倒计时等轻量信息推给网页（用于大号倒计时，不写日志）。"""
        if not self._meta_cb:
            return
        try:
            self._meta_cb(**extra)
        except Exception:  # noqa: BLE001 - 回调异常不能影响抢票
            pass

    def set_phase(self, phase, note=""):
        if phase != self.phase:
            self.phase = phase
            self.log(f"== 进入 {self.PHASE_NAMES.get(phase, phase)} {note}")
            self.meta(stage=self.PHASE_NAMES.get(phase, str(phase)), phase=phase)
            if self._phase_cb:
                try:
                    self._phase_cb(phase, self.PHASE_NAMES.get(phase, str(phase)))
                except Exception:  # noqa: BLE001
                    pass
            if phase in (1, 3, 5):
                self.shot(f"phase{phase}")

    # ---------------- 状态判断 ----------------
    def dialog_hint(self):
        """读当前页面上弹窗/提示里的文字，用来说明「为什么提交不成功」。

        真机实测：点「立即提交」后若条件没满足，页面会弹一个确认框或提示条，
        之前只记「关闭弹窗」不记内容，事后完全不知道为什么没进去。
        """
        bad_words = ("请选择", "请添加", "已售罄", "库存", "限购", "超出", "失败", "繁忙", "人数", "不足", "不支持")
        texts = []
        for node in self.ui.nodes:
            text = (node.text or "").strip()
            if not text:
                continue
            rid = (node.rid or "").lower()
            if any(k in rid for k in ("dialog", "toast", "tip")) or any(w in text for w in bad_words):
                texts.append(text)
        out = []
        for text in texts:
            if text not in out:
                out.append(text)
        return " / ".join(out[:3])

    def dismiss_dialog(self):
        """详情页会弹「温馨提示」等弹窗，不关掉碰不到购买按钮。"""
        label, node = self.ui.locate(
            self.cfg.get("dialog_close_rids"), self.cfg.get("dialog_close_texts")
        )
        if not node:
            return False
        if self.dry:
            self.log(f"[dry] 检测到弹窗，需点击「{label}」")
            return True
        hint = self.dialog_hint()
        self.tap_node(node)
        if hint:
            self.last_dialog = hint
            self.log(f"关闭弹窗「{label}」· 内容：{hint}")
        else:
            self.log(f"关闭弹窗「{label}」")
        time.sleep(0.3)
        return True

    def countdown_text(self):
        """未开售时详情页底部是倒计时，返回倒计时说明文字。"""
        label, _ = self.ui.find_by_rids(self.cfg.get("countdown_rids"))
        if label:
            node = self.ui.find(rid="id_project_count_sell_time")
            return node.text if node and node.text else "倒计时"
        return None

    def sold_out(self):
        for t in self.cfg.get("sold_out_texts", []):
            if self.ui.find(text=t) or self.ui.find(contains=t):
                return t
        return None

    def check_pay(self):
        label, _ = self.ui.locate(None, self.cfg.get("pay_texts"))
        focus = self.adb.current_focus()
        if label:
            self.log(f"★ 已到支付页（「{label}」），脚本停止，请手动付款")
        elif "alipay" in focus.lower() or "cashier" in focus.lower():
            self.log(f"★ 已跳转支付应用，请手动付款：{focus}")
        else:
            return False
        self.shot("PAY")
        self.beep()
        return True

    def check_captcha(self):
        label, _ = self.ui.locate(None, self.cfg.get("captcha_texts"))
        if not label:
            return False
        self.log(f"⚠ 出现验证（「{label}」）。按约定不绕过验证，请手动完成后重跑")
        self.shot("CAPTCHA")
        self.beep()
        return True

    @staticmethod
    def beep():
        for _ in range(3):
            sys.stdout.write("\a")
            sys.stdout.flush()
            time.sleep(0.2)

    # ---------------- 当前页面判定 ----------------
    ACTIVITIES = (
        ("ProjectDetailActivity", "detail"),
        ("NcovSkuActivity", "sku"),
        ("DmOrderActivity", "order"),
        ("TSeatActivity", "seat"),
        ("UserLoginActivity", "login"),
        ("cashier", "pay"),
    )

    def activity(self):
        focus = self.adb.current_focus()
        for key, name in self.ACTIVITIES:
            if key in focus:
                return name
        if "alipay" in focus.lower():
            return "pay"
        return "other"

    # ---------------- 各阶段动作（按 Activity 驱动，比猜界面状态可靠） ----------------
    def parse_countdown(self):
        """从「12月22日13:00开抢」「距开抢 1天 02:31:10」这类文案读出开售时刻，省得手填 sale_time。"""
        texts = []
        node = self.ui.find(rid="id_project_count_sell_time")
        if node and node.text:
            texts.append(node.text)
        _, cd_node = self.ui.find_by_rids(self.cfg.get("countdown_rids"))
        if cd_node and cd_node.text:
            texts.append(cd_node.text)
        for n in self.ui.nodes:
            t = (n.text or "").strip()
            if t and ("开抢" in t or "开售" in t or "倒计时" in t or "距开" in t):
                texts.append(t)
        for t in dict.fromkeys(texts):
            parsed = parse_sale_time_text(t)
            if parsed:
                self.log(f"倒计时文案「{t}」→ 开售 {parsed:%Y-%m-%d %H:%M:%S}")
                return parsed
        if texts:
            self.log(f"⚠ 识别到倒计时文案但无法解析：{texts[0][:40]}")
        return None

    def step(self):
        act = self.activity()
        # 阶段与 Web 进度联动（set_phase 只在变化时触发一次）
        phase_map = {"detail": 0, "sku": 1, "order": 3, "pay": 5, "seat": 1}
        if act in phase_map:
            self.set_phase(phase_map[act])
        if act == "detail":
            return self.step_detail()
        if act == "sku":
            return self.step_sku()
        if act == "order":
            return self.step_order()
        if act == "login":
            self.log("⚠ 需要登录，请手动登录后重跑")
            self.beep()
            return False
        if act == "seat":
            if self.attempt % 30 == 1:
                self.log("已进入座位图（TSeatActivity）。座位图无法自动选，请手动选座或改用可一键下单的场次")
            return False
        if act == "other":
            if self.attempt % 30 == 1:
                focus = self.adb.current_focus()
                self.log("当前不在演出详情页，请退出到目标演出详情页再运行")
                self.log(f"  当前页面：{focus.strip().splitlines()[0] if focus.strip() else '未知'}")
            return False
        return False

    def _sale_reached(self) -> bool:
        """是否已到可以出手的时刻（含 lead_ms 提前量）；没设置开售时间就当已到。"""
        if not self.sale_at:
            return True
        lead = max(0.0, float(self.cfg.get("lead_ms", 250)) / 1000.0)
        return self.now().timestamp() >= self.sale_at.timestamp() - lead

    def step_detail(self):
        cd = self.countdown_text()
        # 「已预约」和「立即购买」在同一个位置：开票前显示已预约，开票后同一坐标变成立即购买。
        # 所以只要到点，就算页面还挂着「xx开抢」的倒计时文案，也要点这个位置。
        if cd and not self._sale_reached():
            if self.attempt % 25 == 1:
                self.log(f"未开售（{cd}），到点直接点主按钮（已预约 / 立即购买 同一位置）…")
            return False
        if cd and self.attempt % 25 == 1:
            self.log(f"已过开售时刻但页面仍显示「{cd}」，直接点主按钮位置")

        if self.hit(self.cfg.get("buy_button_rids"), self.cfg.get("buy_button_texts"), "buy"):
            self._retap_if_stuck("购买按钮")
            self.log("已点购买，进入票档页")
            self.pause(0.3)
            return True
        # 文案没变（仍是「已预约」）也要能点：用预热时记住的坐标
        if self.buy_point and self.cfg.get("fast_tap", True):
            if self.dry:
                if self.attempt % 25 == 1:
                    self.log(f"[dry] 主按钮位置 {self.buy_point}（已预约 / 立即购买 同一位置），演练不点击")
                return False
            self.adb.tap(*self.buy_point)
            self.log(f"已点主按钮位置 {self.buy_point}（已预约 / 立即购买 同一位置）")
            self._retap_if_stuck("主按钮位置")
            self.pause(0.3)
            return True
        if self.hit_orange("（详情页主按钮）"):
            self._retap_if_stuck("橙色主按钮")
            self.log("已点购买，进入票档页")
            self.pause(0.3)
            return True
        out = self.sold_out()
        if out and self.attempt % 25 == 1:
            self.log(f"当前「{out}」，继续轮询回流票…")
        return False

    def _retap_if_stuck(self, tag=""):
        """首次点击可能被系统吞掉：250ms 后页面还没变就补点一次。"""
        if self.dry:
            return False
        self.pause(0.25)
        try:
            if self.activity() != "detail":
                return False
        except AdbError:
            return False
        if self.hit(self.cfg.get("buy_button_rids"), self.cfg.get("buy_button_texts"), "buy-retry"):
            self.log(f"[补点] 首次点击{tag}后页面没变，已补点一次")
            return True
        if self.hit_orange("（补点）"):
            self.log(f"[补点] 首次点击{tag}后页面没变，已补点橙色主按钮")
            return True
        return False

    def classify_page(self):
        """识别「售罄 / 排队 / 限购 / 缺观演人 / 缺地址」这类状态，给出人话提示。

        返回 'limit' 表示继续点也没意义，调用方应停下。
        """
        blob = " ".join((n.text or "") for n in self.ui.nodes if n.text)
        return classify_blob(blob)

    PAGE_HINTS = PAGE_HINTS

    def _cards_below(self, anchor_rid, min_h=100, max_h=230):
        """取某个标题下方排列的卡片（场次/票档都是这种等高可点击容器）。"""
        anchor = self.ui.find(rid=anchor_rid)
        if not anchor:
            return []
        cards = [
            n
            for n in self.ui.nodes
            if n.clickable
            and n.bounds[1] >= anchor.bounds[3]
            and min_h <= (n.bounds[3] - n.bounds[1]) <= max_h
        ]
        return sorted(cards, key=lambda n: (n.bounds[1], n.bounds[0]))

    def tier_selected(self):
        """底部价格不是 0，说明票档已选（含提前预选的情况）。

        注意要用后缀精确匹配：tv_price 会被 tv_price_name（「票档」标题）包含命中。
        """
        for n in self.ui.nodes:
            if n.rid.endswith("/tv_price"):
                return (n.text or "").strip() not in ("", "0")
        return False

    # ---------------- 优先级挑选 / 降级 ----------------
    def _card_text(self, node):
        """卡片文本：可点击容器自身常常没有文字，需要拼上卡片范围内的子文本。"""
        parts = [node.text or node.desc]
        x1, y1, x2, y2 = node.bounds
        for n in self.ui.nodes:
            if n is node or not n.text:
                continue
            if n.bounds[0] >= x1 and n.bounds[2] <= x2 and n.bounds[1] >= y1 and n.bounds[3] <= y2:
                parts.append(n.text)
        return " ".join(dict.fromkeys(p for p in parts if p))

    def sku_cards(self, kind):
        """票档页的场次 / 票档卡片，顺序即「第N场 / 第N档」的编号（扫描与抢票共用）。

        - 去掉被卡片包住的按钮（「已预约」「缺货登记」），只留卡片本身；
        - 场次只取票档标题以上的，票档不把底部按钮栏算进来；
        - 读不到价格/日期的窄条视为按钮丢掉。
        """
        anchor = "tv_perform_name" if kind == "session" else "tv_price_name"
        raw_cards = self._cards_below(anchor)
        cards = []
        for i, node in enumerate(raw_cards):
            x1, y1, x2, y2 = node.bounds
            area = max(1, (x2 - x1) * (y2 - y1))
            nested = False
            for j, other in enumerate(raw_cards):
                if i == j:
                    continue
                ox1, oy1, ox2, oy2 = other.bounds
                if ox1 <= x1 and oy1 <= y1 and ox2 >= x2 and oy2 >= y2:
                    if (ox2 - ox1) * (oy2 - oy1) > area:
                        nested = True
                        break
            if not nested:
                cards.append(node)
        if kind == "session":
            tier_anchor = self.ui.find(rid="tv_price_name")
            if tier_anchor:
                cards = [c for c in cards if c.bounds[1] < tier_anchor.bounds[1]]
        bottom = self.ui.find(rid="bottom_layout")
        if bottom:
            cards = [c for c in cards if c.bounds[1] < bottom.bounds[1]]
        max_w = max((c.bounds[2] - c.bounds[0] for c in cards), default=0)
        out = []
        for node in cards:
            raw = self._card_text(node)
            text = clean_card_text(raw)
            price = extract_price(text)
            date, clock = normalize_date(text), normalize_time(text)
            weak = price is None if kind == "tier" else not (date or clock)
            if weak and max_w and (node.bounds[2] - node.bounds[0]) < max_w * 0.5:
                continue
            out.append(
                {
                    "node": node,
                    "text": text,
                    "price": price,
                    "date": date,
                    "time": clock,
                    "sold_out": any(w in raw for w in SOLDOUT_WORDS),
                    "tag": next((w for w in CARD_TAG_WORDS if w in raw), ""),
                    "pos": len(out) + 1,
                }
            )
        return out

    def _priority_list(self, key):
        return [str(x).strip() for x in (self.cfg.get(key) or []) if str(x).strip()]

    def _check_stale_pick(self, kind):
        """同一阶段里候选点击 1.2s 后仍未离开，判定该候选不可用并降级。"""
        pick = self._last_sku_pick
        if not pick:
            return False
        p_kind, p_kw, p_ts = pick
        if p_kind != kind:
            # 已经换阶段，说明上次点击生效了
            self._last_sku_pick = None
            return False
        if time.time() - p_ts < 1.2:
            return False
        self._last_sku_pick = None
        if p_kw in self._failed[kind]:
            return False
        self._failed[kind].add(p_kw)
        self.log(f"⚠ 候选「{p_kw}」点击后页面未推进，标记失败并降级到下一个")
        return True

    def _pick_priority(self, kind, cards):
        """按优先级列表挑「页面上存在且未标记失败」的第一个候选并点击。

        cards 是 sku_cards() 的结果；「第N档 / 第N场」按屏幕顺序命中第 N 张卡片。
        """
        label_name = "场次" if kind == "session" else "票档"
        matcher = session_matches if kind == "session" else tier_matches
        for kw in self._priority_list(f"{kind}_priority"):
            if kw in self._failed[kind]:
                continue
            slot = parse_slot(kw)
            picked = None
            if slot is not None:
                if 1 <= slot <= len(cards):
                    picked = cards[slot - 1]
            else:
                for card in cards:
                    if card["text"] and matcher(kw, card["text"]):
                        picked = card
                        break
            if not picked:
                continue
            node = picked["node"]
            label = picked["text"] or f"第{picked['pos']}档"
            if self.dry:
                if self.last_note != f"{kind}:{kw}":
                    self.last_note = f"{kind}:{kw}"
                    self.log(f"[dry] 将按优先级选择{label_name}「{kw}」→ {label} @ {node.bounds}")
                    self.dry_hits += 1
                return False
            self.tap_node(node, kind)
            self._last_sku_pick = (kind, kw, time.time())
            if kind == "session":
                self.selected_session = kw
            else:
                self.selected_tier = kw
            self.log(f"[优先级] 选择{label_name}「{kw}」（命中「{label}」）@ {node.center}")
            return True
        return False

    def _note_no_priority(self, kind, total):
        """优先级一个都没命中时的提示（首次 + 每 25 次一条，避免刷屏）。"""
        self._no_priority_hits += 1
        if self._no_priority_hits != 1 and self._no_priority_hits % 25 != 0:
            return
        name = "场次" if kind == "session" else "票档"
        failed = "、".join(sorted(self._failed[kind])) or "无"
        self.log(f"⚠ 优先级里没有可用的{name}（页面候选 {total} 个，已失败：{failed}），继续轮询等回流")

    def step_sku(self):
        quick = self.cfg.get("quick_order_rids") or ["id_quick_seat_selection_bottom_left_action_tv"]

        # 票档页底部已有可点的「立即购买」：说明票档/座位已选好（预售场次叫「已预约」），
        # 直接点它，别在票档列表里绕圈
        buy_node = self.ui.find(rid="btn_buy_view")
        if buy_node is not None and self._sale_reached():
            if self.dry:
                self.log(f"[dry] 票档页已有购买按钮 @ {buy_node.center}，演练不点击")
                return False
            self.tap_node(buy_node, "buy_view")
            self.log("已点票档页「立即购买」（票档已提前选好）")
            self.pause(0.35)
            return True

        # 预选过票档：直接下单，省掉选场次/选票档两屏
        if self.tier_selected():
            # 预售/预约场次：票档和座位已提前选好，底部主按钮才是入口。
            # 开票前它写「已预约」，开票后同一位置变「立即购买」，所以两种文案都要认。
            if self._sale_reached() and self.hit(
                None,
                ["立即购买", "立即预约", "已预约", "确认预约", "提交订单", "去支付", "一键下单"],
                "bottom-primary",
            ):
                self.log("已点票档页底部主按钮（已预约 / 立即购买 同一位置）")
                self.pause(0.35)
                return True
            if self.hit(quick, ["一键下单"], "quick_order"):
                self.log("票档已预选，直接一键下单")
                self.pause(0.35)
                return True
            if self.hit(None, ["去选座", "特惠选座"], "seat"):
                return True
            return False

        # 上一次点击的候选若迟迟没推进，标记失败并在本轮降级
        stage = "tier" if self.ui.find(rid="tv_price_name") else "session"
        if self._check_stale_pick(stage) and stage == "tier":
            self.order_tier_done = False  # 票档没生效，退回重挑下一个

        # 票档列表还没展开 -> 先选场次
        if not self.ui.find(rid="tv_price_name"):
            sessions = self.sku_cards("session")
            if self._priority_list("session_priority"):
                if self._pick_priority("session", sessions):
                    self.pause(0.35)
                    return True
                self._note_no_priority("session", len(sessions))
                return False
            if self._first_available("session", sessions):
                return True
            return False

        # 票档
        if not self.cfg.get("skip_tier") and not self.order_tier_done:
            tiers = self.sku_cards("tier")
            if self._priority_list("tier_priority"):
                if self._pick_priority("tier", tiers):
                    self.order_tier_done = True
                    self.pause(0.3)
                    return True
                self._note_no_priority("tier", len(tiers))
                return False
            if self._first_available("tier", tiers):
                self.order_tier_done = True
                return True
            return False

        # 下单
        # 下单：票档页底部「立即购买」（预售场次开票前叫「已预约」）
        if self.hit(["btn_buy_view"], ["立即购买", "立即预订", "立即预约", "已预约", "确认"], "buy_view"):
            self.log("已点票档页「立即购买」")
            self.pause(0.35)
            return True
        if self.cfg.get("prefer_quick_order", True) and self.hit(quick, ["一键下单"], "quick_order"):
            self.log("已点一键下单")
            self.pause(0.35)
            return True
        if self.hit(None, ["去选座", "特惠选座"], "seat"):
            self.log("已点去选座（座位图需人工处理）")
            return True
        return False

    def _first_available(self, stage, cards):
        """未配置优先级时的默认策略：按页面顺序取第一个非售罄候选。"""
        for card in cards:
            node = card["node"]
            text = card["text"] or f"第{card['pos']}档"
            if card["sold_out"]:
                self.log(f"按页面顺序跳过售罄候选「{text}」")
                continue
            if self.dry:
                self.log(f"[dry] 将选「{text}」@ {node.bounds}")
                self.dry_hits += 1
                return False
            self.tap_node(node, stage)
            self.log(f"未配置优先级，按页面顺序选择「{text}」@ {node.center}")
            self.pause(0.3)
            return True
        self.log("⚠ 页面候选全部售罄/不可点，继续轮询等回流")
        return False

    def _pick_attendee(self, names):
        """按姓名勾选观演人：点该姓名同一行的 checkbox，找不到姓名就跳过。"""
        boxes = [n for n in self.ui.nodes if "checkbox" in (n.rid or "")]
        if not boxes:
            return False
        for name in names:
            target = None
            for n in self.ui.nodes:
                if name not in (n.text or "") and name not in (n.desc or ""):
                    continue
                row = [
                    b
                    for b in boxes
                    if abs(b.center[1] - n.center[1]) <= max(40, n.bounds[3] - n.bounds[1])
                ]
                if row:
                    target = sorted(row, key=lambda b: abs(b.center[0] - n.center[0]))[0]
                    break
            if target is None:
                continue
            if target.checked:
                self.log(f"观演人「{name}」已勾选，跳过")
                return True
            if self.dry:
                self.log(f"[dry] 将勾选观演人「{name}」@ {target.center}")
                self.dry_hits += 1
                return True
            self.tap_node(target, "checkbox")
            self.log(f"[优先级] 勾选观演人「{name}」@ {target.center}")
            self.pause(0.25)
            return True
        return False

    def step_order(self):
        # 已提前预选观演人时，系统会自动勾选，直接提交
        if not self.cfg.get("skip_attendee"):
            attendee_priority = self._priority_list("attendee_priority")
            if attendee_priority and self._pick_attendee(attendee_priority):
                return True
            cb = self.ui.find(rid="checkbox")
            if cb is not None and not cb.checked:
                if self.dry:
                    self.log(f"[dry] 将勾选观演人 @ {cb.center}")
                else:
                    self.tap_node(cb, "checkbox")
                    self.log(f"勾选观演人 @ {cb.center}")
                self.pause(0.25)
                return True

        # 无论是否自动提交，都记下提交按钮坐标供极速模式使用
        label, sub = self.ui.locate(None, self.cfg.get("submit_texts"))
        if sub is not None:
            self.learned["submit"] = [sub.center[0], sub.center[1]]

        if not self.cfg.get("auto_submit", True):
            if not self.noted_no_submit:
                self.noted_no_submit = True
                self.log("已到订单确认页。auto_submit=off，不自动提交，请你人工确认")
                self.beep()
            return False

        # 真机实测教训：连续猛点「立即提交」是触发滑块风控最直接的原因。
        # 次数和确认时长都可配置（设置 → 高级设置），默认最多 2 次。
        max_tries = max(1, int(self.cfg.get("submit_max_tries", 2) or 2))
        if self._submit_tries >= max_tries:
            self.halt_reason = f"连续提交 {self._submit_tries} 次仍未进入支付页" + (
                f"，页面提示：{self.last_dialog}" if self.last_dialog else ""
            )
            return False

        if self.hit(None, self.cfg.get("submit_texts"), "submit"):
            self._submit_tries += 1
            self.pause(0.5)
            # 用 dumpsys 快速判断是否真的离开订单页（dump 整个界面要 2~6s，太慢）
            verify = max(0.2, float(self.cfg.get("submit_verify_seconds", 1.2) or 1.2))
            deadline = time.time() + verify
            while time.time() < deadline:
                if self.activity() != "order":
                    self.log("★ 已提交订单，已离开订单页")
                    self.submitted = True
                    return True
                self.pause(0.15)
            hint = self.dialog_hint()
            if hint:
                self.last_dialog = hint
                self.log(f"[订单] 提交后页面提示：{hint}")
            self.log(f"提交后仍停在订单页（第 {self._submit_tries} 次），先看清提示再决定")
            return True
        return False

    # ---------------- 时间与分层等待 ----------------
    def now(self):
        """校准后的当前时间：NTP 已补偿本机时钟误差，避免用错系统时间。"""
        return self.clock.now_dt()

    def resync(self):
        """重新对时；失败时沿用上一次偏移，不中断流程。返回是否成功。"""
        if not getattr(self.clock, "enable", True):
            return False
        # 连不上 NTP 时不要每 10 秒重试一遍，否则会把倒计时拖慢
        if time.time() < self._next_sync_at:
            return False
        result = self.clock.sync(timeout=0.7, attempts=1)
        if result.get("ok"):
            self.log(f"[对时] {self.clock.summary()}")
            return True
        self._next_sync_at = time.time() + 60
        self.log(f"⚠ [对时] 校时失败，沿用上次偏移，60 秒后再试：{result.get('error')}")
        return False

    def _refresh_once(self, remaining, step):
        """按节拍刷新一次：剩余 1 分钟以上重新对时 + 确认页面，最后 10 秒只轻量校对。"""
        self.meta(stage="等待开售", remaining=round(max(0.0, remaining), 1), ladder=step)
        if remaining > 60:
            self.resync()

        if remaining > 10:
            try:
                self.ui.refresh()
                act = self.activity()
                name = {
                    "detail": "演出详情页",
                    "sku": "票档页",
                    "order": "订单页",
                    "pay": "支付页",
                    "login": "登录页",
                }.get(act, act)
                cd = self.countdown_text()
                note = f"页面 {name}" + (f"（{cd}）" if cd else "")
            except AdbError as exc:
                note = f"取界面失败：{str(exc).splitlines()[0]}"
            self.log(f"[刷新] 距开售 {format_remaining(remaining)} · {note} · 此后{ladder_label(step)}刷新一次")
            return

        # 最后 10 秒：每秒一行倒计时，不再抓整棵界面树，避免拖慢出手
        self.log(f"[倒计时] 距开售 {format_remaining(remaining)}（每秒刷新，准备出手）")

    def wait_ladder(self, at):
        """开售前分层等待：1h 外 10min、10min 外 1min、1min 外 10s、10s 内每秒刷新。

        返回 False 表示被网页「停止」打断。
        """
        lead = max(0.0, float(self.cfg.get("lead_ms", 250)) / 1000.0)
        target = at - dt.timedelta(seconds=lead)
        preheat_at = float(self.cfg.get("preheat_seconds", 30) or 0)
        preheated = False
        next_refresh = None

        while True:
            if self.stopped():
                return False
            remaining = (target - self.now()).total_seconds()
            if remaining <= 0:
                return True

            if not preheated and preheat_at and remaining <= preheat_at:
                preheated = True
                self.log(f"预热：距开售 {format_remaining(remaining)}，抓一次界面并记住购买按钮位置")
                try:
                    self.ui.refresh()
                    self.learn_buy_point()
                except AdbError as exc:
                    self.log(f"⚠ 预热抓界面失败：{str(exc).splitlines()[0]}")

            step = ladder_interval(remaining)
            if next_refresh is None or remaining <= next_refresh:
                self._refresh_once(remaining, step)
                next_refresh = max(remaining - step, 0.0)
                continue

            # 前端「下次刷新」擦新：只在整数秒变化时推一次，避免高频写状态
            left_to_refresh = int(round(max(0.0, remaining - next_refresh)))
            if left_to_refresh != self._last_next_in:
                self._last_next_in = left_to_refresh
                self.meta(stage="等待开售", next_in=left_to_refresh, ladder=step)

            # 睡到下一个刷新点；绝不越过开售时刻
            gap = max(0.02, min(remaining, remaining - next_refresh, 1.0))
            if not self.sleep(gap):
                return False

    def preheat(self):
        pkg = self.cfg["package"]
        self.adb.wake_up()
        focus = self.adb.current_focus()
        if pkg not in focus:
            self.log(f"当前焦点不在大麦（{focus}），正在拉起…")
            self.adb.app_start(pkg)
            self.sleep(3.0)
            focus = self.adb.current_focus()
        first = focus.strip().splitlines()[0] if focus.strip() else "未知"
        self.log(f"当前页面：{first}")

    def _button_shot(self):
        """截图看底栏主按钮：返回 vision 信息（x/y/ratio/gray），失败返回 None。

        认的位置由 buy_region_ratio 指定（真机售罄页实测的那一格），
        收窄视野后判灰/判橙都更稳。
        """
        if not self.vision:
            return None
        vision_cfg = self.cfg.get("vision", {})
        try:
            return self.vision.find_main_button(
                top_ratio=vision_cfg.get("top_ratio", 0.62),
                left_ratio=vision_cfg.get("left_ratio", 0.30),
                box_ratio=self.cfg.get("buy_region_ratio"),
            )
        except (AdbError, RuntimeError):
            return None

    def learn_buy_point(self):
        """开售前记下底部按钮中心，开售瞬间直接盲点，省掉每次抓界面的开销。"""
        if self.vision:
            info = self._button_shot()
            if info and info.get("x") is not None and info["ratio"] >= self.cfg.get("vision", {}).get("min_ratio", 0.03):
                self.buy_point = (info["x"], info["y"])
                self.log(f"图像定位购买按钮 {self.buy_point}（橙色占比 {info['ratio']:.2f}）")
                return
        label, node = self.ui.find_by_rids(self.cfg.get("countdown_rids"))
        if node:
            self.buy_point = node.center
            self.log(f"已记录购买按钮区域 {self.buy_point}（倒计时位）")
            return
        b, n = self.ui.locate(self.cfg.get("buy_button_rids"), self.cfg.get("buy_button_texts"))
        if n:
            self.buy_point = n.center
            self.log(f"已记录购买按钮位置 {self.buy_point}（「{b}」）")

    def buy_ready(self):
        """详情页主按钮是否已经可点：返回 (是否可点, 人话说明)。

        售罄时按钮是灰色的，文案可能是「已售罄/缺货」，也可能是自绘 View 读不到文字，
        所以先用文案判断，再退回图像看那个位置是否变成橙色。
        """
        for n in self.ui.nodes:
            t = (n.text or "").strip()
            if t and any(
                k in t for k in ("立即购票", "立即购买", "立即预订", "立即预约", "已预约", "立即抢购", "特惠购票")
            ):
                return True, f"文案「{t}」"
        if self.vision:
            info = self._button_shot()
            if info and info.get("ratio") is not None:
                floor = max(float(self.cfg.get("vision", {}).get("min_ratio", 0.03)), 0.06)
                if info["ratio"] >= floor and info.get("x") is not None:
                    self.buy_point = (info["x"], info["y"])
                    return True, f"主按钮变亮（橙色占比 {info['ratio']:.2f}）"
                return False, f"主按钮仍是灰色（橙色占比 {info['ratio']:.2f}）"
        out = self.sold_out()
        return (False, f"当前「{out}」") if out else (False, "按钮暂时不可点")

    # 真机参考（1080x2376，售罄演出的详情页）：
    #   底栏右侧灰色「售罄」按钮 x≈485~1044、y≈2196~2293，中心约 (765, 2244)；
    #   它就长在可售时「立即购票」的同一位置，且是自绘 View —— 界面树里没有任何节点，
    #   所以「售罄 / 可买」只能靠截图判色：灰色 vs 橙色占比。
    def monitor_loop(self) -> int:
        """监控回流票：盯着详情页主按钮，灰色变亮立刻出手，然后一路点到支付页。

        速度优先：有图像通道时每轮只做「截图看按钮颜色」，界面树（uiautomator dump
        在详情页常要好几秒）完全不抓，否则会拖慢出手。
        """
        interval = float(self.cfg.get("monitor_interval", 0.4))
        vision = self.vision
        if vision:
            interval = 0.0  # 截图本身就是节拍，不再额外等待
        floor = max(float(self.cfg.get("vision", {}).get("min_ratio", 0.03)), 0.06)
        rounds = 0
        while True:
            if self.stopped():
                self.log("已收到停止指令，退出监控")
                return 130
            # 页面检查不用每轮做：0.12s 的 dumpsys 放在 3 轮里查一次就够
            if rounds % 3 == 0 or not vision:
                try:
                    act = self.activity()
                except AdbError as exc:
                    self.log(f"读取当前页面失败：{str(exc).splitlines()[0]}")
                    if not self.sleep(1.0):
                        return 130
                    continue
                if act != "detail":
                    self.log(f"已离开详情页（{act}），按页面流程继续点")
                    return self.loop()
            why = "按钮暂时不可点"
            if vision:
                info = self._button_shot()
                if info and info.get("ratio") is not None:
                    if info["ratio"] >= floor:
                        if info.get("x") is not None:
                            self.buy_point = (info["x"], info["y"])
                        self.log(f"★ 按钮变亮（橙色占比 {info['ratio']:.2f}）@ {self.buy_point}，立即出手")
                        self.fast_burst()
                        return self.loop()
                    why = (
                        "主按钮仍是灰色（售罄 / 未开售）"
                        if info.get("gray")
                        else f"主按钮还没变橙（橙色占比 {info['ratio']:.2f}）"
                    )
            else:
                try:
                    self.ui.refresh()
                except AdbError as exc:
                    self.log(f"刷新界面失败：{str(exc).splitlines()[0]}")
                    if not self.sleep(1.0):
                        return 130
                    continue
                ok, why = self.buy_ready()
                if ok:
                    self.log(f"★ 按钮变为可点（{why}），立即出手")
                    self.fast_burst()
                    return self.loop()
            rounds += 1
            if rounds % 10 == 1:
                self.log(f"监控中…{why}")
            self.meta(stage="监控回流票", next_in=1 if vision else max(1, int(round(interval))))
            if not self.sleep(interval):
                self.log("已收到停止指令，退出监控")
                return 130

    def fast_burst(self):
        """开售瞬间盲点连发：每 8 次抓一次界面，确认是否已进票档弹窗。"""
        if self.dry:
            self.log("[dry] 跳过盲点连发（dry-run 不点击）")
            return False
        if not self.buy_point or not self.cfg.get("fast_tap", True):
            return False
        rounds = int(self.cfg.get("fast_rounds", 4))
        per = 8
        if self.activity() != "detail":
            return False
        for r in range(rounds):
            for _ in range(per):
                if self.stopped():
                    return False
                self.adb.tap(*self.buy_point)
                time.sleep(0.07)
            if self.activity() != "detail":
                self.log(f"盲点第 {(r + 1) * per} 次后已进入票档页，切换精确模式")
                return True
        self.log(f"盲点 {rounds * per} 次页面未变化，转入精确模式")
        return False

    def fast_pipeline(self, c):
        """用缓存的坐标，从详情页一路点到支付页，全程不抓界面树。"""
        if self.dry:
            self.log("[dry] 跳过极速流水线（dry-run 不点击）")
            return False
        if self.stopped():
            return False
        act = self.activity()
        if act != "detail":
            self.log(f"起始页不是演出详情页（当前={act}），跳过极速流水线；盲点会误触，请先退回详情页")
            return False
        self.log("=== 极速流水线启动（坐标盲点，不抓界面）===")
        t0 = time.time()

        buy_xy = c.get("buy") or self.buy_point
        if not buy_xy or not c.get("quick_order"):
            self.log("缓存坐标不完整（缺购买或一键下单），跳过极速流水线，请重新 --learn")
            return False

        def step(name, xy):
            self.adb.tap(xy[0], xy[1])
            self.log(f"  ↳ {name} @ {tuple(xy)}  ({time.time() - t0:.2f}s)")

        # 1) 购买 -> 票档页
        step("点购买", buy_xy)
        self.learned["buy"] = list(buy_xy)
        if not self.wait_leave("detail", self.cfg.get("wait_sku", 2.0)):
            if self.clear_crowd_dialog(deep=False):
                step("重试点购买", buy_xy)
            if not self.wait_leave("detail", 1.5):
                self.log("未进入票档页，退回精确模式")
                return False

        # 2) 场次（若页面有场次可点）
        if c.get("session"):
            step("选场次", c["session"])
            self.sleep(float(self.cfg.get("session_gap", 1.0)))
            if self.stopped():
                return False

        # 3) 票档（提前预选过的跳过）
        if not self.cfg.get("skip_tier") and c.get("tier"):
            step("选票档", c["tier"])
            self.sleep(float(self.cfg.get("tier_gap", 0.8)))
            if self.stopped():
                return False

        # 4) 一键下单 -> 订单页（票档生效有网络延迟，多点几次直到离开票档页）
        for i in range(int(self.cfg.get("quick_retry", 3))):
            step(f"一键下单#{i + 1}", c["quick_order"])
            if self.wait_leave("sku", self.cfg.get("wait_order", 1.5)):
                break
            self.clear_crowd_dialog(deep=False)
        else:
            self.log("未进入订单页，退回精确模式")
            return False

        if self.activity() == "seat":
            self.log("进入座位图：该场次不支持一键下单，极速模式不适用")
            return False

        # 5) 观演人（提前预选过的由系统自动勾选，跳过）
        if not self.cfg.get("skip_attendee") and c.get("checkbox"):
            step("勾选观演人", c["checkbox"])
            self.sleep(0.15)

        # 6) 提交（用户已点停止时绝不下单）
        if self.stopped():
            self.log("已收到停止指令，取消提交")
            return False
        if not self.cfg.get("auto_submit", True):
            self.log(f"=== 已到订单页（{time.time() - t0:.2f}s）。auto_submit=off，请你手动提交 ===")
            self.beep()
            self.shot("ORDER_READY")
            return True

        step("立即提交", c["submit"])
        if self.wait_leave("order", self.cfg.get("wait_pay", 3.0)):
            self.log(f"=== 已提交，支付页已出现！全程 {time.time() - t0:.2f}s ===")
            self.shot("PAY")
            self.beep()
            return True
        if self.clear_crowd_dialog(deep=True):
            step("重试提交", c["submit"])
            if self.wait_leave("order", 2.5):
                self.log(f"=== 已提交，支付页已出现！全程 {time.time() - t0:.2f}s ===")
                self.shot("PAY")
                self.beep()
                return True
        self.log("提交后未到达支付页，转入精确模式继续尝试")
        return False

    def run(self, at):
        coords = None if self.learn_mode else self.load_coords()

        self.t0 = time.time()
        if self.stopped():
            return 130
        self.preheat()

        # 监控模式：不看开售时间，盯住详情页主按钮，灰色变亮就抢。
        # 放在抓界面树之前：详情页 uiautomator dump 一次可能十几秒，会白白拖慢出手。
        if self.cfg.get("monitor"):
            self.log("监控模式：盯住「立即购票」按钮，售罄变可买的第一时间出手，再一路点到支付页")
            self.meta(stage="监控回流票", mode="monitor")
            if not self.buy_point:
                try:
                    self.learn_buy_point()
                except AdbError:
                    pass
            return self.monitor_loop()

        try:
            self.ui.refresh()
        except AdbError as e:
            self.log(f"抓界面失败：{str(e).splitlines()[0]}")

        # 用页面倒计时交叉校验开售时刻：手填的时间只到分钟，容易差几十秒
        page_at = None

        try:
            page_at = self.parse_countdown()
        except AdbError as e:
            self.log(f"⚠ 读页面倒计时失败：{(str(e).splitlines() or ['未知'])[0]}")
        if at is None:
            at = page_at
            if at:
                self.log(f"从倒计时读到开售时间：{at:%Y-%m-%d %H:%M:%S}")
            else:
                self.log("⚠ 页面没有可用倒计时/开售文案，按已开售直接出手；若其实未开售，请在配置里填开售时间")
        elif page_at:
            gap = abs((page_at - at).total_seconds())
            if gap <= 1.0:
                self.log(f"开售时刻交叉校验通过（页面与设置相差 {gap:.1f}s）")
            elif gap <= 600:
                self.log(f"⚠ 页面倒计时显示 {page_at:%H:%M:%S}，与设置相差 {gap:.0f}s，改以页面为准")
                at = page_at
            else:
                self.log(f"⚠ 页面倒计时与设置相差 {gap / 60:.0f} 分钟，可能不是同一场，仍按设置时间等待")

        left = (at - self.now()).total_seconds() if at else None
        if at:
            self.sale_at = at
            self.meta(sale_time=at.strftime("%Y-%m-%d %H:%M:%S"))
        if left is not None and left > 1:
            self.log(f"距开售 {format_remaining(left)}，进入分层刷新等待（越接近越密）")
            self.meta(stage="等待开售", remaining=round(left, 1))
            if not self.wait_ladder(at):
                self.log("已收到停止指令，退出等待")
                return 130
            self.log(f"★ 开售时刻到，出手（提前 {int(self.cfg.get('lead_ms', 250))}ms）")
            self.t_sale = time.time()
            self.meta(stage="开售出手", remaining=0, next_in=0)
            if not self.buy_point:
                try:
                    self.learn_buy_point()
                except AdbError as e:
                    self.log(f"出手前抓界面失败：{str(e).splitlines()[0]}")
        else:
            self.learn_buy_point()

        if coords and self.cfg.get("fast_pipeline", True):
            if coords.get("buy"):
                self.buy_point = tuple(coords["buy"])
            if self.fast_pipeline(coords):
                self.save_coords()
                return 0
        self.fast_burst()

        code = self.loop()
        self.save_coords()
        return code

    def loop(self):
        max_attempts = int(self.cfg.get("max_attempts", 600))
        interval = float(self.cfg.get("attempt_interval", 0.15))
        adb_fails = 0
        last_kind = ""
        last_kind_ts = 0.0

        while self.attempt < max_attempts:
            if self.stopped():
                self.log("已收到停止指令，结束轮询")
                return 130
            self.attempt += 1
            act = self.activity()
            if act != self.last_activity:
                self.last_activity = act
                name = {"detail": "演出详情页", "sku": "选场次/票档页", "order": "订单确认页",
                        "pay": "支付页", "login": "登录页"}.get(act, act)
                # 记一下相对开售时刻的时间，事后能算出每一段花了几秒
                since = f"（开售后 +{time.time() - self.t_sale:.1f}s）" if self.t_sale else ""
                self.log(f"【当前页面】{name}{since}")
                self.meta(stage="抢票中", page=name)
            try:
                self.ui.refresh()
                adb_fails = 0
            except AdbError as e:
                adb_fails += 1
                first = (str(e).splitlines() or ["未知错误"])[0]
                self.log(f"⚠ 取界面失败（{first}），第 {adb_fails} 次尝试重连…")
                try:
                    self.adb.connect(self.cfg.get("devices") or [], retries=2)
                    self.log("adb 已重连，继续轮询")
                    adb_fails = 0
                    self.sleep(0.3)
                except Exception as exc2:  # noqa: BLE001
                    second = (str(exc2).splitlines() or ["未知错误"])[0]
                    if adb_fails >= 6:
                        self.log(f"连续 {adb_fails} 次重连失败（{second}），判定手机已断开，本轮结束")
                        return 4
                    self.log(f"重连失败（{second}），{min(4.0, 0.5 * adb_fails):.1f}s 后再试")
                    self.sleep(min(4.0, 0.5 * adb_fails))
                continue

            if self.check_pay():
                return 0
            if self.check_captcha():
                return 2
            if self.dismiss_dialog():
                continue
            if self.ui.locate(None, self.cfg.get("crowd_texts"))[1]:
                self.clear_crowd_dialog(deep=False)
                self.pause(0.2)
                continue

            # 售罄 / 排队 / 限购 / 缺观演人 / 缺地址：给出人话提示（同类只刷一次，20 秒后允许重复）
            kind = self.classify_page()
            if kind != last_kind or time.time() - last_kind_ts > 20:
                last_kind, last_kind_ts = kind, time.time()
                if kind:
                    hint = self.PAGE_HINTS.get(kind, "")
                    if kind == "limit":
                        self.log(f"❌ {hint}")
                    elif kind == "soldout":
                        self.log(f"⚠ {hint}")
                    else:
                        self.log(f"⚠ {hint}")
                    self.meta(page_status=hint)
                else:
                    self.meta(page_status="")
            if kind == "limit":
                self.beep()
                return 3

            if self.halt_reason:
                self.log(f"⚠ {self.halt_reason}")
                self.log("已停手：继续点只会加重风控，请在手机上看清提示后手动处理")
                self.beep()
                return 5

            if self.step():
                self.pause(interval)
                continue
            time.sleep(interval)

        self.log(f"达到最大尝试次数 {max_attempts}，停止")
        return 1


def resolve_sale_time(cfg, now=False, at=None):
    if now:
        return None
    if at:
        h, m, s = (int(x) for x in at.split(":"))
        target = dt.datetime.combine(dt.date.today(), dt.time(h, m, s))
        return target + dt.timedelta(days=1) if target < dt.datetime.now() else target
    raw = (cfg.get("sale_time") or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%m-%d %H:%M:%S"):
        try:
            parsed = dt.datetime.strptime(raw, fmt)
            if fmt.startswith("%m"):
                parsed = parsed.replace(year=dt.date.today().year)
            return parsed
        except ValueError:
            continue
    raise SystemExit(f"sale_time 格式无法识别：{raw}")


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(here, "config.json"))
    ap.add_argument("--now", action="store_true", help="立即开始")
    ap.add_argument("--at", default=None, help="今天该时刻开抢，如 12:20:00")
    ap.add_argument("--dry", action="store_true", help="只识别不点击")
    ap.add_argument("--attempts", type=int, default=None, help="覆盖最大轮询次数，便于快速验证")
    ap.add_argument("--no-submit", action="store_true", help="走到订单确认页就停，不自动提交（演练用）")
    ap.add_argument("--learn", action="store_true", help="走一遍正常流程并缓存点击坐标，供极速模式使用")
    ap.add_argument("--skip-tier", action="store_true", help="票档已提前预选，跳过选票档")
    ap.add_argument("--skip-attendee", action="store_true", help="观演人已提前预选，跳过勾选")
    ap.add_argument("--record", action="store_true", help="尝试全程录屏（Android 14+ 部分机型禁止写文件，会自动降级为日志+截图）")
    args = ap.parse_args()

    cfg = load_config(args.config)
    if args.attempts:
        cfg["max_attempts"] = args.attempts
    if args.no_submit:
        cfg["auto_submit"] = False
    if args.skip_tier:
        cfg["skip_tier"] = True
    if args.skip_attendee:
        cfg["skip_attendee"] = True
    adb = Adb(cfg["adb"], serial=cfg.get("serial") or None)
    print("[连接] 正在连接设备…")
    serial = adb.connect(cfg["devices"])
    w, h = adb.screen_size()
    print(f"[连接] {serial}  分辨率 {w}x{h}")
    if not adb.is_installed(cfg["package"]):
        raise SystemExit(f"设备未安装 {cfg['package']}")

    at = resolve_sale_time(cfg, now=args.now, at=args.at)
    if at:
        print(f"[计划] 开售时间 {at:%Y-%m-%d %H:%M:%S}")
    print("[准备] 请先把大麦停在目标演出详情页")
    if not os.path.exists(args.config):
        raise SystemExit(f"未找到配置文件：{args.config}")

    # 关闭系统动画：否则倒计时每秒刷新会让 uiautomator 永远等不到界面静止
    # 原值持久化到备份文件，避免脚本异常退出后把 0 当成"原值"覆盖用户设置
    anim_backup = os.path.join(here, cfg.get("log_dir", "logs"), ".anim_backup.json")
    if os.path.exists(anim_backup):
        try:
            with open(anim_backup, "r", encoding="utf-8") as f:
                old_anim = json.load(f)
            print(f"[环境] 发现上次未恢复的动画设置，将按备份恢复 {old_anim}")
        except (OSError, ValueError):
            old_anim = adb.get_animations()
    else:
        old_anim = adb.get_animations()
        os.makedirs(os.path.dirname(anim_backup), exist_ok=True)
        with open(anim_backup, "w", encoding="utf-8") as f:
            json.dump(old_anim, f)
    adb.set_animations("0")
    print(f"[环境] 已临时关闭系统动画（原值 {old_anim}，退出时自动恢复）")

    grabber = Grabber(cfg, adb, Ui(adb), dry=args.dry)
    grabber.learn_mode = args.learn
    if args.learn:
        print("[学习] 本次会正常走一遍流程并缓存坐标，供下次极速模式使用")
    if args.record:
        grabber.start_record(int(cfg.get("record_seconds", 180)))

    code = 1
    try:
        code = grabber.run(at)
    except KeyboardInterrupt:
        print("\n[中断] 手动停止")
        code = 130
    finally:
        if args.record:
            grabber.stop_record()
        grabber.summary(code)
        try:
            adb.set_animations(old_anim)
            if os.path.exists(anim_backup):
                os.remove(anim_backup)
            print(f"[环境] 已恢复系统动画 {old_anim}")
        except AdbError:
            pass
    return code


if __name__ == "__main__":
    sys.exit(main())
