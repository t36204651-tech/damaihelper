# -*- coding: utf-8 -*-
"""ADB 设备封装层（纯标准库，MuMu 模拟器 / 真机通用）。"""

import os
import subprocess
import time


class AdbError(RuntimeError):
    pass


class Adb:
    def __init__(self, adb_path="adb", serial=None, timeout=20):
        self.adb_path = adb_path
        self.serial = serial
        self.timeout = timeout

    # ---------- 底层 ----------
    def _cmd(self, args):
        cmd = [self.adb_path]
        if self.serial:
            cmd += ["-s", self.serial]
        return cmd + list(args)

    def run(self, args, timeout=None, binary=False):
        try:
            p = subprocess.run(
                self._cmd(args),
                capture_output=True,
                timeout=timeout or self.timeout,
            )
        except FileNotFoundError:
            raise AdbError(f"找不到 adb：{self.adb_path}")
        except subprocess.TimeoutExpired:
            raise AdbError(f"adb {' '.join(args)} 超时")
        if p.returncode != 0:
            err = p.stderr.decode("utf-8", "ignore").strip()
            raise AdbError(f"adb {' '.join(args)} 失败：{err}")
        return p.stdout if binary else p.stdout.decode("utf-8", "ignore")

    def shell(self, cmd, timeout=None):
        if isinstance(cmd, str):
            return self.run(["shell", cmd], timeout=timeout)
        return self.run(["shell"] + cmd, timeout=timeout)

    # ---------- 连接 ----------
    def devices(self):
        out = self.run(["devices"])
        result = []
        for line in out.splitlines()[1:]:
            line = line.strip()
            if not line or "\t" not in line:
                continue
            serial, state = line.split("\t", 1)
            if state.strip() == "device":
                result.append(serial)
        return result

    def connect(self, hosts, retries=3):
        """依次尝试连接候选地址，返回成功连接的 serial。"""
        for _ in range(retries):
            alive = self.devices()
            if self.serial and self.serial in alive:
                return self.serial
            if alive:
                if not self.serial:
                    self.serial = alive[0]
                return self.serial
            for host in hosts:
                try:
                    out = self.run(["connect", host], timeout=8).strip()
                except AdbError:
                    continue
                if "connected" in out:
                    time.sleep(1.0)
                    alive = self.devices()
                    if alive:
                        self.serial = alive[0]
                        return self.serial
            time.sleep(1.0)
        raise AdbError(
            "未连接到设备。请确认手机已 USB 连接并授权调试，或模拟器已启动。\n"
            f"已尝试地址：{', '.join(hosts)}"
        )

    # ---------- 系统动画 ----------
    ANIM_KEYS = ("window_animation_scale", "transition_animation_scale", "animator_duration_scale")

    def get_animations(self):
        out = self.shell("; ".join(f"settings get global {k}" for k in self.ANIM_KEYS))
        vals = []
        for line in out.splitlines():
            line = line.strip()
            if line and line != "null":
                vals.append(line)
        return vals or ["1.0", "1.0", "1.0"]

    def set_animations(self, values):
        """关闭系统动画是 uiautomator 能抓到界面的前提（倒计时刷新会让它一直等 idle）。"""
        if isinstance(values, str):
            values = [values] * len(self.ANIM_KEYS)
        cmds = "; ".join(f"settings put global {k} {v}" for k, v in zip(self.ANIM_KEYS, values))
        self.shell(cmds)

    # ---------- 设备信息 ----------
    def screen_size(self):
        out = self.shell("wm size")
        for line in out.splitlines():
            if "Override size" in line or "Physical size" in line:
                part = line.split(":")[-1].strip()
                w, h = part.split("x")
                return int(w), int(h)
        raise AdbError("无法获取屏幕尺寸")

    def current_focus(self):
        """当前前台 Activity。用 dumpsys activity（~100ms）而不是 dumpsys window（可达 5s）。"""
        out = self.shell("dumpsys activity activities 2>/dev/null | grep -m 2 ResumedActivity")
        if out.strip():
            return out.strip()
        return self.shell("dumpsys window 2>/dev/null | grep -m 1 mCurrentFocus").strip()

    def is_installed(self, package):
        out = self.shell(f"pm list packages {package}")
        return package in out

    def app_start(self, package):
        self.shell(f"monkey -p {package} -c android.intent.category.LAUNCHER 1", timeout=15)

    def app_stop(self, package):
        self.shell(f"am force-stop {package}")

    # ---------- 交互 ----------
    def tap(self, x, y):
        self.shell(f"input tap {int(x)} {int(y)}")

    def swipe(self, x1, y1, x2, y2, duration=300):
        self.shell(f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(duration)}")

    def key(self, code):
        self.shell(f"input keyevent {code}")

    def wake_up(self):
        """点亮屏幕并尝试解锁（无密码场景）。"""
        self.key(224)  # WAKEUP
        time.sleep(0.3)
        self.key(82)   # MENU / 解锁
        time.sleep(0.3)

    # ---------- 界面采集 ----------
    def dump_xml(self, retries=3):
        """抓取当前界面层级 XML。

        注意：uiautomator 会等界面「静止」，大麦首页有无限轮播，所以首页常抓取失败；
        演出详情页、下单弹窗等静态页面可以正常抓取。
        """
        last_err = ""
        for _ in range(retries):
            try:
                out = self.run(["exec-out", "uiautomator", "dump", "--compressed", "/dev/tty"], timeout=30)
                idx = out.find("<?xml")
                if idx >= 0 and "</hierarchy>" in out:
                    return out[idx: out.rfind("</hierarchy>") + len("</hierarchy>")]
                last_err = out.strip().splitlines()[-1][:120] if out.strip() else "空响应"
            except AdbError as e:
                last_err = str(e)[:120]
            try:
                self.shell("uiautomator dump --compressed /sdcard/ui_dump.xml", timeout=30)
                data = self.run(["exec-out", "cat", "/sdcard/ui_dump.xml"], timeout=30)
                if "<hierarchy" in data:
                    return data
            except AdbError as e:
                last_err = str(e)[:120]
            # 部分模拟器 / 机型上 --compressed 不可用：退回不压缩的 dump。
            # 这类设备 dump 完成后可能直接 segfault（rc=139），但文件已经写出，所以忽略返回码只看内容。
            try:
                self.shell("rm -f /sdcard/ui_dump_raw.xml", timeout=10)
            except AdbError:
                pass
            try:
                self.shell("uiautomator dump /sdcard/ui_dump_raw.xml", timeout=40)
            except AdbError as e:
                last_err = str(e)[:120]
            try:
                data = self.run(["exec-out", "cat", "/sdcard/ui_dump_raw.xml"], timeout=30)
                if "<hierarchy" in data:
                    return data
            except AdbError as e:
                last_err = str(e)[:120]
            # 首页轮播/加载动画会让 uiautomator 一直等不到 idle，等页面稳定后再试
            time.sleep(0.9 if "idle" in last_err else 0.4)
        raise AdbError(
            f"抓取界面失败（{last_err}）。"
            "若当前在大麦首页，请先手动进入目标演出的详情页再运行。"
        )

    def screenshot(self, local_path):
        os.makedirs(os.path.dirname(os.path.abspath(local_path)), exist_ok=True)
        data = self.run(["exec-out", "screencap", "-p"], timeout=30, binary=True)
        with open(local_path, "wb") as f:
            f.write(data)
        return local_path
