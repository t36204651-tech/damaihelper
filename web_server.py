# coding: utf-8
"""DamaiHelper Web 控制中心：静态资源 + REST API。

API 契约（web/index.html 与 web-ui Ant Design 共用）：
  GET  /api/config
  POST /api/config
  POST /api/ticket/start
  POST /api/ticket/stop
  POST /api/ticket/reset
  GET  /api/ticket/logs?offset=0
  GET  /api/ticket/status?offset=0
  POST /api/dependencies/install
  GET  /api/dependencies/report
  POST /api/options/scan
  POST /api/options/link
  POST /api/options/saletime
  GET  /api/time/status
  POST /api/time/sync
  POST /api/env/check
  POST /api/notify/test
  POST /api/logs/clean
  GET  /api/health
  GET  /api/ai/status
  POST /api/ai/load
  POST /api/ai/detect
  POST /api/ai/slider
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import sys
import threading
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse, unquote

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.config_manager import (  # noqa: E402
    ConfigError,
    load_config,
    resolve_backend,
    resolve_mobile_params,
    save_config,
)
from scripts.device_probe import environment_report  # noqa: E402
from scripts.mock_dependency_manager import build_report, default_dependencies  # noqa: E402
from scripts.task_runner import runner  # noqa: E402
from scripts.scheduler import scheduler  # noqa: E402
from scripts.yolo_engine import engine as yolo_engine  # noqa: E402
from scripts import mobile_backend  # noqa: E402
from scripts import damai_web, mobile_options  # noqa: E402

PORT = 8765
WEB_UI_DIST = ROOT / "web-ui" / "dist"
LEGACY_WEB = ROOT / "web"


def _deep_merge_dict(base: Any, extra: Any) -> Dict[str, Any]:
    """把 extra 递归合并进 base（用于「本次请求只覆盖部分字段」）。"""
    out: Dict[str, Any] = dict(base or {}) if isinstance(base, dict) else {}
    for key, value in (extra or {}).items() if isinstance(extra, dict) else []:
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge_dict(out[key], value)
        else:
            out[key] = value
    return out


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


_URL_RE = re.compile(r"https?://[^\s\u4e00-\u9fff\"'<>]+")


def _extract_url(text: Any) -> str:
    """从「复制这段文字打开大麦」这类分享口令里抽出真正的链接。"""
    raw = str(text or "").strip()
    if not raw:
        return ""
    match = _URL_RE.search(raw)
    if not match:
        return raw
    return match.group(0).rstrip("，。、,;)）】」》")


def _read_json_body(handler: SimpleHTTPRequestHandler) -> Tuple[Optional[Any], Optional[str]]:
    length = int(handler.headers.get("Content-Length", 0) or 0)
    raw = handler.rfile.read(length) if length > 0 else b""
    if not raw:
        return {}, None
    try:
        return json.loads(raw.decode("utf-8")), None
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"无效 JSON: {exc}"


class DashboardHTTPRequestHandler(SimpleHTTPRequestHandler):
    """静态站点 + /api/* 路由。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    # ---- CORS / helpers -------------------------------------------------
    def _send_cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json_response(self, status: int, payload: Any) -> None:
        body = _json_bytes(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_cors()
        self.end_headers()
        self.wfile.write(body)

    def _text_response(self, status: int, text: str, content_type: str = "text/plain; charset=utf-8") -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._send_cors()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(200)
        self._send_cors()
        self.end_headers()

    # ---- routing --------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path if parsed.path != "/" else "/"
        # 规范化：去掉末尾斜杠（根路径除外）
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/")

        if path.startswith("/api/"):
            return self._handle_api_get(path, parsed)

        # 优先 Ant Design 构建产物，其次旧版 web/index.html
        if path in ("/", "/dashboard", "/app"):
            if (WEB_UI_DIST / "index.html").exists():
                return self._serve_file(WEB_UI_DIST / "index.html")
            self.path = "/web/index.html"
            return super().do_GET()

        # SPA 静态资源：/assets/* 从 web-ui/dist 提供
        if path.startswith("/assets/") and WEB_UI_DIST.exists():
            candidate = (WEB_UI_DIST / path.lstrip("/")).resolve()
            if str(candidate).startswith(str(WEB_UI_DIST.resolve())) and candidate.is_file():
                return self._serve_file(candidate)

        # 旧版兼容
        if path.startswith("/web/"):
            return super().do_GET()

        # Ant Design SPA fallback（history 路由）
        if (WEB_UI_DIST / "index.html").exists() and not path.startswith("/api"):
            # 尝试 dist 下真实文件
            candidate = (WEB_UI_DIST / unquote(path.lstrip("/"))).resolve()
            if str(candidate).startswith(str(WEB_UI_DIST.resolve())) and candidate.is_file():
                return self._serve_file(candidate)
            return self._serve_file(WEB_UI_DIST / "index.html")

        return super().do_GET()

    def _serve_file(self, file_path: Path) -> None:
        if not file_path.is_file():
            self._json_response(404, {"status": "error", "message": "not found"})
            return
        content_type, _ = mimetypes.guess_type(str(file_path))
        content_type = content_type or "application/octet-stream"
        data = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self._send_cors()
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if not path.startswith("/api/"):
            self._json_response(404, {"status": "error", "message": "not found"})
            return
        self._handle_api_post(path)

    def _handle_api_get(self, path: str, parsed) -> None:
        if path == "/api/health":
            self._json_response(
                200,
                {
                    "status": "ok",
                    "service": "damaihelper-web",
                    "busy": runner.is_busy(),
                    "task": runner.get_status(0),
                },
            )
            return

        if path == "/api/config":
            try:
                cfg = load_config()
                self._json_response(200, cfg)
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"status": "error", "message": str(exc)})
            return

        if path in ("/api/ticket/logs", "/api/ticket/status"):
            query = parse_qs(parsed.query)
            try:
                offset = int((query.get("offset") or ["0"])[0])
            except ValueError:
                offset = 0
            snap = runner.get_status(offset)
            # 兼容旧前端字段
            self._json_response(
                200,
                {
                    "status": snap["status"],
                    "progress": snap["progress"],
                    "logs": snap["logs"],
                    "task_type": snap.get("task_type"),
                    "task_id": snap.get("task_id"),
                    "message": snap.get("message"),
                    "total_logs": snap.get("total_logs"),
                    "offset": snap.get("offset"),
                    "busy": snap.get("busy"),
                    "meta": snap.get("meta") or {},
                    "server_time": time.time(),
                },
            )
            return

        if path == "/api/dependencies/report":
            try:
                cfg = load_config()
                packages = list((cfg.get("dependencies") or {}).get("packages") or default_dependencies())
                report = build_report(packages)
                self._text_response(200, report)
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"status": "error", "message": str(exc)})
            return

        if path == "/api/ai/status":
            try:
                payload = {
                    "status": "ok",
                    "engine": yolo_engine.status(),
                    "environment": environment_report(),
                }
                self._json_response(200, payload)
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"status": "error", "message": str(exc)})
            return

        # ---- PyTorch 一键部署：先给方案与预检，再真正安装 ----------------
        if path == "/api/ai/install/plan":
            from scripts import torch_installer

            flavor = (parse_qs(parsed.query).get("flavor") or ["auto"])[0]
            try:
                plan = torch_installer.detect_plan(flavor)
                check = torch_installer.preflight(plan)
                self._json_response(200, {"ok": True, "plan": plan, "preflight": check})
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"ok": False, "error": str(exc)})
            return

        # ---- 手机端（ADB）------------------------------------------------
        if path == "/api/device/status":
            try:
                cfg = load_config()
                payload = {
                    "status": "ok",
                    "backend": resolve_backend(cfg),
                    "device": mobile_backend.device_status(resolve_mobile_params(cfg)),
                }
                self._json_response(200, payload)
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"status": "error", "message": str(exc)})
            return

        if path == "/api/device/shot":
            query = parse_qs(parsed.query)
            target = (query.get("path") or [""])[0]
            try:
                file_path = mobile_backend.resolve_artifact(target)
            except ValueError as exc:
                self._json_response(400, {"status": "error", "message": str(exc)})
                return
            if not file_path:
                self._json_response(404, {"status": "error", "message": "暂无截图"})
                return
            self._serve_file(file_path)
            return

        if path == "/api/device/artifacts":
            try:
                self._json_response(200, {"status": "ok", "items": mobile_backend.list_artifacts()})
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"status": "error", "message": str(exc)})
            return

        if path == "/api/time/status":
            try:
                cfg = load_config()
                payload = mobile_backend.time_status(resolve_mobile_params(cfg))
                self._json_response(200, payload)
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"ok": False, "error": str(exc)})
            return

        # ---- 最近战绩 / 预约状态 -----------------------------------------
        if path == "/api/runs":
            limit = 5
            try:
                limit = int((parse_qs(parsed.query).get("limit") or ["5"])[0])
            except (TypeError, ValueError):
                limit = 5
            from scripts import run_log

            self._json_response(
                200,
                {"ok": True, "items": run_log.recent(max(1, min(50, limit))), "stats": run_log.stats()},
            )
            return

        if path == "/api/schedule/status":
            self._json_response(200, {"ok": True, **scheduler.status()})
            return

        self._json_response(404, {"status": "error", "message": f"unknown endpoint: {path}"})

    def _handle_api_post(self, path: str) -> None:
        body, err = _read_json_body(self)
        if err:
            self._json_response(400, {"status": "error", "message": err})
            return

        if path == "/api/config":
            try:
                if not isinstance(body, dict):
                    raise ConfigError("请求体必须是 JSON 对象")
                target = save_config(body)
                self._json_response(
                    200,
                    {
                        "status": "success",
                        "message": "配置保存成功",
                        "path": str(target),
                    },
                )
            except ConfigError as exc:
                self._json_response(400, {"status": "error", "message": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"status": "error", "message": str(exc)})
            return

        if path == "/api/ticket/start":
            # 可选：请求体直接带配置覆盖；否则用磁盘配置
            backend = None
            override = body if isinstance(body, dict) and body else None
            dry_run = True
            if isinstance(body, dict):
                if "backend" in body:
                    backend = str(body.get("backend") or "").lower() or None
                if "dry_run" in body:
                    dry_run = bool(body.get("dry_run"))
                # backend / dry_run 不是配置字段，去掉后再决定是否覆盖配置
                override = {k: v for k, v in body.items() if k not in ("dry_run", "backend")} or None

            if override:
                try:
                    # 注意：请求体只是「本次覆盖」，必须深合并进现有配置，
                    # 否则传一个字段就会把 adb 路径、设备序列号等设置整份冲掉
                    merged = _deep_merge_dict(load_config(), override)
                    save_config(merged)
                    config = load_config()
                except ConfigError as exc:
                    self._json_response(400, {"status": "error", "message": str(exc)})
                    return
            else:
                config = load_config()

            result = runner.start_ticket(config=config, dry_run=dry_run, backend=backend)
            status_code = 200 if result.get("status") == "started" else 409
            if result.get("code") in ("missing_event_url", "bad_backend"):
                status_code = 400
            self._json_response(status_code, result)
            return

        if path == "/api/ticket/stop":
            result = runner.stop()
            self._json_response(200, result)
            return

        if path == "/api/ticket/reset":
            # 一键清除：停掉在跑的任务，并把状态/进度/日志清回空闲
            result = runner.reset()
            self._json_response(200, result)
            return

        if path == "/api/dependencies/install":
            packages = []
            if isinstance(body, dict):
                packages = body.get("packages") or []
            result = runner.start_dependency_install(packages=list(packages))
            status_code = 200 if result.get("status") == "started" else 409
            if result.get("code") == "empty_packages":
                status_code = 400
            self._json_response(status_code, result)
            return

        if path == "/api/ai/install":
            flavor = "auto"
            if isinstance(body, dict):
                flavor = str(body.get("flavor") or "auto")
            result = runner.start_torch_install(flavor)
            self._json_response(200 if result.get("status") == "started" else 409, result)
            return

        if path == "/api/ai/load":
            allow_download = True
            device = None
            if isinstance(body, dict):
                allow_download = bool(body.get("allow_download", True))
                device = body.get("device")
            if device:
                yolo_engine.device_pref = str(device)
            try:
                status = yolo_engine.ensure_loaded(allow_download=allow_download)
                self._json_response(200, {"status": "ok", "engine": status})
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"status": "error", "message": str(exc)})
            return

        if path == "/api/ai/detect":
            if not isinstance(body, dict):
                self._json_response(400, {"status": "error", "message": "需要 JSON 对象"})
                return
            image = body.get("image")
            conf = body.get("conf")
            try:
                result = yolo_engine.detect(image=image, conf=conf)
                self._json_response(200, {"status": "ok", **result})
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"status": "error", "message": str(exc)})
            return

        if path == "/api/ai/slider":
            image = None
            if isinstance(body, dict):
                image = body.get("image")
            try:
                result = yolo_engine.solve_slider(image=image)
                self._json_response(200, {"status": "ok", **result})
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"status": "error", "message": str(exc)})
            return

        if path == "/api/device/probe":
            try:
                cfg = load_config()
                result = mobile_backend.probe(resolve_mobile_params(cfg))
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"status": "error", "message": str(exc)})
                return
            self._json_response(200 if result.get("ok") else 500, result)
            return

        # ---- 时间校准 / 一键体检 -----------------------------------------
        if path == "/api/time/sync":
            try:
                cfg = load_config()
                result = mobile_backend.time_status(resolve_mobile_params(cfg))
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"ok": False, "error": str(exc)})
                return
            self._json_response(200, result)
            return

        if path == "/api/env/check":
            try:
                cfg = load_config()
                result = mobile_backend.env_check(resolve_mobile_params(cfg))
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"ok": False, "error": str(exc)})
                return
            self._json_response(200, result)
            return

        # ---- 结果通知（提示音 / webhook）与日志清理 -----------------------
        if path == "/api/notify/test":
            from scripts import notify as notify_mod

            try:
                cfg = load_config()
                raw = body.get("notify") if isinstance(body, dict) else None
                target = raw if isinstance(raw, dict) else (cfg.get("mobile") or {}).get("notify")
                result = notify_mod.test(target)
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"ok": False, "error": str(exc)})
                return
            self._json_response(200, result)
            return

        if path == "/api/logs/clean":
            days = 7
            if isinstance(body, dict) and body.get("keep_days") is not None:
                try:
                    days = int(body.get("keep_days"))
                except (TypeError, ValueError):
                    days = 7
            try:
                result = mobile_backend.cleanup_artifacts(keep_days=max(1, min(365, days)))
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"ok": False, "error": str(exc)})
                return
            self._json_response(200, result)
            return

        # ---- 预约开抢 / 停止持续提醒 -------------------------------------
        if path == "/api/schedule":
            if not isinstance(body, dict):
                self._json_response(400, {"ok": False, "error": "请求体必须是 JSON 对象"})
                return
            sale = body.get("sale_time") or ""
            if not sale:
                try:
                    sale = str(((load_config().get("mobile") or {}).get("sale_time")) or "")
                except Exception:  # noqa: BLE001
                    sale = ""
            result = scheduler.schedule(sale, body.get("pre_minutes", 10))
            self._json_response(200 if result.get("ok") else 400, result)
            return

        if path == "/api/schedule/cancel":
            self._json_response(200, scheduler.cancel())
            return

        if path == "/api/notify/ack":
            from scripts import notify as notify_mod

            notify_mod.stop_alarm()
            runner.store.set_meta(alarm=False)
            self._json_response(200, {"ok": True, "message": "已停止提醒"})
            return

        # ---- 购票选项发现（扫描手机页面 / 解析链接）----------------------
        if path == "/api/options/scan":
            include_attendees = bool(body.get("include_attendees")) if isinstance(body, dict) else False
            try:
                cfg = load_config()
                result = mobile_options.scan_options(
                    resolve_mobile_params(cfg), include_attendees=include_attendees
                )
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"ok": False, "error": str(exc)})
                return
            self._json_response(200 if result.get("ok") else 500, result)
            return

        if path == "/api/options/saletime":
            try:
                cfg = load_config()
                result = mobile_options.detect_sale_time(resolve_mobile_params(cfg))
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"ok": False, "error": str(exc)})
                return
            self._json_response(200 if result.get("ok") else 500, result)
            return

        if path == "/api/options/link":
            raw = str(body.get("url") or "") if isinstance(body, dict) else ""
            url = _extract_url(raw)
            if not url:
                self._json_response(400, {"ok": False, "error": "缺少演出链接（可直接粘贴整段分享口令）"})
                return
            try:
                result = damai_web.parse_link_options(url)
            except Exception as exc:  # noqa: BLE001
                self._json_response(500, {"ok": False, "error": str(exc)})
                return
            # 链接读不到（渠道限制 / 接口限流）时，可以自动改从手机当前页面读
            if isinstance(result, dict) and not result.get("ok") and bool(body.get("fallback_scan")):
                try:
                    mobile_cfg = (load_config() or {}).get("mobile") or {}
                    scanned = mobile_options.scan_options(mobile_cfg, include_attendees=False)
                except Exception as exc:  # noqa: BLE001
                    scanned = {"ok": False, "error": str(exc)}
                if scanned.get("ok"):
                    scanned["note"] = "链接读不到，已自动改为从手机当前页面读取"
                    scanned["link_error"] = result.get("error")
                    scanned["url"] = url
                    self._json_response(200, scanned)
                    return
                extra = str(scanned.get("error") or (scanned.get("warnings") or [""])[-1] or "")
                result["hint"] = (str(result.get("hint") or "") + "\n自动改用手机页面也失败：" + extra).strip()
            if isinstance(result, dict):
                result["url"] = url
            self._json_response(200 if result.get("ok") else 400, result)
            return

        self._json_response(404, {"status": "error", "message": f"unknown endpoint: {path}"})

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        # 仅打印 API 访问，避免静态资源刷屏
        try:
            msg = format % args
        except Exception:
            msg = format
        if "/api/" in str(msg):
            sys.stderr.write(
                "%s - - [%s] %s\n"
                % (self.address_string(), self.log_date_time_string(), msg)
            )


class DashboardServer(ThreadingHTTPServer):
    """Windows 下禁止端口复用：避免与残留的旧进程同时绑定同一端口（请求会随机分派）。"""

    daemon_threads = True
    allow_reuse_address = not sys.platform.startswith("win")

    def handle_error(self, request, client_address) -> None:
        """浏览器中途断开（刷新、截图、关页面）时不要打整页 traceback。"""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def resolve_bind() -> Tuple[str, int]:
    """读取面板监听地址与端口；默认只监听本机，避免手机截图等隐私数据被局域网访问。"""
    host, port = "127.0.0.1", PORT
    try:
        cfg = load_config()
        dash = (cfg.get("global") or {}).get("dashboard") or {}
        host = str(dash.get("host") or host)
        p = int(dash.get("port") or port)
        if 1 <= p <= 65535:
            port = p
    except Exception:
        pass
    return host, port


def main() -> None:
    os.chdir(ROOT)
    host, port = resolve_bind()

    print("===================================================")
    print("   DamaiHelper Web 控制中心")
    print("===================================================")
    print(f"[*] 工作目录: {ROOT}")
    print(f"[*] 监听地址: {host}:{port}")

    try:
        server = DashboardServer((host, port), DashboardHTTPRequestHandler)
    except OSError as exc:
        print(f"\n[!] 无法绑定 {host}:{port}：{exc}")
        print("[!] 多半是已经有一个面板在跑，或端口被别的程序占了。两步搞定：")
        print(f"    1) 查占用进程：netstat -ano | findstr :{port}   然后用 taskkill /PID <进程号> /F")
        print("    2) 或换端口：改 config/config.json 里 global.dashboard.port（例如 8777）")
        sys.exit(1)

    url = f"http://{'localhost' if host in ('0.0.0.0', '127.0.0.1', '') else host}:{port}/"
    ui = "Ant Design (web-ui/dist)" if (WEB_UI_DIST / "index.html").exists() else "Legacy web/index.html"
    print(f"[+] 服务启动成功: {url}")
    print(f"[+] 前端: {ui}")
    print("[+] API: /api/health /api/config /api/ticket/* /api/device/* /api/dependencies/* /api/ai/*")
    print("---------------------------------------------------")
    print("提示: 保持此窗口运行；Ctrl+C 退出。")
    print("---------------------------------------------------")

    # 启动时顺手清一次过期截图/日志，避免目录越攒越大（保留最近 20 个文件）
    try:
        cleaned = mobile_backend.cleanup_artifacts(keep_days=7, keep_latest=20)
        if cleaned.get("deleted"):
            print(f"[*] 已清理过期截图/日志 {cleaned['deleted']} 个，释放 {cleaned.get('freed_bytes', 0) // 1024} KB")
    except Exception:  # noqa: BLE001
        pass

    # 延迟打开浏览器，避免阻塞启动日志
    threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[*] 正在关闭服务...")
        runner.stop()
        server.shutdown()
        print("[*] 已安全退出。")
        sys.exit(0)


if __name__ == "__main__":
    main()
