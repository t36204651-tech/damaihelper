# -*- coding: utf-8 -*-
"""图像定位通道。

大麦详情页底部的主按钮（立即购买/预约抢票/特惠选座）是自绘 View，
没有无障碍信息，uiautomator 抓不到，只能靠截图 + 颜色识别定位。
"""

import os

try:  # numpy / Pillow 缺失时降级：由调用方关闭 vision 通道，不影响主流程
    import numpy as np
    from PIL import Image

    VISION_DEPS_OK = True
    VISION_DEPS_ERROR = ""
except ImportError as exc:  # pragma: no cover - 取决于运行环境
    np = None
    Image = None
    VISION_DEPS_OK = False
    VISION_DEPS_ERROR = str(exc)


class Vision:
    def __init__(self, adb, work_dir):
        if not VISION_DEPS_OK:
            raise RuntimeError(f"图像识别依赖缺失（numpy / Pillow）：{VISION_DEPS_ERROR}")
        self.adb = adb
        self.work_dir = work_dir
        os.makedirs(work_dir, exist_ok=True)
        self._path = os.path.join(work_dir, "_screen.png")

    def grab(self):
        self.adb.screenshot(self._path)
        return Image.open(self._path).convert("RGB")

    def find_main_button(self, top_ratio=0.62, left_ratio=0.30, scale=4, box_ratio=None):
        """在屏幕底部区块找橙色大按钮。

        box_ratio 给定时（如 [0.45, 0.92, 1.0, 0.97]，比例坐标）只在指定区域里找：
        售罄页的灰色「售罄」按钮就长在底栏右侧那一格，收窄视野更准、也更省算力。

        返回 dict(x, y, ratio, gray)：
          ratio —— 橙色像素占该区块比例，越大越确定是主按钮
          gray  —— 是否整体为灰色（按钮置灰 = 未开售或无票）
        找不到返回 None。
        """
        im = self.grab()
        w, h = im.size
        if box_ratio and len(box_ratio) == 4:
            bx1, by1, bx2, by2 = (float(v) for v in box_ratio)
            x0, y0 = int(w * bx1), int(h * by1)
            crop = im.crop((x0, y0, int(w * bx2), int(h * by2)))
        else:
            y0, x0 = int(h * top_ratio), int(w * left_ratio)
            crop = im.crop((x0, y0, w, h))
        small = crop.resize((max(crop.width // scale, 1), max(crop.height // scale, 1)), Image.BILINEAR)
        arr = np.asarray(small).astype(np.int16)
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]

        # 大麦主按钮是橙红渐变：R 高、G 中、B 低
        mask = (r > 180) & (g > 40) & (g < 160) & (b < 120) & ((r - b) > 70)
        total = mask.size
        area = int(mask.sum())
        ratio = area / total if total else 0.0

        if ratio < 0.015:
            # 判断是否置灰：低饱和的中亮灰
            gray = (abs(r - g) < 12) & (abs(g - b) < 12) & (r > 150) & (r < 215)
            return {
                "x": None,
                "y": None,
                "ratio": ratio,
                "gray": bool(gray.sum() / total > 0.10) if total else False,
            }

        # 只在「实心橙色行」里定位，排除倒计时数字这类零散橙色文字
        row_ratio = mask.sum(axis=1) / mask.shape[1]
        solid = row_ratio > 0.5
        best = (0, 0)
        start = None
        for i, flag in enumerate(solid):
            if flag and start is None:
                start = i
            elif not flag and start is not None:
                if i - start > best[1] - best[0]:
                    best = (start, i)
                start = None
        if start is not None and len(solid) - start > best[1] - best[0]:
            best = (start, len(solid))
        r1, r2 = best
        if r2 - r1 < 4:
            return {"x": None, "y": None, "ratio": ratio, "gray": False}

        band = mask[r1:r2]
        cols = np.where(band.mean(axis=0) > 0.5)[0]
        if len(cols) == 0:
            return {"x": None, "y": None, "ratio": ratio, "gray": False}
        cx = int((cols.min() + cols.max()) / 2) * scale + x0
        cy = int((r1 + r2) / 2) * scale + y0
        return {"x": cx, "y": cy, "ratio": ratio, "gray": False}

    def modal_dialog(self, top=0.30, bottom=0.75):
        """检测屏幕中央是否有模态弹窗（如「前方拥挤，请稍后再试」）。

        判据：中间一条水平带很亮，而同一带的左右边缘明显变暗 —— 说明有半透明遮罩。
        详情页整屏都是白底时左右也亮，不会误判。
        返回 {"box": (x1,y1,x2,y2), "close": (x, y)}，没有则 None。
        """
        im = self.grab()
        arr = np.asarray(im.convert("L")).astype(np.int16)
        h, w = arr.shape
        band_y1, band_y2 = int(h * top), int(h * bottom)
        band = arr[band_y1:band_y2, :]
        mid = band[:, int(w * 0.25):int(w * 0.75)].mean()
        left = band[:, :int(w * 0.07)].mean()
        right = band[:, int(w * 0.93):].mean()
        if not (mid > 200 and left < mid - 55 and right < mid - 55):
            return None

        bright = band > 225
        rows = np.where(bright.mean(axis=1) > 0.5)[0]
        cols = np.where(bright.mean(axis=0) > 0.4)[0]
        if len(rows) == 0 or len(cols) == 0:
            return None
        x1, x2 = int(cols.min()), int(cols.max())
        y1, y2 = int(rows.min()) + band_y1, int(rows.max()) + band_y1
        return {
            "box": (x1, y1, x2, y2),
            "close": ((x1 + x2) // 2, max(y2 - int(h * 0.03), y1 + 40)),
        }

    def pixel_ratio(self, box, pred):
        """给定原图坐标框 (x1,y1,x2,y2)，统计满足 pred(r,g,b) 的像素比例。"""
        im = self.grab()
        arr = np.asarray(im.crop(box)).astype(np.int16)
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        hit = pred(r, g, b)
        return float(hit.sum() / hit.size) if hit.size else 0.0
