# coding: utf-8
"""手机端 ADB 抢票能力（移植自 Gitee henryyyu/damai-ticket-helper）。

模块划分：
    adbkit.py  ADB 命令封装（连接 / 抓界面 / 点击 / 截图）
    ui.py      界面层级解析与元素定位
    vision.py  图像通道（自绘按钮颜色识别、居中弹窗检测）
    grab.py    抢票主流程（阶段状态机，可注入日志/停止/阶段回调）
"""

from .adbkit import Adb, AdbError
from .grab import Grabber, resolve_sale_time
from .ui import Ui
from .vision import VISION_DEPS_ERROR, VISION_DEPS_OK, Vision

__all__ = [
    "Adb",
    "AdbError",
    "Ui",
    "Vision",
    "Grabber",
    "resolve_sale_time",
    "VISION_DEPS_OK",
    "VISION_DEPS_ERROR",
]
