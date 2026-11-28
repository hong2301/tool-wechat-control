# -*- coding: utf-8 -*-
"""原子函数：独立桌面（Desktop）操作。

Windows 每个登录会话可以有多个 Desktop（锁屏界面也是这么做的）。微信跑在
``HiddenDesk`` 桌面上时，主桌面完全不受影响：不抢焦点、不动鼠标键盘。

    find_wechat()        → (hwnd, desktop_name)  先 HiddenDesk，再 Default
    find_window(desktop, title_part, class_prefix) → hwnd
    windows(desktop)     → [{hwnd, title, class, rect, visible}]
    switch(desktop)      → bool（切换屏幕/输入归属）
    launch_on(desktop, exe, args) → bool
    rect(hwnd) / client_origin(hwnd) / screen_to_client(hwnd, x, y)

约定：所有函数只做一件事、不抛异常（失败返回 None/False/{}），日志交给调用方。
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from typing import List, Optional, Tuple

from ..common.logs import get_logger

log = get_logger(__name__)

HIDDEN = "HiddenDesk"
MAIN = "Default"
DESKTOP_ALL = 0x000F01FF

WEIXIN_EXE = os.path.join(
    os.environ.get("ProgramFiles", r"C:\Program Files"),
    "Tencent", "Weixin", "Weixin.exe")


class _STARTUPINFO(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong), ("lpReserved", ctypes.c_wchar_p),
        ("lpDesktop", ctypes.c_wchar_p), ("lpTitle", ctypes.c_wchar_p),
        ("dwX", ctypes.c_ulong), ("dwY", ctypes.c_ulong),
        ("dwXSize", ctypes.c_ulong), ("dwYSize", ctypes.c_ulong),
        ("dwXCountChars", ctypes.c_ulong), ("dwYCountChars", ctypes.c_ulong),
        ("dwFillAttribute", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
        ("wShowWindow", ctypes.c_ushort), ("cbReserved2", ctypes.c_ushort),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", ctypes.c_void_p), ("hStdOutput", ctypes.c_void_p),
        ("hStdError", ctypes.c_void_p),
    ]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", ctypes.c_void_p), ("hThread", ctypes.c_void_p),
                ("dwProcessId", ctypes.c_ulong), ("dwThreadId", ctypes.c_ulong)]


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


_ENUM_PROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_ssize_t)


def _user32():
    u = ctypes.windll.user32
    u.OpenDesktopW.restype = ctypes.c_void_p
    u.OpenDesktopW.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_bool, ctypes.c_ulong]
    u.CreateDesktopW.restype = ctypes.c_void_p
    u.CreateDesktopW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_void_p,
                                 ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
    u.SwitchDesktop.argtypes = [ctypes.c_void_p]
    u.CloseDesktop.argtypes = [ctypes.c_void_p]
    u.EnumDesktopWindows.argtypes = [ctypes.c_void_p, _ENUM_PROC, ctypes.c_ssize_t]
    u.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
    u.ClientToScreen.argtypes = [ctypes.c_void_p, ctypes.POINTER(POINT)]
    u.ScreenToClient.argtypes = [ctypes.c_void_p, ctypes.POINTER(POINT)]
    u.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    u.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    u.IsWindowVisible.argtypes = [ctypes.c_void_p]
    u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    u.IsWindow.argtypes = [ctypes.c_void_p]
    u.IsWindow.restype = ctypes.c_bool
    u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    return u


def _kernel32():
    k = ctypes.windll.kernel32
    k.CreateProcessW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p,
                                 ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool,
                                 ctypes.c_ulong, ctypes.c_void_p, ctypes.c_wchar_p,
                                 ctypes.POINTER(_STARTUPINFO),
                                 ctypes.POINTER(_PROCESS_INFORMATION)]
    k.CreateProcessW.restype = ctypes.c_bool
    return k


# ---------------------------------------------------------------------------
# ⚠️ 桌面句柄必须**保持打开**：关闭后，该桌面的窗口句柄在当前进程里会失效
# （IsWindow=False / SendMessage 报 1400）。所以这里缓存句柄，进程内不主动关闭。
_DESK_CACHE: dict = {}


def open_desktop(name: str, create: bool = False):
    """打开（并缓存）桌面句柄。调用方不要关闭它。"""
    h = _DESK_CACHE.get(name)
    if h:
        return h
    u = _user32()
    h = u.OpenDesktopW(name, 0, False, DESKTOP_ALL)
    if not h and create:
        h = u.CreateDesktopW(name, None, None, 0, DESKTOP_ALL, None)
    if h:
        _DESK_CACHE[name] = h
    return h


def release_all() -> None:
    """关闭所有缓存的桌面句柄（仅进程退出/显式清理时调用）。"""
    u = _user32()
    for name, h in list(_DESK_CACHE.items()):
        try:
            u.CloseDesktop(h)
        except Exception:
            pass
        _DESK_CACHE.pop(name, None)


def exists(name: str) -> bool:
    return bool(open_desktop(name))


def switch(name: str) -> bool:
    h = open_desktop(name, create=(name == HIDDEN))
    if not h:
        log.warning("切换桌面失败（打不开 %s）", name)
        return False
    ok = bool(_user32().SwitchDesktop(h))
    log.info("切换到桌面 %s: %s", name, ok)
    return ok


def windows(desktop: str, only_visible: bool = True) -> List[dict]:
    """枚举某个桌面上的顶层窗口。"""
    u = _user32()
    hdesk = open_desktop(desktop)
    if not hdesk:
        return []
    out: List[dict] = []

    def _cb(hwnd, _lp):
        if only_visible and not u.IsWindowVisible(hwnd):
            return True
        title = ctypes.create_unicode_buffer(512)
        cls = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(hwnd, title, 512)
        u.GetClassNameW(hwnd, cls, 256)
        r = RECT()
        u.GetWindowRect(hwnd, ctypes.byref(r))
        pid = ctypes.c_ulong()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        out.append({
            "hwnd": int(hwnd or 0),
            "pid": int(pid.value),
            "title": title.value,
            "class": cls.value,
            "rect": {"left": r.left, "top": r.top, "right": r.right,
                     "bottom": r.bottom,
                     "width": r.right - r.left, "height": r.bottom - r.top},
        })
        return True

    u.EnumDesktopWindows(hdesk, _ENUM_PROC(_cb), 0)
    return out


def find_window(desktop: str, title_part: str = "", class_prefix: str = "",
                only_visible: bool = True) -> Optional[int]:
    for w in windows(desktop, only_visible=only_visible):
        if title_part and title_part not in w["title"]:
            continue
        if class_prefix and not w["class"].startswith(class_prefix):
            continue
        return w["hwnd"]
    return None


def find_wechat() -> Tuple[Optional[int], str]:
    """找微信主窗口：先可见窗口，再隐藏窗口（最小化到托盘也能找到）。"""
    for desk_name in (HIDDEN, MAIN):
        hwnd = find_window(desk_name, "微信", "Qt")
        if hwnd:
            return hwnd, desk_name
    for desk_name in (HIDDEN, MAIN):
        hwnd = find_window(desk_name, "微信", "Qt", only_visible=False)
        if hwnd:
            return hwnd, desk_name
    return None, ""


def desktop_of(hwnd: int) -> str:
    """窗口所在的桌面名（HIDDEN / MAIN / 空串）。"""
    if not hwnd:
        return ""
    for name in (HIDDEN, MAIN):
        for w in windows(name, only_visible=False):
            if w["hwnd"] == hwnd:
                return name
    return ""


def current_desktop() -> str:
    u = _user32()
    u.GetForegroundWindow.restype = ctypes.c_void_p
    return desktop_of(int(u.GetForegroundWindow() or 0)) or MAIN


def activate(hwnd: int, settle: float = 0.25) -> bool:
    """确保窗口是它所在桌面的前台窗口（跨桌面时临时切过去再切回）。"""
    target = desktop_of(hwnd)
    if not target:
        return False
    u = _user32()
    u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    u.SetForegroundWindow.restype = ctypes.c_bool
    u.BringWindowToTop.argtypes = [ctypes.c_void_p]

    cur = current_desktop()
    if cur == target:
        return bool(u.SetForegroundWindow(hwnd))
    switch(target)
    time.sleep(settle)
    ok = bool(u.SetForegroundWindow(hwnd))
    time.sleep(0.12)
    switch(cur)
    return ok


def is_visible(hwnd: int) -> bool:
    return bool(_user32().IsWindowVisible(hwnd)) if hwnd else False


def show(hwnd: int, restore: bool = True) -> bool:
    """恢复/显示窗口。

    ⚠️ 必须用 SW_RESTORE（会激活窗口）。用 SW_SHOWNOACTIVATE 恢复出来的窗口
    是可见但未激活状态，Qt 会忽略 WM_CHAR（实测输入全丢）。

    隐藏桌面里的激活不会影响主桌面的焦点。
    """
    if not hwnd:
        return False
    u = _user32()
    u.ShowWindow(hwnd, 9)          # SW_RESTORE：恢复 + 激活
    return u.IsWindowVisible(hwnd)


def launch_on(desktop: str, exe: str, args: str = "", cwd: str = None) -> bool:
    """在指定桌面启动进程（窗口属于那个桌面）。"""
    if not os.path.isfile(exe):
        log.error("启动失败，文件不存在: %s", exe)
        return False
    si = _STARTUPINFO()
    si.cb = ctypes.sizeof(_STARTUPINFO)
    si.lpDesktop = "WinSta0\\" + desktop
    pi = _PROCESS_INFORMATION()
    cmd = f'"{exe}"' + (f" {args}" if args else "")
    ok = bool(_kernel32().CreateProcessW(None, cmd, None, None, False, 0, None,
                                         cwd or os.path.dirname(exe),
                                         ctypes.byref(si), ctypes.byref(pi)))
    log.info("在 %s 启动 %s: %s (pid=%s)", desktop, os.path.basename(exe), ok,
             pi.dwProcessId)
    return ok


# ---------------------------------------------------------------------------
def embedded_pages(hwnd: int) -> list:
    """主窗口里嵌入的 web 渲染页（搜一搜等）子窗口句柄。

    微信 4.x 正常聊天界面没有这种子窗口；打开「搜一搜」会新建一个
    ``Chrome_RenderWidgetHostHWND``，它会盖住聊天区并吃掉键盘消息。
    """
    if not hwnd:
        return []
    u = _user32()
    u.EnumChildWindows.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ssize_t]
    u.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    out = []

    def _cb(ch, _lp):
        cls = ctypes.create_unicode_buffer(128)
        u.GetClassNameW(ch, cls, 128)
        if "Chrome_RenderWidgetHostHWND" in cls.value:
            out.append(int(ch or 0))
        return True

    u.EnumChildWindows(hwnd, _ENUM_PROC(_cb), 0)
    return out


def has_embedded_page(hwnd: int) -> bool:
    return bool(embedded_pages(hwnd))


def rect(hwnd: int) -> Optional[dict]:
    r = RECT()
    if not _user32().GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return {"left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom,
            "width": r.right - r.left, "height": r.bottom - r.top}


def client_origin(hwnd: int) -> Optional[Tuple[int, int]]:
    """客户区左上角的屏幕坐标。"""
    p = POINT(0, 0)
    if not _user32().ClientToScreen(hwnd, ctypes.byref(p)):
        return None
    return p.x, p.y


def point_to_client(hwnd: int, point: dict) -> Tuple[int, int]:
    """点位（屏幕绝对坐标 dict{x,y}）→ 客户区坐标。

    点位不在窗口内时**不点击**由调用方用 :func:`point_in_window` 判断；
    这里把输入/输出都记到 debug 日志，方便排查「点了没反应」。
    """
    if not point:
        return (0, 0)
    sx, sy = int(point["x"]), int(point["y"])
    got = screen_to_client(hwnd, sx, sy)
    log.debug("point_to_client 屏幕(%s,%s) -> 客户区(%s) 在窗口内=%s",
              sx, sy, got, point_in_window(hwnd, point))
    return got or (sx, sy)


def point_in_window(hwnd: int, point: dict) -> bool:
    """点位（屏幕绝对坐标）是否落在窗口矩形内。

    窗口外坐标交给 ``ScreenToClient`` 也"能算"出结果（可能是负数、可能
    比屏幕还大），但那个值没有意义 —— 点了也不会落在控件上。所以点击前
    先判断，不在就不点。
    """
    if not point:
        return False
    r = rect(hwnd)
    if not r:
        return False
    try:
        x, y = int(point["x"]), int(point["y"])
    except (KeyError, TypeError, ValueError):
        return False
    return (r["left"] <= x < r["right"]) and (r["top"] <= y < r["bottom"])


def screen_to_client(hwnd: int, x: int, y: int) -> Optional[Tuple[int, int]]:
    p = POINT(x, y)
    if not _user32().ScreenToClient(hwnd, ctypes.byref(p)):
        return None
    return p.x, p.y


def move_window(hwnd: int, x: int, y: int, w: int, h: int,
                activate: bool = False) -> bool:
    """移动窗口。默认不激活（SWP_NOACTIVATE），避免抢前台。"""
    SWP_NOACTIVATE = 0x0010
    SWP_SHOWWINDOW = 0x0040
    flags = SWP_SHOWWINDOW | (0 if activate else SWP_NOACTIVATE)
    return bool(_user32().SetWindowPos(hwnd, None, x, y, w, h, flags))
