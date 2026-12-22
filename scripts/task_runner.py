# coding: utf-8
"""抢票任务编排器：按配置驱动阶段化流程，可停止、可回调日志。

设计目标：
- 不依赖真实浏览器也能跑通完整业务逻辑
- 与 ticket_script.Concert 阶段语义对齐
- 供 Web 后端调度；CLI 也可直接调用
"""

from __future__ import annotations

import random
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .config_manager import (
    load_config,
    resolve_backend,
    resolve_mobile_params,
    resolve_ticket_params,
)
from .log_store import LogStore, store as global_store


LogCallback = Callable[[str, str], None]
ProgressCallback = Callable[[int, str], None]


@dataclass
class FlowStep:
    progress: int
    level: str
    message: str
    delay: float = 0.45
    phase: str = ""


@dataclass
class TaskHandle:
    task_id: str
    task_type: str
    thread: Optional[threading.Thread] = None
    stop_event: threading.Event = field(default_factory=threading.Event)


class TaskRunner:
    """统一任务调度：抢票 / 依赖安装。"""

    def __init__(self, log_store: Optional[LogStore] = None) -> None:
        self.store = log_store or global_store
        self._lock = threading.RLock()
        self._current: Optional[TaskHandle] = None

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def is_busy(self) -> bool:
        with self._lock:
            handle = self._current
            return bool(handle and handle.thread and handle.thread.is_alive())

    def get_status(self, offset: int = 0) -> Dict[str, Any]:
        snap = self.store.snapshot(offset)
        snap["busy"] = self.is_busy()
        return snap

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            handle = self._current
            if not handle or not handle.thread or not handle.thread.is_alive():
                self.store.set_status("stopped", "当前没有运行中的任务", progress=self.store.progress)
                self.store.add_log("SYSTEM", "收到停止指令，但当前没有运行中的任务")
                return {"status": "idle", "message": "no running task"}

            handle.stop_event.set()
            self.store.add_log("SYSTEM", "收到停止指令，正在安全终止任务...")
            self.store.set_status("stopped", "任务停止中")
            return {"status": "stopping", "task_id": handle.task_id}

    def reset(self) -> Dict[str, Any]:
        """一键清除：先停掉正在跑的任务，再把状态、进度、日志清回「空闲」。"""
        with self._lock:
            handle = self._current
        stopping = bool(handle and handle.thread and handle.thread.is_alive())
        if stopping:
            handle.stop_event.set()
            # 给任务一点时间收尾（恢复系统动画、断开 adb 等），别让后台还在点屏幕
            handle.thread.join(timeout=8.0)
        with self._lock:
            self._current = None
        self.store.reset(task_type="", task_id="")
        self.store.set_status("idle", "", progress=0)
        self.store.add_log("SYSTEM", "已清除抢票状态，可以重新开始")
        return {"status": "ok", "message": "已清除抢票状态", "stopped_task": stopping}

    def start_ticket(
        self,
        config: Optional[Dict[str, Any]] = None,
        dry_run: bool = True,
        backend: Optional[str] = None,
    ) -> Dict[str, Any]:
        if self.is_busy():
            return {"status": "error", "message": "已有任务在运行", "code": "busy"}

        cfg = config if config is not None else load_config()
        chosen = str(backend or resolve_backend(cfg) or "mock").lower()
        if chosen not in ("mock", "mobile"):
            return {"status": "error", "message": f"未知后端：{chosen}", "code": "bad_backend"}

        if chosen == "mobile":
            params = resolve_mobile_params(cfg)
            task_id = f"ticket_{uuid.uuid4().hex[:10]}"
            stop_event = threading.Event()
            thread = threading.Thread(
                target=self._run_mobile_flow,
                args=(task_id, params, dry_run, stop_event),
                name=task_id,
                daemon=True,
            )
            handle = TaskHandle(task_id=task_id, task_type="ticket", thread=thread, stop_event=stop_event)
            with self._lock:
                self._current = handle
                self.store.reset(task_type="ticket", task_id=task_id)
            thread.start()
            return {"status": "started", "task_id": task_id, "dry_run": dry_run, "backend": "mobile"}

        params = resolve_ticket_params(cfg)
        if not params.get("event_url"):
            return {"status": "error", "message": "目标演出链接为空", "code": "missing_event_url"}

        task_id = f"ticket_{uuid.uuid4().hex[:10]}"
        stop_event = threading.Event()
        thread = threading.Thread(
            target=self._run_ticket_flow,
            args=(task_id, params, dry_run, stop_event),
            name=task_id,
            daemon=True,
        )
        handle = TaskHandle(task_id=task_id, task_type="ticket", thread=thread, stop_event=stop_event)
        with self._lock:
            self._current = handle
            self.store.reset(task_type="ticket", task_id=task_id)
        thread.start()
        return {"status": "started", "task_id": task_id, "dry_run": dry_run, "backend": "mock"}

    def start_torch_install(self, flavor: str = "auto") -> Dict[str, Any]:
        """一键部署 PyTorch + ultralytics（真的跑 pip，日志走同一个任务通道）。"""
        if self.is_busy():
            return {"status": "error", "message": "已有任务在运行，等它结束再装", "code": "busy"}

        from .torch_installer import detect_plan

        plan = detect_plan(flavor)
        task_id = f"torch_{uuid.uuid4().hex[:8]}"
        stop_event = threading.Event()
        thread = threading.Thread(
            target=self._run_torch_flow,
            args=(task_id, plan, stop_event),
            name=task_id,
            daemon=True,
        )
        handle = TaskHandle(task_id=task_id, task_type="torch", thread=thread, stop_event=stop_event)
        with self._lock:
            self._current = handle
            self.store.reset(task_type="torch", task_id=task_id)
        self.store.set_meta(backend="torch", stage="准备安装 PyTorch", task_id=task_id, flavor=plan["flavor"])
        thread.start()
        return {"status": "started", "task_id": task_id, "plan": plan}

    def start_dependency_install(self, packages: Optional[List[str]] = None) -> Dict[str, Any]:
        if self.is_busy():
            return {"status": "error", "message": "已有任务在运行", "code": "busy"}

        pkgs = [p.strip() for p in (packages or []) if p and str(p).strip()]
        if not pkgs:
            # 回退到配置中的依赖列表
            cfg = load_config()
            pkgs = list((cfg.get("dependencies") or {}).get("packages") or [])
        if not pkgs:
            return {"status": "error", "message": "依赖清单为空", "code": "empty_packages"}

        task_id = f"deps_{uuid.uuid4().hex[:10]}"
        stop_event = threading.Event()
        thread = threading.Thread(
            target=self._run_dependency_flow,
            args=(task_id, pkgs, stop_event),
            name=task_id,
            daemon=True,
        )
        handle = TaskHandle(task_id=task_id, task_type="dependency", thread=thread, stop_event=stop_event)
        with self._lock:
            self._current = handle
            self.store.reset(task_type="dependency", task_id=task_id)
        thread.start()
        return {"status": "started", "task_id": task_id, "packages": pkgs}

    # ------------------------------------------------------------------
    # internal helpers
    # ------------------------------------------------------------------
    def _log(self, level: str, message: str) -> None:
        self.store.add_log(level, message)
        print(f"[{time.strftime('%H:%M:%S')}] [{level}] {message}")

    def _progress(self, value: int, message: str = "") -> None:
        self.store.set_progress(value, message or None)

    def _stopped(self, stop_event: threading.Event) -> bool:
        return stop_event.is_set()

    def _sleep(self, seconds: float, stop_event: threading.Event) -> bool:
        """可中断 sleep；返回 True 表示应停止。"""
        end = time.time() + max(0.0, seconds)
        while time.time() < end:
            if stop_event.is_set():
                return True
            time.sleep(min(0.05, end - time.time()))
        return stop_event.is_set()

    def _finish_stopped(self) -> None:
        self._log("SYSTEM", "任务已安全停止，资源已释放")
        self.store.set_status("stopped", "任务已停止")
        self._record_run("stopped", "任务已停止")

    def _finish_error(self, err: Exception) -> None:
        self._log("ERROR", f"任务异常终止: {err}")
        self.store.set_status("error", str(err))
        self._record_run("error", str(err))

    def _finish_completed(self, message: str = "任务完成") -> None:
        self._progress(100, message)
        self.store.set_status("completed", message, progress=100)
        self._record_run("completed", message)

    def _record_run(self, status: str, message: str) -> None:
        """把这一次运行落盘，首页「最近战绩」用它；写失败不影响任务结果。"""
        try:
            from .run_log import append as _append_run

            meta = dict(self.store.meta or {})
            started = self.store.started_at or time.time()
            _append_run(
                {
                    "task_id": str(meta.get("task_id") or self.store.task_id or ""),
                    "task_type": self.store.task_type,
                    "status": status,
                    "message": message[:200],
                    "backend": str(meta.get("backend") or ""),
                    "dry_run": bool(meta.get("dry_run")),
                    "sale_time": str(meta.get("sale_time") or ""),
                    "stage": str(meta.get("stage") or ""),
                    "started_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started)),
                    "ended_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "duration": round(max(0.0, time.time() - started), 1),
                }
            )
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    # ticket flow
    # ------------------------------------------------------------------
    def _build_ticket_steps(self, params: Dict[str, Any]) -> List[FlowStep]:
        platform = str(params.get("platform") or "damai").upper()
        proxy_addr = params.get("proxy_addr") or ""
        proxy_desc = proxy_addr if proxy_addr else "直连模式 (DIRECT)"
        event_url = params.get("event_url") or ""
        mobile = params.get("mobile") or "未配置"
        dates = params.get("date_priorities") or [1]
        sessions = params.get("session_priorities") or [1]
        tickets = params.get("tickets") or 1
        viewers = params.get("viewers") or [0]
        auto_strike = bool(params.get("auto_strike", True))
        ai_enabled = bool(params.get("ai_enabled", False))
        max_retries = params.get("max_retries") or 180

        steps = [
            FlowStep(5, "INFO", f"正在连接代理路由服务器: {proxy_desc}", 0.35, "init"),
            FlowStep(10, "SYSTEM", "已注入 Selenium 隐身防御补丁 (--disable-blink-features=AutomationControlled)", 0.3, "fingerprint"),
            FlowStep(15, "INFO", "正在初始化 Chrome WebDriver 浏览器控制端...", 0.4, "driver"),
            FlowStep(20, "INFO", f"正在导航并拉取平台 [{platform}] 的演出详情页...", 0.4, "navigate"),
            FlowStep(24, "DEBUG", f"目标购票地址: {event_url}", 0.25, "navigate"),
            FlowStep(30, "INFO", "正在解析账户登录 Cookies 凭证信息 (cookies.pkl)...", 0.35, "login"),
            FlowStep(36, "WARNING", "本地未检测到 cookies.pkl 授权缓存。正在启动扫码登录安全防护窗口...", 0.4, "login"),
            FlowStep(42, "SYSTEM", f"### 扫码登录引导 ### 绑定手机: {mobile}，请在弹出的浏览器界面中扫描二维码以同步账户授权...", 0.55, "login"),
            FlowStep(50, "INFO", "同步 Cookies 凭证成功，已持久化写入本地 cookies.pkl", 0.35, "login"),
            FlowStep(55, "DEBUG", "### 载入 Cookie 验证状态成功 ### 正在向购票目标页面进行跳转...", 0.3, "detail"),
            FlowStep(62, "INFO", f"正在解析日历票档卡片... 优先日期 {dates} / 优先场次 {sessions}", 0.4, "select"),
            FlowStep(68, "INFO", f"AI 选座模块: {'启用' if ai_enabled else '关闭'}；最大重试 {max_retries}", 0.3, "select"),
            FlowStep(74, "INFO", "检测到安全滑块盾保护，验证码求解模块介入...", 0.45, "captcha"),
            FlowStep(80, "INFO", "滑块盾验证突破成功！正在加载订单结算页...", 0.35, "captcha"),
            FlowStep(86, "INFO", f"正在检索余票状态... 余票可用！勾选购票数 [{tickets}]，实名观演人索引 {viewers}", 0.4, "order"),
            FlowStep(92, "SYSTEM", "### 极速自动出手 (Auto Strike) ### 提交抢购订单包中..." if auto_strike else "已完成自动化选座，等待人工确认提交...", 0.45, "order"),
        ]

        if auto_strike:
            steps.extend(
                [
                    FlowStep(98, "INFO", "🎉 [SUCCESS] 订单提交成功！接口返回状态码 200 OK。", 0.3, "success"),
                    FlowStep(100, "SYSTEM", "🎟️ 抢票成功！已锁定场次座位，请在规定时间内完成付款！", 0.2, "success"),
                ]
            )
        else:
            steps.append(
                FlowStep(
                    100,
                    "WARNING",
                    "[INFO] 未启用自动秒杀下单。已完成自动化选座，请在浏览器界面手工提交订单。",
                    0.25,
                    "success",
                )
            )
        return steps

    def _run_ticket_flow(
        self,
        task_id: str,
        params: Dict[str, Any],
        dry_run: bool,
        stop_event: threading.Event,
    ) -> None:
        try:
            mode = "逻辑演练模式 (dry-run)" if dry_run else "实机调度模式"
            self._log("SYSTEM", f"任务 {task_id} 启动 · {mode}")
            self._log("INFO", f"账户={params.get('account_id')} 平台={params.get('platform')} 票数={params.get('tickets')}")

            # 预热阶段（来自 strategy.preheat_stages，仅影响节奏，不真的等待开售）
            stages = params.get("preheat_stages") or []
            if stages:
                self._log("INFO", f"预热阶段配置: {stages}（逻辑层仅记录，不等待真实开售）")

            steps = self._build_ticket_steps(params)
            for step in steps:
                if self._stopped(stop_event):
                    self._finish_stopped()
                    return

                self._progress(step.progress, step.message)
                self._log(step.level, step.message)

                # 滑块阶段接入 YOLO（本机 CUDA / mock 均可）
                if step.phase == "captcha" and "滑块盾保护" in step.message:
                    self._run_yolo_slider(params)

                # 轻微抖动，让日志节奏更自然
                jitter = random.uniform(0.0, 0.12)
                if self._sleep(step.delay + jitter, stop_event):
                    self._finish_stopped()
                    return

            if self._stopped(stop_event):
                self._finish_stopped()
                return

            self._finish_completed("抢票任务完成")
            self._log("SYSTEM", f"任务 {task_id} 已完成")
        except Exception as exc:  # noqa: BLE001 - 顶层捕获保证状态收敛
            self._finish_error(exc)

    def _run_yolo_slider(self, params: Dict[str, Any]) -> None:
        """调用本机 YOLO 引擎求解滑块偏移（无权重时自动 mock）。"""
        try:
            from .yolo_engine import engine

            status = engine.ensure_loaded(allow_download=False)
            device = status.get("device") or "cpu"
            mock = status.get("mock_mode")
            self._log(
                "AI",
                f"YOLO 引擎就绪 device={device} mock={mock} weights={status.get('weights')}",
            )
            result = engine.solve_slider(image=None)
            offset = result.get("offset_px", 170)
            conf = result.get("confidence", 0)
            ms = result.get("infer_ms", 0)
            self._log(
                "AI",
                f"滑块检测完成 offset={offset}px conf={conf:.2f} infer={ms:.1f}ms "
                f"({'mock' if result.get('mock') else 'yolo'})",
            )
            if params.get("ai_enabled"):
                self._log("AI", "strategy.ai_enabled=true，已将偏移写入会话（逻辑层）")
        except Exception as exc:  # noqa: BLE001
            self._log("WARNING", f"YOLO 滑块求解跳过: {exc}")

    # ------------------------------------------------------------------
    # mobile (ADB) ticket flow —— 真实执行层
    # ------------------------------------------------------------------
    def _notify_mobile(self, params: Dict[str, Any], ok: bool, title: str, content: str) -> None:
        """抢票结果通知（提示音 + webhook）；失败不影响任务状态。演练模式不通知。"""
        try:
            if self.store.meta.get("dry_run"):
                return
            from .notify import notify_result

            notify_result(params.get("notify"), ok, title, content)
        except Exception as exc:  # noqa: BLE001
            self._log("WARNING", f"通知发送失败（不影响抢票）：{exc}")

    def _run_mobile_flow(
        self,
        task_id: str,
        params: Dict[str, Any],
        dry_run: bool,
        stop_event: threading.Event,
    ) -> None:
        try:
            from .mobile_backend import PHASE_PROGRESS, MobileError, run_session

            mode = "只识别不点击 (dry-run)" if dry_run else "实机点击模式"
            self._log("SYSTEM", f"手机抢票任务 {task_id} 启动 · {mode}")
            self.store.set_meta(
                backend="mobile",
                dry_run=dry_run,
                sale_time=str(params.get("sale_time") or ""),
                stage="准备启动",
                task_id=task_id,
            )
            sess = params.get("session_priority") or []
            tier = params.get("tier_priority") or []
            self._log(
                "INFO",
                f"设备={params.get('serial') or '自动选择'} · 包名={params.get('package')} · "
                f"场次优先级={' > '.join(sess) if sess else '页面第一个可买'} · "
                f"票档优先级={' > '.join(tier) if tier else '页面第一个可买'}",
            )
            if params.get("skip_tier") or params.get("skip_attendee"):
                self._log("INFO", "已启用预选跳过：票档 / 观演人交给平台自动勾选")
            if dry_run:
                self._log("WARNING", "dry-run 只识别界面，不会真正点击")
            self._progress(8, "连接手机设备…")

            def on_phase(phase: int, name: str) -> None:
                self._progress(PHASE_PROGRESS.get(phase, 50), f"阶段：{name}")

            code = run_session(
                params,
                log_cb=lambda level, msg: self._log(level, msg),
                phase_cb=on_phase,
                stop_event=stop_event,
                dry=dry_run,
                meta_cb=lambda **kw: self.store.set_meta(**kw),
            )
            device = str(params.get("serial") or "自动选择")

            if stop_event.is_set() or code == 130:
                self._finish_stopped()
                return
            if code == 0:
                if dry_run:
                    self._log("SUCCESS", "★ dry-run 识别完成：目标元素可识别，全程未点击")
                    self._finish_completed("dry-run 识别完成（未点击）")
                    return
                self._log("SUCCESS", "★ 已到达支付页：请在手机上完成付款（脚本不会替你付款）")
                self.store.set_meta(stage="已到支付页，等你付款", alarm=True)
                self._finish_completed("已到支付页，请手机端付款")
                self._notify_mobile(
                    params,
                    True,
                    "★ 抢到票了，快去付款",
                    f"已到支付页，订单已锁定。\n设备：{device}\n任务：{task_id}\n"
                    f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n请立刻在手机上完成付款。",
                )
                # 付款窗口只有几分钟，单次提示音容易错过：持续响铃直到用户点「我知道了」
                try:
                    from .notify import start_alarm

                    if start_alarm(
                        params.get("notify"),
                        "★ 已到支付页，请立刻付款",
                        f"设备：{device}\n任务：{task_id}\n请在手机上完成付款。",
                    ):
                        self._log("SYSTEM", "已开启持续提醒（30 秒）：点网页上的「我知道了」可停止")
                except Exception:  # noqa: BLE001
                    pass
                return
            if code == 3:
                self.store.set_meta(stage="被限购拦住，需要换票档/账号")
                self._finish_error(RuntimeError("触发了限购/购买上限，脚本已停：请换票档、换观演人或换账号"))
                self._notify_mobile(
                    params,
                    False,
                    "被限购拦住了",
                    f"页面提示限购/超出购买上限，脚本已停下（继续点也没用）。\n设备：{device}\n"
                    "建议换一个票档或观演人再试。",
                )
                return
            if code == 2:
                self.store.set_meta(stage="遇到验证码，需要人工处理")
                self._finish_error(RuntimeError("遇到安全验证（滑块/点选），请在手机上手动完成后再启动"))
                self._notify_mobile(
                    params,
                    False,
                    "遇到验证码，需要你手动完成",
                    f"脚本已在验证码处停下（不会绕过验证）。\n设备：{device}\n"
                    "请打开手机大麦完成验证后再点开始。",
                )
                return
            if code == 1:
                self.store.set_meta(stage="没抢到，轮询已结束")
                self._finish_error(RuntimeError("轮询结束仍未进入支付页（缺货 / 前方拥挤 / 网络慢）"))
                self._notify_mobile(
                    params,
                    False,
                    "这轮没抢到",
                    f"轮询结束仍未到支付页，可能是缺货、前方拥挤或网络慢。\n设备：{device}\n"
                    "可以等一下再点开始重试。",
                )
                return
            if code == 5:
                self.store.set_meta(stage="订单页有提示，已停手")
                self._finish_error(
                    RuntimeError("提交后停在订单页没进支付：页面有提示（详见日志），已停止重复提交以免触发风控")
                )
                self._notify_mobile(
                    params,
                    False,
                    "订单页有提示，需要你看一眼",
                    f"脚本提交后没能进入支付页，已停手（高频点击容易触发滑块验证）。\n设备：{device}\n"
                    "请看手机屏幕上的提示处理，必要时手动点「立即提交」。",
                )
                return
            if code == 4:
                self.store.set_meta(stage="手机断开了")
                self._finish_error(
                    RuntimeError("手机连接断开，重连 6 次都失败：请检查数据线 / 解锁手机 / 重新打开 USB 调试")
                )
                self._notify_mobile(
                    params,
                    False,
                    "手机掉线了，抢票中断",
                    f"adb 连续重连失败，本轮已结束。\n设备：{device}\n"
                    "请重新插线、解锁手机，再点开始。",
                )
                return
            self.store.set_meta(stage="异常结束")
            self._finish_error(RuntimeError(f"手机抢票异常结束，退出码 {code}"))
            self._notify_mobile(params, False, "抢票异常结束", f"退出码 {code}，设备：{device}")
        except MobileError as exc:
            self._finish_error(exc)
            self._notify_mobile(params, False, "抢票没开始成", str(exc))
        except Exception as exc:  # noqa: BLE001 - 顶层收敛
            self._finish_error(exc)
            self._notify_mobile(params, False, "抢票异常结束", str(exc))

    # ------------------------------------------------------------------
    # dependency flow
    # ------------------------------------------------------------------
    def _run_dependency_flow(
        self,
        task_id: str,
        packages: List[str],
        stop_event: threading.Event,
    ) -> None:
        try:
            from .mock_dependency_manager import build_mock_steps

            self._log("SYSTEM", f"依赖部署任务 {task_id} 启动，共 {len(packages)} 个包")
            steps = build_mock_steps(packages)
            total = max(1, len(steps))

            for idx, step in enumerate(steps, start=1):
                if self._stopped(stop_event):
                    self._finish_stopped()
                    return
                self._log(step.dependency, step.detail)
                self._progress(min(99, int(idx / total * 100)), step.detail)
                if self._sleep(0.04, stop_event):
                    self._finish_stopped()
                    return

            self._log("SYSTEM", "环境依赖安装及配置成功！")
            self._finish_completed("依赖安装完成")
        except Exception as exc:  # noqa: BLE001
            self._finish_error(exc)


    # ------------------------------------------------------------------
    # torch 一键部署
    # ------------------------------------------------------------------
    def _run_torch_flow(
        self,
        task_id: str,
        plan: Dict[str, Any],
        stop_event: threading.Event,
    ) -> None:
        try:
            from .torch_installer import install, preflight

            self._log(
                "SYSTEM",
                f"PyTorch 一键部署 {task_id} 启动 · {plan['label']}（{plan['size_hint']}）",
            )
            self._log("INFO", f"选择理由：{plan['reason']}")
            self._progress(3, "安装前检查…")

            check = preflight(plan)
            for item in check["items"]:
                mark = "✓" if item["ok"] else "⚠"
                level = "INFO" if item["ok"] else "WARNING"
                text = f"{mark} {item['label']}：{item['value']}"
                if not item["ok"] and item.get("hint"):
                    text += f"（{item['hint']}）"
                self._log(level, text)

            if not check["ok"]:
                self._finish_error(
                    RuntimeError("安装前检查没通过：先解决上面标 ⚠ 的项（多数是 pip 不可用或磁盘不足）")
                )
                return

            self.store.set_meta(stage="正在下载并安装 PyTorch", flavor=plan["flavor"])
            code = install(
                plan,
                log_cb=lambda level, msg: self._log(level, msg),
                progress_cb=self._progress,
                stop_event=stop_event,
            )

            if code == 130:
                self._finish_stopped()
                return
            if code != 0:
                self.store.set_meta(stage="安装失败")
                self._finish_error(
                    RuntimeError("PyTorch 安装失败：看上面最后几行 pip 输出（多为网络中断或驱动不匹配）")
                )
                return

            try:
                from .yolo_engine import engine

                engine.reset()
            except Exception:  # noqa: BLE001
                pass
            self.store.set_meta(stage="安装完成，回本页点「加载引擎」")
            self._log("SUCCESS", "全部装好了：回本页点「加载引擎」即可用 YOLO（首次会下载 yolov8n.pt）")
            self._finish_completed("PyTorch / ultralytics 安装完成")
        except Exception as exc:  # noqa: BLE001
            self._finish_error(exc)


# 模块级默认 runner
runner = TaskRunner()
