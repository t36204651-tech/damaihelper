# -*- coding: utf-8 -*-
"""购票页面扫描：从手机当前页面读出真实可选项（场次 / 票档 / 观演人）。

用法：
    scan_options(mobile_cfg, include_attendees=True)

流程只做「立即购买 → 一键下单 → 返回」这类可逆操作，绝不提交订单、绝不付款。
任何一步失败都写进 warnings/error，不抛未捕获异常。
"""

from __future__ import annotations

import os
import sys
import time
from typing import Any, Dict, List, Optional

try:  # 包内导入（Web 后端 / python -m）
    from .mobile.adbkit import AdbError
    from .mobile.grab import Grabber, parse_sale_time_text
    from .mobile.ui import Ui
    from .mobile_backend import (
        LOG_DIR,
        _friendly,
        _make_adb,
        _restore_animations,
        _with_animations_off,
        build_grab_config,
    )
except ImportError:  # 直接运行文件时兜底
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from scripts.mobile.adbkit import AdbError
    from scripts.mobile.grab import Grabber, parse_sale_time_text
    from scripts.mobile.ui import Ui
    from scripts.mobile_backend import (
        LOG_DIR,
        _friendly,
        _make_adb,
        _restore_animations,
        _with_animations_off,
        build_grab_config,
    )

# 卡片的解析（去按钮文案、去嵌套、按区域截取、「第N档」编号）统一在
# grab.Grabber.sku_cards 里做，扫描与抢票用同一份逻辑，编号才对得上。


def scan_options(mobile_cfg: Optional[Dict[str, Any]] = None, include_attendees: bool = False) -> Dict[str, Any]:
    """扫描手机当前页面，返回场次/票档候选（可选抓观演人）。"""
    result: Dict[str, Any] = {
        "ok": False,
        "source": "device",
        "serial": "",
        "activity": "",
        "sessions": [],
        "tiers": [],
        "attendees": [],
        "raw_texts": [],
        "warnings": [],
    }
    cfg = build_grab_config(mobile_cfg)
    adb = _make_adb(cfg, timeout=30)
    old: Optional[List[str]] = None
    trusted = True
    try:
        adb.connect(cfg.get("devices") or [], retries=1)
        old, trusted = _with_animations_off(adb)
        _scan(adb, cfg, result, include_attendees)
        # 只抓到空结果也算失败，把原因通过 error 一并交给调用方
        result["ok"] = bool(result["sessions"] or result["tiers"])
        if not result["ok"]:
            result["error"] = result["warnings"][-1] if result["warnings"] else "没扫描到场次/票档，请确认大麦停在该演出的票档页"
    except AdbError as exc:
        result["ok"] = False
        result["error"] = _friendly(exc)
    except OSError as exc:
        result["ok"] = False
        result["error"] = f"调用 adb 失败：{exc}"
    except Exception as exc:  # noqa: BLE001 - 扫描失败不该把请求打崩
        result["ok"] = False
        result["error"] = f"扫描失败：{exc}"
    finally:
        if old is not None:
            _restore_animations(adb, old, trusted=trusted)
    return result


def detect_sale_time(mobile_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """读取当前详情页的倒计时/开售文案，返回可直接写进配置的开售时间。"""
    result: Dict[str, Any] = {
        "ok": False,
        "sale_time": "",
        "raw": "",
        "source": "",
        "activity": "",
        "serial": "",
        "raw_texts": [],
        "error": "",
    }
    cfg = build_grab_config(mobile_cfg)
    adb = _make_adb(cfg, timeout=30)
    old: Optional[List[str]] = None
    trusted = True
    try:
        result["serial"] = adb.connect(cfg.get("devices") or [], retries=1)
        old, trusted = _with_animations_off(adb)
        grabber = Grabber(cfg, adb, Ui(adb), dry=True, log_dir=str(LOG_DIR))
        grabber.t0 = time.time()
        act = grabber.activity()
        result["activity"] = act
        if act not in ("detail", "sku"):
            result["error"] = f"当前页面不是演出详情页（{act}），请先在手机里打开目标演出再识别"
            return result
        grabber.ui.refresh()

        texts: List[str] = []
        node = grabber.ui.find(rid="id_project_count_sell_time")
        if node and node.text:
            texts.append(node.text)
        _, cd_node = grabber.ui.find_by_rids(cfg.get("countdown_rids"))
        if cd_node and cd_node.text:
            texts.append(cd_node.text)
        for n in grabber.ui.nodes:
            t = (n.text or "").strip()
            if t and any(k in t for k in ("开抢", "开售", "倒计时", "距开")):
                texts.append(t)
        result["raw_texts"] = list(dict.fromkeys(texts))[:6]

        for t in result["raw_texts"]:
            parsed = parse_sale_time_text(t)
            if parsed:
                result.update(
                    ok=True,
                    sale_time=parsed.strftime("%Y-%m-%d %H:%M:%S"),
                    raw=t,
                    source="倒计时" if ("距" in t or "倒计时" in t) else "开售文案",
                    error="",
                )
                return result
        result["error"] = "页面没有倒计时/开售文案（可能已在售，或未开售但页面未展示），请手动填写开售时间"
        return result
    except AdbError as exc:
        result["error"] = _friendly(exc)
        return result
    except OSError as exc:
        result["error"] = f"调用 adb 失败：{exc}"
        return result
    except Exception as exc:  # noqa: BLE001 - 识别失败不该把请求打崩
        result["error"] = f"识别开售时间失败：{exc}"
        return result
    finally:
        if old is not None:
            _restore_animations(adb, old, trusted=trusted)


def _scan(adb, cfg: Dict[str, Any], result: Dict[str, Any], include_attendees: bool) -> None:
    ui = Ui(adb)
    grabber = Grabber(cfg, adb, ui, dry=False, log_dir=str(LOG_DIR))
    result["serial"] = adb.serial or ""
    ui.refresh()

    act = grabber.activity()
    if act == "detail":
        countdown = grabber.countdown_text()
        if countdown:
            result["activity"] = act
            result["raw_texts"] = _texts(ui)
            result["warnings"].append(f"详情页仍在倒计时（{countdown}），未开售时抓不到票档，请开售后重试")
            return
        grabber.dismiss_dialog()  # 温馨提示类弹窗会挡住购买按钮
        blocker = _detail_blocker(grabber)
        if not _tap_buy(grabber):
            result["warnings"].append(blocker or "详情页没找到「立即购买」按钮（可能未开售、售罄或页面结构变化）")
        if grabber.wait_leave("detail", 4.0):
            ui.refresh()
            act = grabber.activity()
        elif not blocker:
            result["warnings"].append("点击「立即购买」后仍停在详情页（可能未开售 / 售罄 / 需要登录）")

    result["activity"] = act
    result["raw_texts"] = _texts(ui)
    if act != "sku":
        if act != "detail":
            result["warnings"].append(f"当前页面不是票档页（{act}），请先在大麦里打开目标演出的详情页再扫描")
        return

    # 截一张图：预约页把日期/价格画成图片，界面树读不到文字，
    # 就靠「卡片坐标 + 卡片截图」让用户对照手机屏幕认出是第几档
    shot = _screenshot(adb)
    result["shot"] = shot
    result["sessions"] = _collect_cards(grabber, "session", shot)
    result["tiers"] = _collect_cards(grabber, "tier", shot)
    if not result["sessions"] and not result["tiers"]:
        result["warnings"].append("票档页里没解析出场次/票档，可能页面结构变化或该演出未开售")
    elif result["tiers"] and all(t.get("price") is None for t in result["tiers"]):
        result["warnings"].append(
            "这是「预约想看」页：日期和价格被 App 画成图片，系统读不到文字，"
            "已按屏幕从上到下的顺序列出并附上每张卡片截图，请对照手机屏幕；开售后重扫就能读到价格与日期"
        )
    if include_attendees:
        _scan_attendees(grabber, ui, result)


def _texts(ui) -> List[str]:
    return list(dict.fromkeys(ui.texts()))


def _tap_buy(grabber: Grabber) -> bool:
    cfg = grabber.cfg
    if grabber.hit(cfg.get("buy_button_rids"), cfg.get("buy_button_texts"), "buy"):
        return True
    return grabber.hit_orange("（详情页主按钮）")


def _detail_blocker(grabber: Grabber) -> str:
    """详情页点不了购买时的具体原因，便于区分「页面状态」还是「解析问题」。"""
    texts = [n.text for n in grabber.ui.nodes if n.text]
    if any(t in ("添加想看", "想看", "预约", "预约抢票", "开售提醒", "设置提醒") for t in texts):
        return "该演出还没开售（页面底部是「添加想看/预约」），开售前进不了票档页，抓不到场次与票档"
    sold = grabber.sold_out()
    if sold:
        return f"当前显示「{sold}」，暂无余票"
    return ""


def _screenshot(adb) -> str:
    """截一张当前屏幕，失败不报错（没有图就只返回文字候选）。"""
    try:
        path = os.path.join(str(LOG_DIR), f"scan_{time.strftime('%Y%m%d_%H%M%S')}.png")
        return adb.screenshot(path) or ""
    except Exception:  # noqa: BLE001 - 截图只是增强，失败不影响扫描
        return ""


def _crop_data_url(shot: str, bounds, max_w: int = 340) -> str:
    """把某张卡片的区域裁出来做成 data URL，网页上直接显示，方便对照手机屏幕。"""
    if not shot or not os.path.exists(shot):
        return ""
    try:
        import base64
        from io import BytesIO

        from PIL import Image

        im = Image.open(shot)
        x1, y1, x2, y2 = (int(v) for v in bounds)
        crop = im.crop((max(0, x1), max(0, y1), min(x2, im.width), min(y2, im.height)))
        if crop.width > max_w:
            crop = crop.resize((max_w, max(1, int(crop.height * max_w / crop.width))), Image.BILINEAR)
        buf = BytesIO()
        crop.convert("RGB").save(buf, format="JPEG", quality=72)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:  # noqa: BLE001 - 缺 Pillow 或图坏了就退化成文字
        return ""


def _collect_cards(grabber: Grabber, kind: str, shot: str = "") -> List[Dict[str, Any]]:
    """场次/票档候选；顺序与抢票时「第N场 / 第N档」一致（同一份 sku_cards）。

    两种情况都能出结果：
      1. 正常售票页 —— 卡片里有「2027-01-09 13:30」「388元」这类文字，直接给出；
      2. 预约页 —— 日期/价格是 App 自绘的图片，界面树里只有「可预约」标签，
         这时按屏幕从上到下编号（第1档/第1场），并附该卡片截图供人工对照。
    """
    items: List[Dict[str, Any]] = []
    for card in grabber.sku_cards(kind):
        node = card["node"]
        tag = card["tag"]
        if kind == "session":
            label = card["text"] if (card["date"] or card["time"]) else f"第{card['pos']}场" + (f" · {tag}" if tag else "")
            items.append(
                {
                    "index": len(items),
                    "text": label,
                    "date": card["date"],
                    "time": card["time"],
                    "tag": tag,
                    "pos": card["pos"],
                    "bounds": list(node.bounds),
                    "sold_out": card["sold_out"],
                    "crop": _crop_data_url(shot, node.bounds),
                }
            )
        else:
            label = card["text"] if card["price"] is not None else f"第{card['pos']}档" + (f" · {tag}" if tag else "")
            items.append(
                {
                    "index": len(items),
                    "text": label,
                    "price": card["price"],
                    "tag": tag,
                    "pos": card["pos"],
                    "bounds": list(node.bounds),
                    "sold_out": card["sold_out"],
                    "crop": _crop_data_url(shot, node.bounds),
                }
            )
    return _sort_sold_out_last(items)


def _sort_sold_out_last(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """售罄候选列出来但排到后面，index 只用于给前端展示顺序，不再参与选票逻辑。"""
    items.sort(key=lambda it: 1 if it.get("sold_out") else 0)
    for i, item in enumerate(items):
        item["index"] = i
    return items


def _scan_attendees(grabber: Grabber, ui, result: Dict[str, Any]) -> None:
    """点「一键下单」进订单页抓观演人，抓完立刻返回，不提交订单。"""
    cfg = grabber.cfg
    quick = cfg.get("quick_order_rids") or ["id_quick_seat_selection_bottom_left_action_tv"]
    if not grabber.hit(quick, ["一键下单"], "quick_order"):
        result["warnings"].append("没找到「一键下单」按钮，进不了订单页，抓不到观演人（请先选好场次/票档）")
        return
    if not grabber.wait_activity("order", 4.0):
        result["warnings"].append("点「一键下单」后没进入订单确认页（可能需要选座，或该票档暂无余票）")
        _back(grabber)
        return
    try:
        ui.refresh()
    except AdbError as exc:
        result["warnings"].append(f"订单页抓取界面失败：{str(exc).splitlines()[0]}")
        _back(grabber)
        return
    attendees = _collect_attendees(ui)
    if not attendees:
        result["warnings"].append("订单页没找到观演人 checkbox，请先在 App 里添加实名观演人")
    result["attendees"] = attendees
    _back(grabber)


def _collect_attendees(ui) -> List[Dict[str, Any]]:
    return [
        {"name": _attendee_name(ui, cb), "checked": bool(cb.checked)}
        for cb in ui.nodes
        if "checkbox" in (cb.rid or "")
    ]


def _attendee_name(ui, checkbox) -> str:
    """在 checkbox 同一行右侧找姓名，优先 rid 里带 name 的文本节点。"""
    height = max(40, checkbox.bounds[3] - checkbox.bounds[1])
    rows = [
        n
        for n in ui.nodes
        if n.text
        and "checkbox" not in (n.rid or "")
        and abs(n.center[1] - checkbox.center[1]) <= height
        and n.bounds[0] >= checkbox.bounds[0]
    ]
    if not rows:
        return ""
    rows.sort(key=lambda n: (0 if "name" in (n.rid or "") else 1, n.bounds[0]))
    return rows[0].text


def _back(grabber: Grabber) -> None:
    """返回键退回票档/详情页，避免把页面留在订单页。"""
    try:
        grabber.adb.key(4)
        time.sleep(0.8)
        if grabber.activity() == "order":
            grabber.adb.key(4)
            time.sleep(0.7)
    except AdbError:
        pass
