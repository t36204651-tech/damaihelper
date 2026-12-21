# -*- coding: utf-8 -*-
"""界面层级解析与元素定位。"""

import random
import re
import time
import xml.etree.ElementTree as ET

BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


class Node:
    __slots__ = ("text", "desc", "rid", "cls", "clickable", "checked", "bounds", "center")

    def __init__(self, text, desc, rid, cls, clickable, checked, bounds):
        self.text = text
        self.desc = desc
        self.rid = rid
        self.cls = cls
        self.clickable = clickable
        self.checked = checked
        self.bounds = bounds
        x1, y1, x2, y2 = bounds
        self.center = ((x1 + x2) // 2, (y1 + y2) // 2)

    def __repr__(self):
        return f"<Node text={self.text!r} desc={self.desc!r} rid={self.rid!r} {self.bounds}>"


def parse_nodes(xml):
    nodes = []
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return nodes
    for el in root.iter("node"):
        m = BOUNDS_RE.match(el.get("bounds", ""))
        if not m:
            continue
        x1, y1, x2, y2 = (int(g) for g in m.groups())
        if x2 <= x1 or y2 <= y1:
            continue
        nodes.append(
            Node(
                text=(el.get("text") or "").strip(),
                desc=(el.get("content-desc") or "").strip(),
                rid=(el.get("resource-id") or "").strip(),
                cls=(el.get("class") or "").strip(),
                clickable=el.get("clickable") == "true",
                checked=el.get("checked") == "true",
                bounds=(x1, y1, x2, y2),
            )
        )
    return nodes


class Ui:
    """封装「抓界面 -> 找元素 -> 点击」这一循环。"""

    def __init__(self, adb):
        self.adb = adb
        self.nodes = []

    def refresh(self):
        self.nodes = parse_nodes(self.adb.dump_xml())
        return self.nodes

    # ---------- 查找 ----------
    def find_all(self, text=None, contains=None, desc=None, rid=None, clickable=None):
        result = []
        for n in self.nodes:
            if text is not None and n.text != text:
                continue
            if contains is not None and contains not in n.text and contains not in n.desc:
                continue
            if desc is not None and n.desc != desc:
                continue
            if rid is not None and rid not in n.rid:
                continue
            if clickable is not None and n.clickable != clickable:
                continue
            result.append(n)
        return result

    def find(self, **kwargs):
        found = self.find_all(**kwargs)
        return found[0] if found else None

    def find_any(self, texts, contains=None, desc=None, rid=None):
        """按候选文本列表依次查找，返回 (命中的文本, 节点)。"""
        for t in texts:
            n = self.find(text=t)
            if n:
                return t, n
        if contains:
            for kw in contains:
                n = self.find(contains=kw)
                if n:
                    return kw, n
        if desc:
            n = self.find(desc=desc)
            if n:
                return desc, n
        if rid:
            n = self.find(rid=rid)
            if n:
                return rid, n
        return None, None

    def find_by_rids(self, rids):
        """按 resource-id 片段列表查找，命中返回 (命中项, 节点)。id 比文字稳定，优先用它。"""
        for r in rids or []:
            n = self.find(rid=r)
            if n:
                return r, n
        return None, None

    def locate(self, rids=None, texts=None):
        """先按 id，再按文字，两者都支持。"""
        label, node = self.find_by_rids(rids)
        if node:
            return label, node
        for t in texts or []:
            n = self.find(text=t)
            if n:
                return t, n
        for t in texts or []:
            n = self.find(contains=t)
            if n:
                return t, n
        return None, None

    def wait_for(self, timeout=5.0, interval=0.35, **kwargs):
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.refresh()
            n = self.find(**kwargs)
            if n:
                return n
            time.sleep(interval)
        return None

    # ---------- 动作 ----------
    def tap_node(self, node, jitter=0):
        x, y = node.center
        if jitter:
            x += random.randint(-jitter, jitter)
            y += random.randint(-jitter, jitter)
        self.adb.tap(x, y)
        return x, y

    def tap_text(self, texts, jitter=0):
        if isinstance(texts, str):
            texts = [texts]
        self.refresh()
        label, node = self.find_any(texts)
        if not node:
            return None
        self.tap_node(node, jitter=jitter)
        return label

    def texts(self):
        """当前界面所有非空文本，便于调试与人工校准。"""
        return [n.text for n in self.nodes if n.text]
