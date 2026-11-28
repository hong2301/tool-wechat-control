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


def find_window(desktop: str, title_part: str = "", class_prefix: str = "") -> Optional[int]:
    for w in windows(desktop):
        if title_part and title_part not in w["title"]:
            continue
        if class_prefix and not w["class"].startswith(class_prefix):
            continue
        return w["hwnd"]
    return None


def find_wechat() -> Tuple[Optional[int], str]:
    """找微信主窗口：先隐藏桌面，再主桌面。返回 (hwnd, 所在桌面)。"""
    for desk in (HIDDEN, MAIN):
        hwnd = find_window(desk, "微信", "Qt")
        if hwnd:
            return hwnd, desk
    return None, ""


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
