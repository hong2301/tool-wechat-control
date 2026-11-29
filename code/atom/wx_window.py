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


# 微信 4.x 的窗口类：
#   主窗口      Qt51514QWindowIcon
#   搜一搜/搜索弹层  Qt51514QWindowToolSaveBits   ← 关键
#   托盘消息窗  Qt51514WxTrayIconMessageWindowClass（要排除）
QT_WINDOW_PREFIX = "Qt51514QWindow"


def _qt_windows(desktop: str) -> list:
    """某个桌面上属于微信进程的 Qt 主窗口 / 搜一搜窗口。"""
    pids = set(wx_process.pids())
    return [w for w in desk.windows(desktop)
            if w["pid"] in pids and w["class"].startswith(QT_WINDOW_PREFIX)]


def _close_qt_window(win: int) -> bool:
    """关一个独立 Qt 窗口：WM_CLOSE -> SC_CLOSE -> 点右上角 ×。"""
    u = ctypes.windll.user32
    u.IsWindow.argtypes = [ctypes.c_void_p]
    u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                               ctypes.c_size_t, ctypes.c_ssize_t]

    u.SendMessageW(win, 0x0010, 0, 0)      # WM_CLOSE
    time.sleep(0.3)
    if not u.IsWindow(win):
        return True
    u.SendMessageW(win, 0x0112, 0xF060, 0)  # WM_SYSCOMMAND SC_CLOSE
    time.sleep(0.3)
    if not u.IsWindow(win):
        return True
    r = desk.rect(win)
    if r and r["width"] > 80:
        wx_input.click(win, r["width"] - 20, 20)   # 点右上角 ×
        time.sleep(0.4)
    return not u.IsWindow(win)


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
    others = _search_windows(desktop, hwnd)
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

    # 关掉搜一搜窗口（AppEx 容器 / 分离出来的 Qt 窗口）
    closed = 0
    for w in _search_windows(desktop, hwnd):
        log.info("关闭搜一搜窗口 hwnd=%s title=%r class=%r",
                 w["hwnd"], w["title"], w["class"])
        if _close_qt_window(w["hwnd"]):
            closed += 1
    if closed:
        time.sleep(0.4)

    ok_now = not desk.embedded_pages(hwnd) and not _search_windows(desktop, hwnd)
    log.info("关闭搜一搜: 关闭 %d 个独立窗口，清理完成=%s", closed, ok_now)
    return ok_now


def _appex_windows(desktop: str) -> list:
    """WeChatAppEx.exe（搜一搜/小程序容器）的窗口。"""
    pids = set(wx_process.appex_pids())
    return [w for w in desk.windows(desktop) if w["pid"] in pids]


def _search_windows(desktop: str, main_hwnd: int) -> list:
    """所有「搜一搜」候选窗口：AppEx 窗口 + 非主窗口的 Qt 窗口。"""
    out = list(_appex_windows(desktop))
    for w in _qt_windows(desktop):
        if w["hwnd"] != main_hwnd:
            out.append(w)
    return out


# 进程内是否已经激活过一次（新进程第一轮操作时需要，之后窗口保持激活）
_ACTIVATED = False


def _wechat_windows(desktop: str) -> list:
    """某个桌面上属于微信进程的可见顶层窗口。"""
    pids = set(wx_process.pids())
    return [w for w in desk.windows(desktop) if w["pid"] in pids]


_READY = {}          # 缓存「窗口已就绪」：{'hwnd':..., 'rect':{...}}
_RECT_TOL = 8        # 位置允许的误差（像素）


def _target_side_rect() -> dict:
    work = _primary_work_area() or {}
    if not work:
        return {}
    side = str(config.load_config().get("window_side") or "right").lower()
    half = work["width"] // 2
    x = work["left"] if side == "left" else work["left"] + half
    return {"left": x, "top": work["top"], "right": x + half,
            "bottom": work["top"] + work["height"],
            "width": half, "height": work["height"]}


def _rect_ok(cur: dict, tgt: dict) -> bool:
    if not cur or not tgt:
        return False
    return (abs(cur["left"] - tgt["left"]) <= _RECT_TOL and
            abs(cur["top"] - tgt["top"]) <= _RECT_TOL and
            abs(cur["width"] - tgt["width"]) <= _RECT_TOL and
            abs(cur["height"] - tgt["height"]) <= _RECT_TOL)


def _cached_ready():
    """上次就绪的窗口如果还在、位置还对，直接复用它。

    reply 是常驻进程，每发一条消息都完整走一遍 init_window（找窗口 + 激活
    + 移动 + 多次 sleep）约 0.95s。大部分时候窗口根本没动过。
    """
    h = _READY.get("hwnd")
    if not h:
        return None
    try:
        if not ctypes.windll.user32.IsWindow(ctypes.c_void_p(int(h))):
            return None
    except Exception:
        return None
    cur = desk.rect(h)
    if not cur or not desk.is_visible(h):
        return None
    if not _rect_ok(cur, _target_side_rect()):
        return None
    return {"hwnd": h, "desktop": desk.desktop_of(h), "rect": cur,
            "moved": False, "cached": True}


def init_window() -> dict:
    """微信窗口初始化。

    Returns:
        data = ``{hwnd, desktop, rect, moved, windows}``
    """
    # 0. 窗口没动过就直接复用 —— 一次省掉「枚举全部进程 + 查账号目录 +
    #    恢复显示 + 移动窗口」约 1 秒。窗口还在就说明进程还在、也还登录着；
    #    微信重启/窗口关掉时 IsWindow 会失败，自然退回完整流程。
    _hit = _cached_ready()
    if _hit:
        log.debug("窗口已就绪（缓存命中）hwnd=%s", _hit["hwnd"])
        return ok(f"微信窗口就绪（{_hit['desktop']}，缓存）", _hit)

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

    # 先清掉「搜一搜」（内嵌 / 独立），否则它会占着窗口并吃掉输入
    embedded = desk.embedded_pages(hwnd)
    others = _search_windows(desktop_name, hwnd)
    if embedded or others:
        log.info("检测到搜一搜（内嵌=%s 独立=%d），清理", bool(embedded), len(others))
        closed_page = bool(close_search_page(hwnd, desktop_name))
        time.sleep(0.2)

    # 只做「恢复显示」，**不切桌面**（切桌面会让屏幕闪一下，用户不需要）。
    # 窗口的激活状态是全局的：只要之前激活过（微信启动/手动点过）就一直有效。
    if not desk.is_visible(hwnd):
        log.info("窗口不可见，恢复显示")
        desk.show(hwnd, restore=True)
        time.sleep(0.15)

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
    others = _search_windows(desktop_name, hwnd)
    if embedded or others:
        log.info("检测到搜一搜（内嵌=%s 独立=%d），清理", bool(embedded), len(others))
        closed_page = close_search_page(hwnd, desktop_name)
        if not closed_page:
            log.warning("搜一搜没清理干净，后续输入可能失效")

    # 3. 移到主屏的指定半边（window_side: right / left，默认 right）
    work = _primary_work_area()
    if not work:
        return fail(EC.ERR_INTERNAL, "读取主屏工作区失败")
    side = str(config.load_config().get("window_side") or "right").lower()
    half = work["width"] // 2
    x = work["left"] if side == "left" else work["left"] + half
    y, w, h = work["top"], half, work["height"]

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
        "side": side,
        "closed_embedded_page": closed_page,
        "windows": wins,
    }
    global _READY
    _READY = {"hwnd": hwnd, "rect": rect}
    return ok(f"微信窗口就绪（{desktop_name}，{side} 半屏 "
              f"{rect['width']}x{rect['height']}）", data)
