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
import time
from typing import Optional

from ..common import config
from ..common.logs import get_logger
from ..common.result import EC, fail, ok
from . import desk, wx_input, wx_login, wx_process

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


WM_CLOSE = 0x0010


def _qt_windows(desktop: str) -> list:
    """某个桌面上属于微信进程的 Qt 顶层窗口（主窗口 + 可能的搜一搜独立窗口）。"""
    pids = set(wx_process.pids())
    return [w for w in desk.windows(desktop)
            if w["pid"] in pids and w["class"].startswith("Qt")]


def close_search_page(hwnd: int, desktop: str) -> bool:
    """关闭「搜一搜」页面（两种形态都处理）。

    1. **内嵌**在主窗口里（``Chrome_RenderWidgetHostHWND`` 子窗口）：
       点「分离」按钮（点位 ``search_split_button``）把它变成独立窗口
       —— ⚠️ 不能按 Esc，那会把整个微信主窗口关掉/最小化。
    2. **独立**窗口（和主窗口一样的 Qt 窗口）：
       直接发 ``WM_CLOSE`` 关掉。

    Returns: 是否已清理干净（没有搜一搜了）。
    """
    embedded = desk.embedded_pages(hwnd)
    others = [w for w in _qt_windows(desktop) if w["hwnd"] != hwnd]
    if not embedded and not others:
        return True

    # 内嵌 -> 先分离
    if embedded:
        pt = config.get_point("search_split_button")
        if pt:
            cx, cy = desk.point_to_client(hwnd, pt)
            log.info("搜一搜是内嵌的，点分离按钮 屏幕(%s,%s) -> 客户区(%s,%s)",
                     pt["x"], pt["y"], cx, cy)
            wx_input.click(hwnd, cx, cy)
            time.sleep(0.9)
        else:
            log.warning("缺少点位 search_split_button，无法分离内嵌搜一搜")

    # 关掉所有非主窗口的 Qt 窗口（分离出来的那个）
    closed = 0
    for w in _qt_windows(desktop):
        if w["hwnd"] == hwnd:
            continue
        log.info("关闭搜一搜窗口 hwnd=%s title=%r", w["hwnd"], w["title"])
        wx_input._send(w["hwnd"], WM_CLOSE, 0, 0)
        closed += 1
    if closed:
        time.sleep(0.4)

    ok_now = not desk.embedded_pages(hwnd) and         not [w for w in _qt_windows(desktop) if w["hwnd"] != hwnd]
    log.info("关闭搜一搜: 关闭 %d 个独立窗口，清理完成=%s", closed, ok_now)
    return ok_now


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

    # 恢复可见并激活（隐藏桌面里的激活不影响主桌面）。
    # 注意：Qt 在"可见但未激活"的窗口上会丢弃 WM_CHAR，必须 SW_RESTORE。
    desk.show(hwnd, restore=True)
    time.sleep(0.3)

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

    # 关掉「搜一搜」页面：内嵌的点分离按钮再关，独立的直接关。
    # ⚠️ 绝不能对主窗口发 Esc —— 那会把整个微信窗口最小化。
    closed_page = False
    embedded = desk.embedded_pages(hwnd)
    others = [w for w in _qt_windows(desktop_name) if w["hwnd"] != hwnd]
    if embedded or others:
        log.info("检测到搜一搜（内嵌=%s 独立=%d），清理", bool(embedded), len(others))
        closed_page = close_search_page(hwnd, desktop_name)
        if not closed_page:
            log.warning("搜一搜没清理干净，后续输入可能失效")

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
        "closed_embedded_page": closed_page,
        "windows": wins,
    }
    return ok(f"微信窗口就绪（{desktop_name}，右半屏 {rect['width']}x{rect['height']}）",
              data)
