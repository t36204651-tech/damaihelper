# -*- coding: utf-8 -*-
"""大麦 H5 链接解析：从演出链接读出可选项（场次 / 票档）。

只用标准库：mtop 网关需要 _m_h5_tk cookie 参与签名，
所以第一次请求只为拿 cookie（令牌为空必然失败），第二次带签名才取数据。
任何失败都返回 {"ok": False, "error": ..., "hint": ...}，不抛异常。
"""

from __future__ import annotations

import hashlib
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

try:  # 包内导入
    from .mobile.grab import SOLDOUT_WORDS, normalize_date, normalize_time
except ImportError:  # 直接运行文件时兜底
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from scripts.mobile.grab import SOLDOUT_WORDS, normalize_date, normalize_time

API_URL = "https://mtop.damai.cn/h5/mtop.alibaba.damai.detail.getdetail/1.0/"
API_NAME = "mtop.alibaba.damai.detail.getdetail"
APP_KEY = "12574478"
TIMEOUT = 8
HINT = (
    "链接解析只是顺手取候选：大麦接口常因限流、登录态或分享渠道限制而失败，"
    "这并不影响抢票——在手机大麦里正常打开这个演出、停在详情页，点「从手机当前页面获取」就能读到票档/日期；"
    "实在读不到也可以直接开始抢票（按你预先选好的票档点）。"
)
USER_AGENT = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
)
ITEM_ID_RE = re.compile(r"(?:itemId|item_id|id)=(\d+)", re.I)
# 分享渠道（QQ/微信/App 分享）偶尔会被限制购票，表现为「该渠道不允许购票」这类返回
CHANNEL_WORDS = ("渠道", "不允许", "无权", "受限", "禁止", "风控")


def extract_item_id(url: str) -> str:
    """兼容 itemId=123 / id=123 / item.htm?id=123。"""
    if not url:
        return ""
    match = ITEM_ID_RE.search(str(url))
    return match.group(1) if match else ""


def canonical_url(url: str) -> str:
    """把 m.damai.cn 的分享链接换成官方详情页地址（分享参数全部丢掉）。"""
    item_id = extract_item_id(url)
    return f"https://detail.damai.cn/item.htm?id={item_id}" if item_id else ""


def _channel_blocked(*texts: Any) -> bool:
    blob = " ".join(str(t) for t in texts if t)
    return any(word in blob for word in CHANNEL_WORDS)


def _blocked_payload(item_id: str, reason: str = "") -> Dict[str, Any]:
    """渠道受限时的返回：说清楚原因 + 三条继续下去的路，别让用户卡在这。"""
    canon = f"https://detail.damai.cn/item.htm?id={item_id}"
    return {
        "ok": False,
        "blocked": True,
        "channel_blocked": True,
        "item_id": item_id,
        "canonical_url": canon,
        "error": "这个链接来自分享渠道（QQ / 微信 / App 分享），大麦限制该渠道直接购票，所以读不到票档和日期",
        "hint": (
            "不影响抢票，任选一种继续：\n"
            "1) 在手机大麦里搜这个演出，正常打开详情页；\n"
            "2) 手机停在详情页后点「从手机当前页面获取」，票档/日期直接从 App 里读；\n"
            f"3) 想在浏览器核对，把地址换成 {canon} 再打开。\n"
            "链接只用来生成候选，真正抢票是点手机页面——扫描失败也可以直接开始抢票。"
        ),
        "warnings": [str(reason)[:120]] if reason else [],
    }


def parse_link_options(url: str) -> Dict[str, Any]:
    item_id = extract_item_id(url)
    if not item_id:
        return {"ok": False, "error": "链接里没识别到演出 ID（形如 itemId=796123456789）", "hint": HINT}

    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    payload: Optional[Dict[str, Any]] = None
    last_error = ""
    for attempt in range(2):  # 最多两次：首次拿 cookie，第二次带签名
        token = _cookie_token(jar)
        try:
            payload = _request(opener, item_id, token)
        except Exception as exc:  # noqa: BLE001 - 网络类异常统一转成结构化错误
            return {"ok": False, "error": f"请求大麦接口失败：{exc}", "hint": HINT}
        ret_text = " ".join(str(x) for x in (payload.get("ret") or []))
        if "SUCCESS" in ret_text.upper():
            break
        last_error = f"大麦接口返回：{ret_text or '空响应'}"
        if attempt == 1:
            break

    ret_text = " ".join(str(x) for x in ((payload or {}).get("ret") or []))
    if "SUCCESS" not in ret_text.upper():
        if _channel_blocked(ret_text):
            return _blocked_payload(item_id, ret_text)
        return {"ok": False, "error": last_error or "大麦接口未返回成功状态", "hint": HINT}

    try:
        data = _parse_payload(payload or {}, item_id)
    except Exception as exc:  # noqa: BLE001 - 结构变化时给可读提示
        return {"ok": False, "error": f"解析接口数据失败：{exc}", "hint": HINT}
    if not data["sessions"] and not data["tiers"]:
        if _channel_blocked(data.get("error_msg")):
            return _blocked_payload(item_id, data.get("error_msg") or "")
        detail = data.get("error_msg") or "接口没有返回场次/票档（演出可能未开售或已下架）"
        return {"ok": False, "error": detail, "hint": HINT}
    return {"ok": True, **data}


def _cookie_token(jar: http.cookiejar.CookieJar) -> str:
    """签名 token 取 _m_h5_tk 的 _ 前缀部分。"""
    for cookie in jar:
        if cookie.name == "_m_h5_tk":
            return str(cookie.value).split("_")[0]
    return ""


def _request(opener, item_id: str, token: str) -> Dict[str, Any]:
    data_str = json.dumps({"itemId": str(item_id)}, separators=(",", ":"))
    stamp = str(int(time.time() * 1000))
    sign = hashlib.md5(f"{token}&{stamp}&{APP_KEY}&{data_str}".encode("utf-8")).hexdigest()
    query = urllib.parse.urlencode(
        {
            "jsv": "2.7.2",
            "appKey": APP_KEY,
            "t": stamp,
            "sign": sign,
            "api": API_NAME,
            "v": "1.0",
            "type": "originaljson",
            "dataType": "json",
            "data": data_str,
        }
    )
    request = urllib.request.Request(
        f"{API_URL}?{query}",
        headers={"User-Agent": USER_AGENT, "Referer": "https://m.damai.cn/", "Accept": "application/json"},
    )
    with opener.open(request, timeout=TIMEOUT) as response:
        body = response.read().decode("utf-8", "ignore")
    return json.loads(body)


def _parse_payload(payload: Dict[str, Any], item_id: str) -> Dict[str, Any]:
    data = payload.get("data") or {}
    item = data.get("item") or {}
    title = str(item.get("itemName") or item.get("name") or item.get("title") or "")
    performs = data.get("performBases") or item.get("performBases") or []
    skus = item.get("skuList") or data.get("skuList") or []

    sessions: List[Dict[str, Any]] = []
    for base in performs:
        begin = _fmt_time(base.get("performBegin"))
        end = _fmt_time(base.get("performEnd"))
        text = " - ".join(part for part in (begin, end) if part) or str(base.get("performName") or "")
        sessions.append(
            {
                "index": len(sessions),
                "text": text,
                "date": normalize_date(begin or text),
                "time": normalize_time(begin or text),
                "bounds": [],
                "sold_out": any(word in text for word in SOLDOUT_WORDS),
                "id": str(base.get("performId") or ""),
            }
        )

    tiers: List[Dict[str, Any]] = []
    seen = set()
    for sku in skus:
        name = str(sku.get("skuName") or sku.get("priceName") or "").strip()
        price = _to_number(sku.get("price"))
        if (name, price) in seen:
            continue
        seen.add((name, price))
        text = f"{name} {price}".strip() if price is not None else name
        tiers.append(
            {
                "index": len(tiers),
                "text": text,
                "price": price,
                "bounds": [],
                "sold_out": bool(sku.get("soldOut")) or any(word in text for word in SOLDOUT_WORDS),
                "id": str(sku.get("skuId") or ""),
            }
        )

    for items in (sessions, tiers):
        items.sort(key=lambda it: 1 if it.get("sold_out") else 0)
        for i, entry in enumerate(items):
            entry["index"] = i

    return {
        "source": "link",
        "item_id": item_id,
        "title": title,
        "error_msg": str(data.get("errorMsg") or ""),
        "sessions": sessions,
        "tiers": tiers,
        "attendees": [],
        "warnings": [] if performs or skus else ["接口没有返回 performBases/skuList，可能需要登录态"],
    }


def _fmt_time(value: Any) -> str:
    """接口里的时间可能是毫秒时间戳，也可能是 '2027-01-01 19:30' 这类字符串。"""
    if value in (None, ""):
        return ""
    text = str(value).strip()
    if text.isdigit() and len(text) >= 12:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(int(text) / 1000))
    return text.replace("T", " ")


def _to_number(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number == int(number) else number
