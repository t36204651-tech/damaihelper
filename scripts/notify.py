# coding: utf-8
"""抢票结果通知：本机提示音 + 可选 webhook（企业微信 / 钉钉 / Server酱 / Bark / 自定义）。

约定：
- 只在「到了支付页」「抢票失败」「遇到验证码」这几种结果时通知，抢的过程中不打扰
- 通知是旁路：内部任何异常都吞掉，绝不影响抢票主流程
- 默认只响提示音；webhook 需要用户在设置里自己打开并填地址
"""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict

DEFAULT_NOTIFY: Dict[str, Any] = {
    "enable": True,
    "sound": True,
    "webhook": {"enable": False, "type": "wecom", "url": ""},
}

# 网页下拉里展示的渠道名
WEBHOOK_TYPES = {
    "wecom": "企业微信群机器人",
    "dingtalk": "钉钉群机器人",
    "serverchan": "Server酱（微信推送）",
    "bark": "Bark（iPhone 推送）",
    "custom": "自定义（POST JSON）",
}


def normalize(raw: Any) -> Dict[str, Any]:
    """把配置里五花八门的写法规整成一个稳定结构。"""
    cfg: Dict[str, Any] = {
        "enable": True,
        "sound": True,
        "webhook": {"enable": False, "type": "wecom", "url": ""},
    }
    if not isinstance(raw, dict):
        return cfg
    cfg["enable"] = bool(raw.get("enable", True))
    cfg["sound"] = bool(raw.get("sound", True))
    hook = raw.get("webhook")
    if isinstance(hook, dict):
        kind = str(hook.get("type") or "wecom").strip().lower()
        cfg["webhook"] = {
            "enable": bool(hook.get("enable", False)),
            "type": kind if kind in WEBHOOK_TYPES else "wecom",
            "url": str(hook.get("url") or "").strip(),
        }
    return cfg


def play_sound(ok: bool = True) -> bool:
    """响一声：成功是三短一长，失败是两声低音。非 Windows 退化为终端响铃。"""
    try:
        import winsound
    except Exception:  # noqa: BLE001 - 非 Windows 没有 winsound
        try:
            sys.stdout.write("\a")
            sys.stdout.flush()
        except Exception:  # noqa: BLE001
            pass
        return False

    notes = (
        [(880, 150), (0, 70), (880, 150), (0, 70), (1245, 420)]
        if ok
        else [(520, 260), (0, 120), (392, 460)]
    )
    try:
        for freq, dur in notes:
            if freq:
                winsound.Beep(freq, dur)
            else:
                time.sleep(dur / 1000.0)
        return True
    except Exception:  # noqa: BLE001 - 部分环境禁用了 Beep
        return False


def _payload(kind: str, title: str, content: str, ok: bool) -> Dict[str, Any]:
    text = f"{title}\n{content}".strip()
    if kind in ("wecom", "dingtalk"):
        return {"msgtype": "text", "text": {"content": text}}
    if kind == "serverchan":
        return {"title": title, "desp": content}
    if kind == "bark":
        return {
            "title": title,
            "body": content,
            "group": "大麦抢票",
            "level": "timeSensitive" if ok else "active",
        }
    return {"title": title, "content": content, "ok": ok}


def _post(url: str, payload: Dict[str, Any]) -> str:
    """POST 一个 JSON；返回空字符串表示成功，否则返回人话错误。"""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read(400).decode("utf-8", "replace")
        # 企微/钉钉失败时 HTTP 仍是 200，但 body 里 errcode != 0
        try:
            data = json.loads(raw)
        except ValueError:
            return ""
        code = data.get("errcode", data.get("code", 0))
        if isinstance(code, int) and code != 0:
            return f"渠道返回错误码 {code}：{data.get('errmsg') or data.get('message') or raw[:120]}"
        return ""
    except urllib.error.HTTPError as exc:
        return f"HTTP {exc.code}：{exc.reason}"
    except urllib.error.URLError as exc:
        return f"连不上推送地址：{exc.reason}"
    except Exception as exc:  # noqa: BLE001
        return f"推送失败：{exc}"


def send_webhook(notify_cfg: Any, title: str, content: str, ok: bool = True) -> str:
    """同步发一条 webhook；返回空字符串表示成功或未开启。"""
    hook = normalize(notify_cfg)["webhook"]
    if not hook["enable"]:
        return ""
    if not hook["url"]:
        return "已开启 webhook 但没填地址"
    return _post(hook["url"], _payload(hook["type"], title, content, ok))


def notify_result(
    notify_cfg: Any,
    ok: bool,
    title: str,
    content: str = "",
    blocking: bool = False,
) -> None:
    """抢票结果通知（默认异步，绝不阻塞抢票线程）。"""
    cfg = normalize(notify_cfg)
    if not cfg["enable"]:
        return

    def _run() -> None:
        if cfg["sound"]:
            play_sound(ok)
        err = send_webhook(cfg, title, content, ok)
        if err:
            print(f"[通知] 推送失败：{err}", flush=True)

    if blocking:
        _run()
    else:
        threading.Thread(target=_run, name="notify", daemon=True).start()


# ---------------- 持续响铃（到支付页后直到你确认） ----------------
_alarm_lock = threading.Lock()
_alarm_stop = threading.Event()
_alarm_active = False


def start_alarm(notify_cfg: Any, title: str, content: str, seconds: int = 30, interval: float = 2.5) -> bool:
    """到支付页后持续响铃，直到用户点「我知道了」或超时。

    只在成功路径调用：付款窗口通常只有几分钟，单次提示音很容易被错过。
    """
    global _alarm_active
    cfg = normalize(notify_cfg)
    if not cfg["enable"] or not cfg["sound"]:
        return False
    with _alarm_lock:
        if _alarm_active:
            return False
        _alarm_active = True
        _alarm_stop.clear()

    def _run() -> None:
        global _alarm_active
        started = time.time()
        reminded = False
        try:
            while not _alarm_stop.is_set():
                if time.time() - started >= seconds:
                    break
                play_sound(True)
                if not reminded and time.time() - started >= seconds / 2:
                    reminded = True
                    send_webhook(cfg, f"（再提醒一次）{title}", content, ok=True)
                _alarm_stop.wait(interval)
        finally:
            with _alarm_lock:
                _alarm_active = False

    threading.Thread(target=_run, name="notify-alarm", daemon=True).start()
    return True


def stop_alarm() -> bool:
    """用户点「我知道了」：立刻停止响铃。"""
    _alarm_stop.set()
    return True


def alarm_running() -> bool:
    return _alarm_active


def test(notify_cfg: Any) -> Dict[str, Any]:
    """设置页「试一下通知」：同步返回每一项的结果，方便小白判断配没配对。"""
    cfg = normalize(notify_cfg)
    hook = cfg["webhook"]
    result: Dict[str, Any] = {
        "ok": True,
        "enable": cfg["enable"],
        "sound": False,
        "webhook_enabled": bool(hook["enable"]),
        "webhook_type": hook["type"],
        "message": "",
        "error": "",
    }
    if not cfg["enable"]:
        result.update(ok=False, error="通知总开关是关的")
        return result

    if cfg["sound"]:
        result["sound"] = play_sound(True)

    if hook["enable"]:
        if not hook["url"]:
            result.update(ok=False, error="已开启 webhook，但地址是空的")
            return result
        err = send_webhook(
            cfg,
            "【测试】大麦抢票通知已连通",
            f"看到这条说明配置成功。\n渠道：{WEBHOOK_TYPES.get(hook['type'], hook['type'])}",
            ok=True,
        )
        if err:
            result.update(ok=False, error=err)
            return result
        result["message"] = f"提示音与{WEBHOOK_TYPES.get(hook['type'], '推送')}都已触发"
    else:
        result["message"] = "提示音已响；webhook 还没开启" if cfg["sound"] else "通知已开启，但提示音和 webhook 都没开"
    return result
