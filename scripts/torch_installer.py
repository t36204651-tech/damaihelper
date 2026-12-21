# coding: utf-8
"""一键部署 PyTorch：真的调用 pip 安装，日志实时回传给网页。

小白不需要知道 wheel、index-url、cu121 是什么，只需要点一个按钮：
- 有 NVIDIA 显卡 → 装 CUDA 版（加速明显，但要下载约 2.6 GB）
- 没显卡 / 不确定 → 装 CPU 版（约 220 MB，够用）
装完再补 ultralytics（YOLO），整个识别功能就齐了。
"""

from __future__ import annotations

import codecs
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
LOG_FILE = ROOT / "logs" / "torch_install.log"

# 官方轮子源（CPU 版也能从清华镜像装，作为失败后的兜底）
INDEX_CPU = "https://download.pytorch.org/whl/cpu"
INDEX_CUDA = {
    "cu121": "https://download.pytorch.org/whl/cu121",
    "cu124": "https://download.pytorch.org/whl/cu124",
    "cu126": "https://download.pytorch.org/whl/cu126",
    "cu128": "https://download.pytorch.org/whl/cu128",
}
MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"

FLAVOR_LABEL = {
    "auto": "自动选择",
    "cpu": "CPU 版",
    "cu121": "CUDA 12.1 版",
    "cu124": "CUDA 12.4 版",
    "cu126": "CUDA 12.6 版",
    "cu128": "CUDA 12.8 版",
}
SIZE_HINT = {
    "cpu": "约 220 MB",
    "cu121": "约 2.6 GB",
    "cu124": "约 2.6 GB",
    "cu126": "约 2.6 GB",
    "cu128": "约 2.6 GB",
}


def _has_nvidia_gpu() -> bool:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return out.returncode == 0 and bool(out.stdout.strip())
    except Exception:  # noqa: BLE001
        return False


def torch_installed() -> Dict[str, Any]:
    """在子进程里问一遍，避免主进程的 import 缓存影响判断。"""
    try:
        out = subprocess.run(
            [sys.executable, "-c", "import torch;print(torch.__version__)"],
            capture_output=True,
            text=True,
            timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if out.returncode == 0 and out.stdout.strip():
            return {"installed": True, "version": out.stdout.strip()}
    except Exception:  # noqa: BLE001
        pass
    return {"installed": False, "version": ""}


_WHEEL_CACHE: Dict[str, "tuple[float, bool]"] = {}


def wheel_available(index_url: str, timeout: int = 30) -> bool:
    """问 pip：这个源里有没有适配当前 Python 的 torch（只解析元数据，不下载）。"""
    now = time.time()
    hit = _WHEEL_CACHE.get(index_url)
    if hit and now - hit[0] < 600:
        return hit[1]
    ok = False
    try:
        out = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--dry-run",
                "--no-deps",
                "torch",
                "--index-url",
                index_url,
                "--timeout",
                str(timeout),
            ],
            capture_output=True,
            text=True,
            timeout=timeout + 30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        ok = out.returncode == 0
    except Exception:  # noqa: BLE001
        ok = False
    _WHEEL_CACHE[index_url] = (now, ok)
    return ok


def detect_plan(flavor: str = "auto") -> Dict[str, Any]:
    """决定装哪个版本，并给出人能看懂的说明。

    关键点：不同 Python 版本可用的 torch 轮子不一样（例如 3.14 没有 cu121/cu124），
    所以先用 pip --dry-run 探一遍，选一个「真的装得上」的源，避免下到一半才报错。
    """
    wanted = str(flavor or "auto").lower()
    gpu = _has_nvidia_gpu()
    checked: List[str] = []
    available = True
    suggest = ""

    if wanted in ("", "auto"):
        order = (["cu128", "cu126", "cu121", "cu124"] if gpu else []) + ["cpu"]
        chosen = ""
        for cand in order:
            if wheel_available(INDEX_CUDA.get(cand, INDEX_CPU)):
                chosen = cand
                break
            checked.append(cand)
        if not chosen:
            chosen = "cpu"
            available = False
        reason = (
            f"检测到 NVIDIA 显卡，装 {FLAVOR_LABEL.get(chosen, chosen)} 跑得更快"
            if chosen.startswith("cu")
            else ("没检测到 NVIDIA 显卡，装 CPU 版就够用" if not gpu else "CUDA 版没有适配当前 Python 的包，自动改用 CPU 版")
        )
        if checked and chosen.startswith("cu"):
            reason += f"（已跳过不适配的 {'/'.join(checked)}）"
    else:
        chosen = wanted if wanted in INDEX_CUDA else "cpu"
        reason = f"按你的选择装 {FLAVOR_LABEL.get(chosen, chosen)}"
        index_url = INDEX_CUDA.get(chosen, INDEX_CPU)
        if not wheel_available(index_url):
            available = False
            for cand in ("cpu", "cu126", "cu128", "cu121"):
                if cand == chosen:
                    continue
                if wheel_available(INDEX_CUDA.get(cand, INDEX_CPU)):
                    suggest = cand
                    reason += f"；但它没有适配当前 Python 的包，建议改用 {FLAVOR_LABEL.get(cand, cand)}"
                    break

    index_url = INDEX_CUDA.get(chosen, INDEX_CPU)
    return {
        "flavor": chosen,
        "requested": wanted,
        "label": FLAVOR_LABEL.get(chosen, chosen),
        "index_url": index_url,
        "gpu_detected": gpu,
        "size_hint": SIZE_HINT.get(chosen, "未知大小"),
        "reason": reason,
        "available": available,
        "checked": checked,
        "suggest_flavor": suggest,
        "suggest_label": FLAVOR_LABEL.get(suggest, "") if suggest else "",
        "python": sys.executable,
        "python_version": sys.version.split()[0],
    }


def preflight(plan: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """装之前先体检：pip 在不在、磁盘够不够、能不能连上源。"""
    plan = plan or detect_plan("auto")
    items = []

    items.append(
        {
            "key": "python",
            "label": "Python 解释器",
            "ok": True,
            "value": f"{plan['python']}（{plan['python_version']}）",
            "hint": "",
        }
    )

    pip_ok, pip_value = False, ""
    try:
        out = subprocess.run(
            [sys.executable, "-m", "pip", "--version"],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        pip_ok = out.returncode == 0
        pip_value = (out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr).strip() else ""
    except Exception as exc:  # noqa: BLE001
        pip_value = str(exc)
    items.append(
        {
            "key": "pip",
            "label": "pip 包管理器",
            "ok": pip_ok,
            "value": pip_value or "不可用",
            "hint": "" if pip_ok else f"先执行：{plan['python']} -m ensurepip --upgrade",
        }
    )

    items.append(
        {
            "key": "wheel",
            "label": "安装包可用性",
            "ok": bool(plan.get("available", True)),
            "value": (
                f"{plan['label']} 有适配 Python {plan['python_version']} 的包"
                if plan.get("available", True)
                else f"{plan['label']} 没有适配 Python {plan['python_version']} 的包"
            ),
            "hint": ""
            if plan.get("available", True)
            else (
                f"会改用 {plan['suggest_label']}"
                if plan.get("suggest_label")
                else "没有可用版本：可先升级 Python 或换台电脑"
            ),
        }
    )

    need_mb = 3800 if plan["flavor"].startswith("cu") else 700
    try:
        free_mb = shutil.disk_usage(str(ROOT)).free // (1024 * 1024)
        disk_ok = free_mb >= need_mb
    except Exception:  # noqa: BLE001
        free_mb, disk_ok = -1, True
    items.append(
        {
            "key": "disk",
            "label": "磁盘空间",
            "ok": disk_ok,
            "value": f"剩余 {free_mb} MB（建议 ≥ {need_mb} MB）" if free_mb >= 0 else "无法读取",
            "hint": "" if disk_ok else "清理一些空间再装，CUDA 版体积比较大",
        }
    )

    net_ok, net_value = False, ""
    host = "download.pytorch.org"
    try:
        with socket.create_connection((host, 443), timeout=4):
            net_ok, net_value = True, f"{host}:443 可访问"
    except Exception as exc:  # noqa: BLE001
        net_value = f"连不上 {host}（{exc.__class__.__name__}），将尝试国内镜像"
    items.append(
        {
            "key": "network",
            "label": "下载源连通性",
            "ok": net_ok,
            "value": net_value,
            "hint": "" if net_ok else "若一直失败，可先开代理，或改用 CPU 版从清华镜像安装",
        }
    )

    return {
        "ok": all(i["ok"] for i in items if i["key"] in ("python", "pip", "disk")),
        "items": items,
        "failed": [i["key"] for i in items if not i["ok"]],
        "plan": plan,
    }


def _noise(line: str) -> bool:
    """过滤 pip 的进度条碎片，只保留有信息量的输出。"""
    if len(line) < 4:
        return True
    if re.match(r"^\s*\d+%\s*\|", line):
        return True
    if re.fullmatch(r"[\s\-\\|/\[\]#\.\d%]+", line):
        return True
    if re.fullmatch(r"\s*\d+(\.\d+)?\s*(kB|MB|GB)/s.*", line):
        return True
    return False


def _run_stream(
    cmd: list,
    log_cb: Callable[[str, str], None],
    phase_label: str,
    stop_event: Optional[threading.Event] = None,
) -> int:
    """执行命令并逐行回传输出；返回退出码（130 = 用户中途停止）。"""
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env.setdefault("PYTHONIOENCODING", "utf-8")

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        log_cb("ERROR", f"{phase_label} 启动失败：{exc}")
        return 1

    chunks: "queue.Queue[Optional[bytes]]" = queue.Queue()

    def _reader() -> None:
        try:
            while True:
                data = proc.stdout.read(4096) if proc.stdout else b""
                if not data:
                    break
                chunks.put(data)
        finally:
            chunks.put(None)

    threading.Thread(target=_reader, name="pip-reader", daemon=True).start()

    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    pending = ""
    started = time.time()
    fh = None
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        fh = LOG_FILE.open("a", encoding="utf-8")
        fh.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} {phase_label} =====\n{' '.join(cmd)}\n")
        fh.flush()
    except OSError:
        fh = None

    def _close_log(exit_code: int) -> None:
        if not fh:
            return
        try:
            fh.write(f"---- 退出码 {exit_code}，用时 {time.time() - started:.1f}s ----\n")
            fh.close()
        except OSError:
            pass

    while True:
        if stop_event is not None and stop_event.is_set():
            try:
                proc.kill()
            except OSError:
                pass
            _close_log(130)
            log_cb("WARNING", "已按你的要求停止安装")
            return 130
        try:
            chunk = chunks.get(timeout=0.5)
        except queue.Empty:
            continue
        if chunk is None:
            break
        pending += decoder.decode(chunk)
        parts = re.split(r"[\r\n]+", pending)
        pending = parts.pop()
        for raw in parts:
            line = raw.strip()
            if not line:
                continue
            if fh:
                try:
                    fh.write(line + "\n")
                except OSError:
                    pass
            if _noise(line):
                continue
            # pip 会把文件名里的 + 编码成 %2B，读起来别扭
            pretty = line.replace("%2B", "+").replace("%2b", "+")
            log_cb("INFO", f"[{phase_label}] {pretty[:240]}")

    code = proc.wait()
    _close_log(code)
    return code


def install(
    plan: Dict[str, Any],
    log_cb: Callable[[str, str], None],
    progress_cb: Optional[Callable[[int, str], None]] = None,
    stop_event: Optional[threading.Event] = None,
) -> int:
    """按方案安装 torch / torchvision，再补 ultralytics。返回 0 成功。"""
    py = sys.executable
    flavor = plan["flavor"]
    index_url = plan["index_url"]

    def progress(value: int, text: str) -> None:
        if progress_cb:
            try:
                progress_cb(value, text)
            except Exception:  # noqa: BLE001
                pass

    # 从 pip 输出里推断进度：下载/安装/收尾各给一个大致位置，避免长时间停在 5%
    state = {"value": 0}

    def hook(level: str, msg: str) -> None:
        log_cb(level, msg)
        low = msg.lower()
        nxt = state["value"]
        if "downloading torch" in low or "downloading torchvision" in low:
            nxt = max(nxt, 25)
        elif "installing collected packages" in low:
            nxt = max(nxt, 80)
        elif "successfully installed" in low:
            nxt = max(nxt, 92)
        if nxt > state["value"]:
            state["value"] = nxt
            progress(nxt, "正在安装依赖…")

    # 选的版本在当前 Python 上装不了：自动换一个能装的，别让用户对着报错发愣
    if not plan.get("available", True):
        alt = plan.get("suggest_flavor") or ""
        if alt:
            log_cb(
                "WARNING",
                f"{plan['label']} 没有适配 Python {plan['python_version']} 的安装包，"
                f"已自动改用 {FLAVOR_LABEL.get(alt, alt)}",
            )
            flavor = alt
            index_url = INDEX_CUDA.get(alt, INDEX_CPU)
        else:
            log_cb("ERROR", "没有可用的 torch 安装包：请先升级 Python 或换一台电脑")
            return 1

    current = torch_installed()
    if current["installed"]:
        log_cb("SYSTEM", f"本机已有 PyTorch {current['version']}，跳过安装，直接补 ultralytics")
    else:
        progress(5, "准备下载 PyTorch…")
        base = [py, "-m", "pip", "install", "--upgrade", "--no-input", "torch", "torchvision"]
        if flavor == "cpu":
            # CPU 版：官方 CPU 源失败时退回清华镜像（PyPI 上的 Windows torch 就是 CPU 版）
            log_cb("SYSTEM", f"开始安装 CPU 版（{plan['size_hint']}），首次会下载较多文件，请耐心等待…")
            code = _run_stream(base + ["--index-url", index_url, "--timeout", "60"], hook, "torch", stop_event)
            if code != 0 and (stop_event is None or not stop_event.is_set()):
                log_cb("WARNING", "官方源没装成功，改从清华镜像重试（换源不影响结果）")
                progress(20, "换用国内镜像重试…")
                code = _run_stream(base + ["-i", MIRROR, "--timeout", "60"], hook, "torch(镜像)", stop_event)
        else:
            log_cb("SYSTEM", f"开始安装 {FLAVOR_LABEL.get(flavor, flavor)}（{plan['size_hint']}），下载较久，别关窗口…")
            code = _run_stream(base + ["--index-url", index_url, "--timeout", "300"], hook, "torch(cuda)", stop_event)
            if code != 0 and (stop_event is None or not stop_event.is_set()):
                log_cb("WARNING", "CUDA 版失败：可能是网络或显卡驱动不匹配。可改用 CPU 版（功能一样，速度慢些）")

        if code != 0:
            return code or 1

        check = torch_installed()
        if not check["installed"]:
            log_cb("ERROR", "pip 显示完成，但 import torch 仍然失败，请看上面的输出")
            return 1
        log_cb("SUCCESS", f"PyTorch {check['version']} 安装成功")
        progress(max(state["value"], 70), "PyTorch 装好了，继续装 ultralytics…")

    # YOLO 依赖：ultralytics 会带上 numpy/opencv 等
    log_cb("SYSTEM", "开始安装 ultralytics（YOLO 引擎）…")
    code = _run_stream(
        [py, "-m", "pip", "install", "--upgrade", "--no-input", "ultralytics", "-i", MIRROR, "--timeout", "60"],
        hook,
        "ultralytics",
        stop_event,
    )
    if code != 0:
        log_cb("ERROR", "ultralytics 安装失败；可稍后重试，或先手动执行 pip install ultralytics")
        return code

    progress(100, "全部装好了")
    return 0
