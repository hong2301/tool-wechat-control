# -*- coding: utf-8 -*-
"""原子函数：窗口输入原语（全部走窗口消息，不碰真实鼠标键盘）。

微信 4.x 的实测结论（隐藏桌面里）：

- ``PostMessage`` 微信**不响应**，必须 ``SendMessage``（同步）
- 失焦时键盘消息会被 Qt 丢弃；隐藏桌面里的窗口不受影响（本来就没焦点）
- 中文可以直接用 ``WM_CHAR`` 送 Unicode 码点，不需要输入法

    click(hwnd, x, y)          点击客户区坐标
    select_all(hwnd)           Ctrl+A
    clear(hwnd)                全选 + Delete
    type_text(hwnd, text)      WM_CHAR 逐字（支持中文）
    press_key(hwnd, vk)        按下+松开
    press_enter(hwnd)          回车（KEYDOWN + CHAR(0x0D) + KEYUP）
"""

from __future__ import annotations

import ctypes
import time
from typing import Optional

from ..common.logs import get_logger

log = get_logger(__name__)

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102

MK_LBUTTON = 0x0001

VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_DELETE = 0x2E
VK_BACK = 0x08
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_A = 0x41

SMTO_ABORTIFHUNG = 0x0002


def _u32():
    u = ctypes.windll.user32
    u.SendMessageTimeoutW.restype = ctypes.c_size_t
    u.SendMessageTimeoutW.argtypes = [
        ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t,
        ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t)]
    return u


def _send(hwnd: int, msg: int, wparam: int, lparam: int,
          timeout_ms: int = 1500) -> bool:
    """同步发送窗口消息（带超时，避免对方卡死时拖住调用方）。

    ⚠️ SendMessageTimeoutW 的返回值是**窗口过程的返回值**，不是成功标志：
    WM_CHAR 的窗口过程就返回 0。只有「返回 0 且 GetLastError != 0」才是失败
    （典型是 ERROR_TIMEOUT 1460）。
    """
    if not hwnd:
        return False
    ctypes.windll.kernel32.SetLastError(0)
    out = ctypes.c_size_t(0)
    r = _u32().SendMessageTimeoutW(hwnd, msg, wparam & 0xFFFFFFFFFFFFFFFF,
                                   lparam, SMTO_ABORTIFHUNG, timeout_ms,
                                   ctypes.byref(out))
    if r:
        return True
    return ctypes.GetLastError() == 0


def make_lparam(x: int, y: int) -> int:
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


# ---------------------------------------------------------------------------
def click(hwnd: int, x: int, y: int, settle: float = 0.05) -> bool:
    """点击客户区坐标（先移过去，让 Qt 有 hover 状态）。"""
    lp = make_lparam(x, y)
    ok = _send(hwnd, WM_MOUSEMOVE, 0, lp)
    ok = _send(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lp) and ok
    time.sleep(settle)
    ok = _send(hwnd, WM_LBUTTONUP, 0, lp) and ok
    log.debug("click (%s,%s) -> %s", x, y, ok)
    return ok


def key_down(hwnd: int, vk: int, scan: int = 0) -> bool:
    lp = 0x00000001 | ((scan & 0xFF) << 16)
    return _send(hwnd, WM_KEYDOWN, vk, lp)


def key_up(hwnd: int, vk: int, scan: int = 0) -> bool:
    lp = 0xC0000001 | ((scan & 0xFF) << 16)
    return _send(hwnd, WM_KEYUP, vk, lp)


def press_key(hwnd: int, vk: int, scan: int = 0, settle: float = 0.03) -> bool:
    ok = key_down(hwnd, vk, scan)
    time.sleep(settle)
    ok = key_up(hwnd, vk, scan) and ok
    return ok


def select_all(hwnd: int) -> bool:
    """Ctrl+A（含 WM_CHAR 0x01，Qt 有时只认字符）。"""
    ok = key_down(hwnd, VK_CONTROL)
    ok = key_down(hwnd, VK_A) and ok
    _send(hwnd, WM_CHAR, 0x01, 1)
    time.sleep(0.02)
    ok = key_up(hwnd, VK_A) and ok
    ok = key_up(hwnd, VK_CONTROL) and ok
    return ok


def clear(hwnd: int, count: int = 60, per_key: float = 0.006) -> bool:
    """清空输入框：连发退格（到头就不再动，安全）。

    ⚠️ **不能用 Ctrl+A**：微信是 Qt，判断 Ctrl 用的是真实键盘状态
    （`GetKeyState`），窗口消息里的 `WM_KEYDOWN VK_CONTROL` 改不了它，
    结果 `A` 被当成普通字符打进输入框（实测污染成 "A在五和A..."）。
    """
    ok = True
    for _ in range(max(1, int(count))):
        key_down(hwnd, VK_BACK)
        key_up(hwnd, VK_BACK)
        time.sleep(per_key)
    return ok


def type_text(hwnd: int, text: str, per_char: float = 0.05) -> bool:
    """逐字 WM_CHAR（中文直接送 Unicode 码点；emoji 按 UTF-16 代理对拆开发）。"""
    ok = True
    for ch in text:
        cp = ord(ch)
        if cp > 0xFFFF:
            cp -= 0x10000
            hi = 0xD800 + (cp >> 10)
            lo = 0xDC00 + (cp & 0x3FF)
            ok = _send(hwnd, WM_CHAR, hi, 1) and ok
            ok = _send(hwnd, WM_CHAR, lo, 1) and ok
        else:
            ok = _send(hwnd, WM_CHAR, cp, 1) and ok
        time.sleep(per_char)
    log.debug("type_text %r -> %s", text, ok)
    return ok


def press_enter(hwnd: int, settle: float = 0.15) -> bool:
    """回车：KEYDOWN + CHAR(0x0D) + KEYUP（微信对 WM_CHAR 命中也认）。"""
    ok = key_down(hwnd, VK_RETURN)
    time.sleep(0.02)
    _send(hwnd, WM_CHAR, 0x0D, 1)
    time.sleep(0.02)
    ok = key_up(hwnd, VK_RETURN) and ok
    time.sleep(settle)
    return ok


# ---------------------------------------------------------------------------
# 真实键盘/鼠标（SendInput）：作用于**当前活动桌面**的前台窗口。
# 隐藏桌面活动、微信在前台时可用；主桌面活动时打不到微信。
# ---------------------------------------------------------------------------
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
INPUT_KEYBOARD = 1
INPUT_MOUSE = 0
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.c_size_t)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


def _send_input(events: list) -> bool:
    if not events:
        return True
    u = ctypes.windll.user32
    u.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int]
    u.SendInput.restype = ctypes.c_uint
    arr = (_INPUT * len(events))(*events)
    return u.SendInput(len(events), arr, ctypes.sizeof(_INPUT)) == len(events)


def _key_event(vk: int) -> list:
    return [
        _INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=_KEYBDINPUT(vk, 0, 0, 0, 0))),
        _INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=_KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, 0))),
    ]


def type_input(text: str, per_char: float = 0.02) -> bool:
    """真实键盘输入（SendInput + KEYEVENTF_UNICODE，中文/emoji 都能打）。

    ⚠️ 只作用于**当前活动桌面**的前台窗口；微信在隐藏桌面时，先切到隐藏桌面。
    """
    ok = True
    for ch in text:
        code = ord(ch)
        if code > 0xFFFF:
            code -= 0x10000
            units = [0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)]
        else:
            units = [code]
        for unit in units:
            events = [
                _INPUT(type=INPUT_KEYBOARD,
                       u=_INPUTUNION(ki=_KEYBDINPUT(0, unit, KEYEVENTF_UNICODE, 0, 0))),
                _INPUT(type=INPUT_KEYBOARD,
                       u=_INPUTUNION(ki=_KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0))),
            ]
            ok = _send_input(events) and ok
            time.sleep(per_char)
    return ok


def press_input(vk: int) -> bool:
    """真实按键（如回车 VK_RETURN）。"""
    return _send_input(_key_event(vk))


def click_input(x: int, y: int) -> bool:
    """真实鼠标点击（屏幕绝对坐标）。"""
    u = ctypes.windll.user32
    u.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    u.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    ok = True
    for flag in (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP):
        ok = _send_input([_INPUT(type=INPUT_MOUSE,
                                 u=_INPUTUNION(mi=_MOUSEINPUT(0, 0, 0, flag, 0, 0)))]) and ok
        time.sleep(0.03)
    return ok


def press_escape(hwnd: int, settle: float = 0.1) -> bool:
    ok = press_key(hwnd, VK_ESCAPE)
    time.sleep(settle)
    return ok


def backspace(hwnd: int, count: int = 1) -> bool:
    ok = True
    for _ in range(count):
        ok = press_key(hwnd, VK_BACK) and ok
        time.sleep(0.02)
    return ok
