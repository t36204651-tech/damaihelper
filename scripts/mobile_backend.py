# coding: utf-8
"""手机端抢票后端：把 scripts.mobile 的 ADB 流程接进 Web 控制台。

职责：
- 设备健康检查（/api/device/status）：adb 是否可用、设备是否在线、当前页面、分辨率
- 界面校准（/api/device/probe）：抓界面 XML + 截图 + 可点击元素清单，便于改配置
- 任务执行（/api/ticket/start 的 mobile 后端）：跑 Grabber，实时回传日志/阶段/进度

安全边界（与 Gitee 原脚本一致）：
- 到支付页即停，不点付款
- 遇到验证码立即停，不尝试绕过
- 不注入、不改包，只走 ADB 读界面 + 点坐标
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .mobile.adbkit import Adb, AdbError
from .mobile.grab import Grabber, resolve_sale_time
from .mobile.ui import Ui
from .mobile.vision import VISION_DEPS_ERROR, VISION_DEPS_OK
from .time_sync import Clock, describe_offset

ROOT_DIR = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT_DIR / "logs" / "mobile"
ANIM_BACKUP = ".anim_backup.json"

# 阶段 -> 进度百分比（Phase 定义见 grab.Grabber.PHASE_NAMES）
PHASE_PROGRESS = {0: 15, 1: 45, 2: 60, 3: 78, 4: 88, 5: 98}

# 退出码语义（grab.main 约定）
EXIT_TO_PAY = 0
EXIT_EXHAUSTED = 1
EXIT_CAPTCHA = 2
EXIT_STOPPED = 130


class MobileError(RuntimeError):
    """手机端可预期的失败（连接、环境、设备侧）。"""


# 真机实测默认值（来自 Gitee 版 config.json，接入后可在配置中心覆盖）
DEFAULT_GRAB: Dict[str, Any] = {
    "adb": "adb",
    "devices": [],
    "serial": "",
    "package": "cn.damai",
    "adb_timeout": 20,
    "vision": {"enabled": True, "top_ratio": 0.62, "left_ratio": 0.3, "min_ratio": 0.03},
    # 底栏主按钮位置（比例坐标，适配不同分辨率）。真机 1080x2376 售罄页实测：
    # 灰色「售罄」按钮 x 485~1044、y 2196~2293 → 比例约 [0.45, 0.92, 1.0, 0.97]，
    # 它与可售时「立即购票」是同一格，所以盯这一格判灰/判橙即可。
    "buy_region_ratio": [0.45, 0.92, 1.0, 0.97],
    "sale_time": "",
    "lead_ms": 250,
    # 监控回流票：不等到点，盯住详情页主按钮，灰色变亮立刻出手
    "monitor": False,
    "monitor_interval": 0.4,
    "ntp_enable": True,
    "ntp_servers": [],
    "preheat_seconds": 30,
    "dialog_close_rids": ["damai_theme_dialog_confirm_btn", "dialog_confirm_btn", "tv_confirm"],
    "dialog_close_texts": ["确认并知悉", "我知道了", "同意并继续", "同意", "跳过"],
    "ignore_texts": ["添加到日历", "全屏播放", "座位图", "查看地图", "分享"],
    "countdown_rids": [
        "id_new_project_normal_count_down_layout",
        "id_project_count_sell_time",
        "id_new_project_count_down",
    ],
    "buy_button_rids": [
        "project_detail_buy_btn",
        "id_new_project_item_buy_btn",
        "project_item_buy_btn",
        "btn_buy_view",
        "buy_btn",
        "tv_buy",
    ],
    "buy_button_texts": [
        "立即购买",
        "立即抢购",
        "立即预订",
        "立即购票",
        "特惠购买",
        "马上抢",
        # 预售场次：开票前这里是「已预约」，开票后同一位置变成立即购买，所以也要认
        "已预约",
        "立即预约",
        "去预约",
        "预约抢票",
    ],
    "sold_out_texts": ["缺货登记", "缺货", "已售罄", "售罄", "暂无余票", "已结束"],
    "qty_confirm_texts": ["确定", "选座购买", "下一步", "确认选择", "去选座"],
    "session_priority": [],
    "tier_priority": [],
    "attendee_priority": [],
    "prefer_quick_order": True,
    "quick_order_rids": ["id_quick_seat_selection_bottom_left_action_tv"],
    "skip_tier": False,
    "skip_attendee": False,
    "attendee_names": [],
    "attendee_confirm_texts": ["确定", "确认"],
    "submit_texts": ["立即提交", "提交订单", "确认订单", "去结算"],
    "auto_submit": True,
    "pay_texts": ["确认支付", "立即支付", "去支付", "收银台"],
    "crowd_texts": ["前方拥挤", "请稍后再试", "人数过多", "系统繁忙", "当前排队人数"],
    "crowd_close_texts": ["我知道了", "知道了", "确定", "再试一次"],
    "fast_pipeline": True,
    "fast_tap": True,
    "fast_rounds": 4,
    "wait_sku": 1.5,
    "wait_order": 2.0,
    "wait_pay": 3.0,
    "session_gap": 0.6,
    "tier_gap": 0.8,
    "quick_retry": 3,
    "captcha_texts": ["请完成安全验证", "拖动滑块", "点击完成验证", "请按住滑块", "滑动验证"],
    "busy_texts": ["当前人数过多", "系统繁忙", "请稍后再试", "排队中", "抢购人数过多"],
    "max_attempts": 600,
    "attempt_interval": 0.15,
    # 抢票节奏（都能在「设置 → ⑥ 高级设置」里改）
    "submit_max_tries": 2,        # 订单页最多点几次「立即提交」，太多会触发滑块
    "submit_verify_seconds": 1.2, # 提交后等多久确认是否真的离开订单页
    "monitor_interval": 0.4,      # 盯回流票的刷新间隔（秒）
    "click_jitter": 3,
    "record_seconds": 180,
}


def _deep_merge(base: Dict[str, Any], override: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    result = json.loads(json.dumps(base))
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def build_grab_config(mobile_cfg: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """V5 配置里的 mobile 段 -> grab 使用的扁平配置。"""
    cfg = _deep_merge(DEFAULT_GRAB, mobile_cfg or {})
    # 网页端只暴露常用项，其余键允许透传覆盖
    if cfg.get("vision") is None:
        cfg["vision"] = {"enabled": False}
    if not VISION_DEPS_OK:
        cfg["vision"] = {**cfg.get("vision", {}), "enabled": False}
    cfg["log_dir"] = str(LOG_DIR)
    return cfg


def _make_adb(mobile_cfg: Optional[Dict[str, Any]], timeout: Optional[int] = None) -> Adb:
    cfg = mobile_cfg or {}
    adb_path = str(cfg.get("adb") or "adb")
    return Adb(adb_path, serial=(cfg.get("serial") or None), timeout=timeout or int(cfg.get("adb_timeout") or 20))


def _friendly(exc: Exception) -> str:
    """给 ADB 失败补一句可操作的提示。"""
    text = str(exc)
    if "找不到 adb" in text:
        text += "。打开「设置 → ③ 用哪台手机」，把「adb 程序位置」填成完整路径（如 D:/platform-tools/adb.exe）"
    elif "未连接到设备" in text:
        text += "。请确认 USB 已连接、手机已开启开发者选项与 USB 调试，并在手机上点「允许」。"
    elif "not found" in text or "offline" in text:
        text += "。这台设备没连上（拔线 / 掉线 / 序列号对不上）：重新插线并解锁手机后，在「设置 → ③ 用哪台手机」点「检测设备」重选。"
    return text


def device_status(mobile_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """探测 adb 与手机状态；任何失败都以 ok=False 返回，便于前端提示。"""
    cfg = build_grab_config(mobile_cfg)
    result: Dict[str, Any] = {
        "ok": False,
        "adb": cfg["adb"],
        "serial": "",
        "devices": [],
        "resolution": "",
        "focus": "",
        "package": cfg["package"],
        "package_installed": False,
        "vision_enabled": bool(cfg.get("vision", {}).get("enabled")),
        "vision_error": "" if VISION_DEPS_OK else VISION_DEPS_ERROR,
        "log_dir": str(LOG_DIR),
        "coords": "",
        "error": "",
    }
    adb = _make_adb(cfg, timeout=8)
    try:
        devices = adb.devices()
        result["devices"] = devices
        if not devices and cfg.get("devices"):
            serial = adb.connect(cfg["devices"], retries=1)
            result["serial"] = serial
            devices = adb.devices()
            result["devices"] = devices
        if not devices:
            result["error"] = "未检测到已授权的设备。请用 USB 连接手机、开启调试并在手机上允许调试授权。"
            return result
        adb.serial = adb.serial or devices[0]
        result["serial"] = adb.serial
        w, h = adb.screen_size()
        result["resolution"] = f"{w}x{h}"
        focus = adb.current_focus().strip()
        result["focus"] = focus.splitlines()[0] if focus else ""
        result["package_installed"] = adb.is_installed(cfg["package"])
        coords = LOG_DIR / "coords.json"
        if coords.exists():
            try:
                data = json.loads(coords.read_text(encoding="utf-8"))
                size = data.get("size")
                result["coords"] = f"{str(size)}" if size else "已缓存"
                if size and size != [w, h]:
                    result["coords"] += "（分辨率不匹配，需重新学习）"
            except (OSError, ValueError):
                result["coords"] = "读取失败"
        result["ok"] = bool(result["package_installed"])
        if not result["package_installed"]:
            result["error"] = f"设备已连接，但未安装 {cfg['package']}（大麦 App）"
    except AdbError as exc:
        result["error"] = _friendly(exc)
    except OSError as exc:
        result["error"] = f"调用 adb 失败：{exc}"
    return result


def time_status(mobile_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """立即联网校时，返回本机与标准时间的偏差（网页「立即校时」用）。"""
    cfg = mobile_cfg or {}
    clock = Clock(servers=cfg.get("ntp_servers"), enable=True)
    result = clock.sync()
    return {
        "ok": bool(result.get("ok")),
        "offset": round(clock.offset, 4),
        "offset_text": describe_offset(clock.offset) if result.get("ok") else "",
        "source": clock.source,
        "delay_ms": round(clock.delay * 1000, 1),
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "error": result.get("error") or "",
    }


def env_check(mobile_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """开始抢票前的一键体检：每一项都给结论 + 怎么改，避免小白看不懂日志。"""
    cfg = mobile_cfg or {}
    items: List[Dict[str, Any]] = []

    def add(key: str, label: str, ok: bool, value: str, hint: str = "") -> None:
        items.append({"key": key, "label": label, "ok": bool(ok), "value": value, "hint": hint})

    dev = device_status(cfg)
    adb_path = str(cfg.get("adb") or "adb")
    adb_ok = os.path.isfile(adb_path) or shutil.which(adb_path) is not None
    add(
        "adb",
        "连接工具 adb",
        adb_ok,
        adb_path,
        ""
        if adb_ok
        else "没找到 adb：打开「设置 → ③ 用哪台手机」，把「adb 程序位置」填成完整路径，例如 D:/platform-tools/adb.exe",
    )

    serial = str(dev.get("serial") or "")
    add(
        "device",
        "手机已连接",
        bool(serial),
        serial or "未连接",
        "" if serial else "用数据线连接手机，打开「USB 调试」，并在手机上点「允许」",
    )

    installed = bool(dev.get("package_installed"))
    add(
        "app",
        "已安装大麦 App",
        installed,
        cfg.get("package") or "cn.damai",
        "" if installed else "这台设备上没装大麦，或者连错了设备",
    )

    focus = str(dev.get("focus") or "")
    on_detail = "ProjectDetailActivity" in focus
    add(
        "page",
        "手机停在大麦演出详情页",
        on_detail,
        focus.split("/")[-1] if focus else "未知页面",
        "" if on_detail else "这是最容易漏的一步：先在手机大麦里打开要抢的演出、停在详情页，再点开始",
    )

    t = time_status(cfg)
    add(
        "time",
        "时间已联网校准",
        bool(t.get("ok")),
        f"{t.get('offset_text') or '校时失败'}（{t.get('source')}，往返 {t.get('delay_ms')}ms）",
        ""
        if t.get("ok")
        else (t.get("error") or "连不上 NTP，抢票将按本机时间计算，可能整体提前或延后出手"),
    )

    sale = str(cfg.get("sale_time") or "").strip()
    add(
        "sale_time",
        "已确认开售时间",
        bool(sale),
        sale or "未填写",
        "" if sale else "留空会在开抢时临时读页面倒计时，不稳定；建议点「识别」或手动填写",
    )

    tiers = [str(x) for x in (cfg.get("tier_priority") or [])]
    add(
        "tier",
        "已选好票档",
        bool(tiers),
        " → ".join(tiers) if tiers else "未设置（取页面第一个可买）",
        "" if tiers else "不设置也能跑，但热门场次建议填 1～2 个票档，命中率更高",
    )

    ok = all(item["ok"] for item in items)
    return {
        "ok": ok,
        "items": items,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "failed": [item["label"] for item in items if not item["ok"]],
    }


ANIM_DEFAULT = ["1.0", "1.0", "1.0"]


def _is_all_zero(values: List[str]) -> bool:
    try:
        return bool(values) and all(float(str(v)) == 0.0 for v in values)
    except (TypeError, ValueError):
        return False


def _with_animations_off(adb: Adb, log_cb=None) -> Tuple[List[str], bool]:
    """关系统动画（uiautomator 抓界面的前提），返回 (原值, 原值是否可信)。

    原值写备份文件，异常退出也能恢复。若一上来读到的原值就是 0，
    多半是上一次运行崩溃后残留（脚本把 0 当成"原值"覆盖了用户设置），
    此时不写备份、只告警，结束时按 Android 默认值 1.0 恢复，避免动画被永久关掉。
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    backup = LOG_DIR / ANIM_BACKUP
    trusted = True
    if backup.exists():
        try:
            old = json.loads(backup.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = adb.get_animations()
    else:
        old = adb.get_animations()
        if _is_all_zero(old):
            trusted = False
            if log_cb:
                log_cb(
                    "WARNING",
                    "[环境] 系统动画原本已是 0（疑似上次异常退出残留），无法还原真实原值；"
                    "本次结束后将按 Android 默认值 1.0 恢复",
                )
        else:
            backup.write_text(json.dumps(old), encoding="utf-8")
    adb.set_animations("0")
    return old, trusted


def _restore_animations(adb: Adb, old: List[str], trusted: bool = True) -> Optional[List[str]]:
    """恢复动画设置；原值不可信时按 Android 默认值恢复，并返回实际恢复的值。"""
    target = old if trusted else ANIM_DEFAULT
    try:
        adb.set_animations(target)
    except AdbError:
        return None
    backup = LOG_DIR / ANIM_BACKUP
    if backup.exists():
        try:
            backup.unlink()
        except OSError:
            pass
    return target


def probe(mobile_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """抓当前界面：导出 XML/截图，返回可点击元素与全部文本（用于校准配置）。"""
    cfg = build_grab_config(mobile_cfg)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    adb = _make_adb(cfg, timeout=30)
    old: Optional[List[str]] = None
    trusted = True
    try:
        serial = adb.connect(cfg.get("devices") or [], retries=1)
        old, trusted = _with_animations_off(adb)
        ui = Ui(adb)
        ui.refresh()
        stamp = time.strftime("%Y%m%d_%H%M%S")
        xml_path = LOG_DIR / f"probe_{stamp}.xml"
        shot_path = LOG_DIR / f"probe_{stamp}.png"
        xml_path.write_text(adb.dump_xml(), encoding="utf-8")
        adb.screenshot(str(shot_path))
        clickables = [
            {"bounds": list(n.bounds), "label": n.text or n.desc or n.rid or n.cls}
            for n in ui.nodes
            if n.clickable
        ]
        texts = list(dict.fromkeys(ui.texts()))
        w, h = adb.screen_size()

        # 顺带给出页面判断：真机上用它校准「售罄/排队/限购」这类词表
        from .mobile.grab import PAGE_HINTS, classify_blob, page_evidence

        blob = " ".join(texts)
        kind = classify_blob(blob)
        page = {
            "kind": kind,
            "label": {
                "soldout": "已售罄",
                "queue": "排队中",
                "limit": "被限购",
                "attendee": "缺观演人",
                "address": "缺收货地址",
            }.get(kind, "正常页面"),
            "hint": PAGE_HINTS.get(kind, "没命中异常词，看起来可以正常操作"),
            "hits": page_evidence(blob),
        }
        return {
            "ok": True,
            "serial": serial,
            "resolution": f"{w}x{h}",
            "xml": str(xml_path),
            "shot": str(shot_path),
            "clickables": clickables,
            "texts": texts,
            "page": page,
        }
    except (AdbError, OSError) as exc:
        return {"ok": False, "error": _friendly(exc) if isinstance(exc, AdbError) else str(exc)}
    finally:
        if old is not None:
            _restore_animations(adb, old, trusted=trusted)


def list_artifacts(limit: int = 30) -> List[Dict[str, Any]]:
    """列出手机日志目录内的截图/XML/日志，供前端复盘。"""
    if not LOG_DIR.exists():
        return []
    items: List[Dict[str, Any]] = []
    files = sorted(LOG_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in files:
        if not path.is_file() or path.name.startswith("."):
            continue
        kind = path.suffix.lstrip(".").lower()
        if kind not in ("png", "xml", "log", "mp4"):
            continue
        stat = path.stat()
        items.append({"name": path.name, "path": str(path), "size": stat.st_size, "mtime": int(stat.st_mtime), "kind": kind})
        if len(items) >= limit:
            break
    return items


def cleanup_artifacts(keep_days: int = 7, keep_latest: int = 20) -> Dict[str, Any]:
    """清理手机日志目录里过期的截图/XML/日志。

    最近 keep_latest 个文件始终保留；名字里带 PAY / SUCCESS / ORDER_READY 的
    是「成功凭证」，永远不删，方便事后核对订单。
    """
    if not LOG_DIR.exists():
        return {"ok": True, "deleted": 0, "kept": 0, "freed_bytes": 0}
    files = [p for p in LOG_DIR.iterdir() if p.is_file() and not p.name.startswith(".")]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    keep = {p.name for p in files[: max(0, int(keep_latest))]}
    cutoff = time.time() - max(1, int(keep_days)) * 86400
    deleted = 0
    freed = 0
    for path in files:
        if path.name in keep:
            continue
        if any(mark in path.name.upper() for mark in ("PAY", "SUCCESS", "ORDER_READY", "RUNS.JSONL")):
            continue
        try:
            stat = path.stat()
            if stat.st_mtime >= cutoff:
                continue
            path.unlink()
        except OSError:
            continue
        deleted += 1
        freed += stat.st_size
    return {
        "ok": True,
        "deleted": deleted,
        "kept": len(files) - deleted,
        "freed_bytes": freed,
        "keep_days": keep_days,
    }


def resolve_artifact(target: str = "") -> Optional[Path]:
    """解析截图路径；空则取最新一张。限制在 logs/mobile 内，防止目录穿越。"""
    if not LOG_DIR.exists():
        return None
    if not target:
        shots = list(LOG_DIR.glob("*.png"))
        if not shots:
            return None
        return max(shots, key=lambda p: p.stat().st_mtime)

    path = Path(target)
    if not path.is_absolute():
        path = LOG_DIR / path
    path = path.resolve()
    root = LOG_DIR.resolve()
    if path != root and root not in path.parents:
        raise ValueError("路径不在手机日志目录内")
    return path if path.is_file() else None


def run_session(
    mobile_cfg: Optional[Dict[str, Any]],
    log_cb,
    phase_cb=None,
    stop_event=None,
    dry: bool = True,
    meta_cb=None,
) -> int:
    """执行一次手机端抢票，返回 grab 退出码（0 支付页 / 1 轮询耗尽 / 2 验证码 / 130 已停止）。"""
    cfg = build_grab_config(mobile_cfg)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    adb = _make_adb(cfg)
    log_cb("SYSTEM", f"[设备] 正在连接 ADB：{cfg['adb']}")
    try:
        serial = adb.connect(cfg.get("devices") or [])
    except AdbError as exc:
        raise MobileError(_friendly(exc)) from exc
    w, h = adb.screen_size()
    log_cb("SYSTEM", f"[设备] 已连接 {serial} · 分辨率 {w}x{h}")
    if not adb.is_installed(cfg["package"]):
        raise MobileError(f"设备未安装 {cfg['package']}（大麦 App）")
    if cfg.get("vision", {}).get("enabled"):
        log_cb("INFO", "[图像] 橙色主按钮识别已启用（自绘 View 只能靠截图定位）")
    else:
        log_cb("WARNING", f"[图像] 图像通道关闭，仅走界面树识别：{VISION_DEPS_ERROR or '配置已禁用'}")

    at = resolve_sale_time(cfg, now=False, at=None)
    if at:
        log_cb("INFO", f"[计划] 开售时间 {at:%Y-%m-%d %H:%M:%S}，脚本会自动预热并在归零瞬间出手")
    else:
        log_cb("INFO", "[计划] 未配置开售时间，将读取页面倒计时自动对时")

    clock = Clock(servers=cfg.get("ntp_servers"), enable=bool(cfg.get("ntp_enable", True)))
    if clock.enable:
        info = clock.sync()
        if info.get("ok") and info.get("stale"):
            log_cb("WARNING", f"⚠ [对时] {info.get('warning')}，已按这个偏差补偿")
        elif info.get("ok"):
            log_cb("SYSTEM", f"[对时] {clock.summary()} · {describe_offset(clock.offset)}")
        else:
            log_cb(
                "WARNING",
                f"⚠ [对时] 联网校时失败，先按本机时间运行：{info.get('error')}；等待开售期间会按分层节拍重试",
            )
    else:
        log_cb("WARNING", "⚠ [对时] 已关闭自动校时，开售时间以本机时钟为准（本机偏差会直接变成抢票偏差）")

    grabber = Grabber(
        cfg,
        adb,
        Ui(adb),
        dry=dry,
        log_cb=log_cb,
        phase_cb=phase_cb,
        stop_event=stop_event,
        log_dir=str(LOG_DIR),
        clock=clock,
        meta_cb=meta_cb,
    )
    grabber.learn_mode = bool(cfg.get("learn"))

    old: Optional[List[str]] = None
    trusted = True
    code = EXIT_EXHAUSTED
    try:
        old, trusted = _with_animations_off(adb, log_cb=log_cb)
        log_cb("SYSTEM", f"[环境] 已临时关闭系统动画（原值 {old}{'' if trusted else '，不可信'}），结束后自动恢复")
        code = grabber.run(at)
    except AdbError as exc:
        log_cb("ERROR", f"[设备] ADB 操作失败：{exc}")
        code = EXIT_EXHAUSTED
    except KeyboardInterrupt:
        code = EXIT_STOPPED
    finally:
        try:
            grabber.summary(code)
        except Exception:  # noqa: BLE001
            pass
        if old is not None:
            restored = _restore_animations(adb, old, trusted=trusted)
            if restored:
                note = "" if trusted else "（原值不可信，已按 Android 默认值恢复，如与你习惯不符请手动调整）"
                log_cb("SYSTEM", f"[环境] 系统动画已恢复 {restored}{note}")
    if dry and code not in (EXIT_TO_PAY, EXIT_STOPPED) and getattr(grabber, "dry_hits", 0) > 0:
        log_cb("SUCCESS", f"[dry] 识别演练完成：本轮命中 {grabber.dry_hits} 个目标元素（全程未点击）")
        return EXIT_TO_PAY
    return code
