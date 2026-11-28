# -*- coding: utf-8 -*-
"""原子函数：微信窗口初始化（自动化第一步）。

做三件事：

1. 检查微信**已启动 + 已登录**（复用 ``wx_process`` / ``wx_login``）
2. 检查微信**可见窗口只有一个**（多个说明有弹窗/多开，直接报错让用户处理）
3. 把这一个窗口移动到**主屏右半屏**（客户区坐标随之稳定）

    init_window() → 统一结果结构，data 里带 ``hwnd`` / ``desktop`` / ``rect``

⚠️ 只做初始化，不碰聊天内容。加载聊天 / 发消息是后面独立的原子函数。
"""

from __future__ import annotations

import ctypes
from typing import Optional

from ..common.logs import get_logger
from ..common.result import EC, fail, ok
from . import desk, wx_login, wx_process

log = get_logger(__name__)


def _primary_work_area() -> Optional[dict]:
    """主屏工作区（不含任务栏）。"""
    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    r = RECT()
    if not ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):
        return None
    return {"left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom,
            "width": r.right - r.left, "height": r.bottom - r.top}


def _wechat_windows(desktop: str) -> list:
    """某个桌面上属于微信进程的可见顶层窗口。"""
    pids = set(wx_process.pids())
    return [w for w in desk.windows(desktop) if w["pid"] in pids]


def init_window() -> dict:
    """微信窗口初始化。

    Returns:
        data = ``{hwnd, desktop, rect, moved, windows}``
    """
    # 1. 启动 + 登录
    proc = wx_process.check()
    if not proc["ok"]:
        return proc
    login = wx_login.check()
    if not login["ok"]:
        return login

    # 2. 找窗口（隐藏桌面优先，其次主桌面）
    hwnd, desktop_name = desk.find_wechat()
    if not hwnd:
        return fail(EC.ERR_NO_MAIN_WINDOW,
                    "找不到微信主窗口（未打开主界面？）",
                    {"desktop": desk.HIDDEN})

    wins = _wechat_windows(desktop_name)
    if len(wins) != 1:
        log.warning("微信可见窗口 %d 个: %s", len(wins),
                    [(w["title"], w["class"]) for w in wins])
        return fail(EC.ERR_WX_MULTIPLE_WINDOWS,
                    f"微信有 {len(wins)} 个可见窗口，无法确定主窗口"
                    f"（请先关掉多余窗口/弹窗）",
                    {"desktop": desktop_name, "windows": wins})

    win = wins[0]
    if win["hwnd"] != hwnd:
        hwnd = win["hwnd"]

    # 3. 移到主屏右半屏（保持原位置不变时跳过）
    work = _primary_work_area()
    if not work:
        return fail(EC.ERR_INTERNAL, "读取主屏工作区失败")
    half = work["width"] // 2
    x, y = work["left"] + half, work["top"]
    w, h = half, work["height"]

    moved = False
    r = win["rect"]
    if not (abs(r["left"] - x) <= 2 and abs(r["top"] - y) <= 2
            and abs(r["width"] - w) <= 2 and abs(r["height"] - h) <= 2):
        moved = bool(desk.move_window(hwnd, x, y, w, h))
        log.info("窗口移到右半屏 (%d,%d) %dx%d -> %s", x, y, w, h, moved)

    rect = desk.rect(hwnd) or r
    data = {
        "hwnd": hwnd,
        "desktop": desktop_name,
        "wxid": (login.get("data") or {}).get("wxid"),
        "rect": rect,
        "client_origin": desk.client_origin(hwnd),
        "moved": moved,
        "windows": wins,
    }
    return ok(f"微信窗口就绪（{desktop_name}，右半屏 {rect['width']}x{rect['height']}）",
              data)
