# -*- coding: utf-8 -*-
"""原子函数：发送文件。

前置条件：窗口已初始化 + 目标聊天已加载。
**本原子不自己做这两步**，由功能函数保证顺序。

流程：
    点击「文件」按钮（点位 ``send_file_button``）
      → 等文件选择器（标准 #32770 对话框）
      → 把绝对路径写进「文件名」输入框（直接发 WM_CHAR 给 Edit 子窗口）
      → 点「打开」按钮
      → 检查对话框是否关闭：还开着 = 发送失败（路径无效/文件不存在），关掉它并报错

    send_file(path, hwnd=None) → 统一结果结构
"""

from __future__ import annotations

import ctypes
import os
import time

from ..common import config
from ..common.logs import get_logger
from ..common.result import EC, fail, ok
from . import desk, wx_input

log = get_logger(__name__)

BM_CLICK = 0x00F5
WM_COMMAND = 0x0111
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
IDOK = 1
IDCANCEL = 2
WM_CLOSE = 0x0010


def _u32():
    u = ctypes.windll.user32
    u.IsWindow.argtypes = [ctypes.c_void_p]
    u.IsWindow.restype = ctypes.c_bool
    u.EnumChildWindows.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ssize_t]
    u.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    u.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                               ctypes.c_size_t, ctypes.c_ssize_t]
    u.SendMessageW.restype = ctypes.c_ssize_t
    return u


def _hwnd(hwnd: int = None) -> int:
    if hwnd:
        return hwnd
    h, _desk = desk.find_wechat()
    return h or 0


def _children(dlg: int) -> list:
    """对话框的全部子窗口 [(hwnd, class, text)]。"""
    u = _u32()
    rows = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_ssize_t)

    def _cb(h, _lp):
        cls = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(h, cls, 64)
        txt = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(h, txt, 256)
        rows.append((int(h or 0), cls.value, txt.value))
        return True

    u.EnumChildWindows(dlg, proc(_cb), 0)
    return rows


def _get_text(h: int) -> str:
    u = _u32()
    n = u.SendMessageW(h, WM_GETTEXTLENGTH, 0, 0)
    buf = ctypes.create_unicode_buffer(int(n) + 2)
    u.SendMessageW(h, WM_GETTEXT, int(n) + 2, ctypes.addressof(buf))
    return buf.value


def _wait_dialog(desktop_name: str, before: set, timeout: float):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for w in desk.windows(desktop_name):
            if w["hwnd"] in before or w["rect"]["width"] < 200:
                continue
            return w
        time.sleep(0.12)
    return None


def _cancel_dialog(dlg: int) -> None:
    """关闭失败的文件选择器（点取消，再不行 WM_CLOSE）。"""
    u = _u32()
    for h, cls, txt in _children(dlg):
        if cls == "Button" and ("取消" in txt):
            u.SendMessageW(h, BM_CLICK, 0, 0)
            break
    else:
        u.SendMessageW(dlg, WM_COMMAND, IDCANCEL, 0)
    time.sleep(0.3)
    if u.IsWindow(dlg):
        u.SendMessageW(dlg, WM_CLOSE, 0, 0)


def send_file(path: str, hwnd: int = None, wait: float = 1.2,
              timeout: float = 4.0) -> dict:
    """在当前聊天里发送一个文件。

    Args:
        path: 文件路径（相对路径会转成绝对路径）
        hwnd: 微信主窗口；省略时自动找
        wait: 点「打开」后等待时间（秒）
        timeout: 等文件选择器出现的超时（秒）

    Returns:
        data = ``{hwnd, path, dialog_hwnd}``
    """
    if not path:
        return fail(EC.ERR_UNSUPPORTED, "未提供文件路径")
    abs_path = os.path.abspath(str(path))
    if not os.path.isfile(abs_path):
        return fail(EC.ERR_NO_DB_DIR, f"文件不存在: {abs_path}")

    h = _hwnd(hwnd)
    if not h:
        return fail(EC.ERR_NO_MAIN_WINDOW, "找不到微信主窗口（先做窗口初始化）")

    pt = config.get_point("send_file_button")
    if not pt:
        return fail(EC.ERR_NO_POINT,
                    "缺少点位 send_file_button（聊天里的文件按钮）")

    desktop_name = desk.HIDDEN if desk.find_window(desk.HIDDEN, "微信", "Qt") else desk.MAIN
    before = {w["hwnd"] for w in desk.windows(desktop_name)}

    if not desk.point_in_window(h, pt):
        return fail(EC.ERR_NO_POINT,
                    f"点位 send_file_button {pt} 不在微信窗口内（窗口/分辨率变了？）")
    cx, cy = desk.point_to_client(h, pt)
    log.info("发送文件 %s（文件按钮屏幕 %s,%s -> 客户区 %s,%s）",
             abs_path, pt["x"], pt["y"], cx, cy)
    wx_input.click(h, cx, cy)

    dialog = _wait_dialog(desktop_name, before, timeout)
    if not dialog:
        return fail(EC.ERR_NO_FILE_DIALOG,
                    "点击文件按钮后没出现文件选择器（检查点位 send_file_button）",
                    {"hwnd": h, "point": pt})
    dlg = dialog["hwnd"]
    log.info("文件选择器 hwnd=%s title=%r", dlg, dialog["title"])
    time.sleep(0.3)

    # 文件名输入框：对话框里第一个 Edit（焦点自动在这）
    edit = next((c[0] for c in _children(dlg) if c[1] == "Edit"), None)
    if not edit:
        _cancel_dialog(dlg)
        return fail(EC.ERR_NO_FILE_DIALOG, "文件选择器里找不到文件名输入框",
                    {"dialog_hwnd": dlg})

    wx_input.clear(edit)
    time.sleep(0.05)
    wx_input.type_text(edit, abs_path, per_char=0.01)
    time.sleep(0.15)

    typed = _get_text(edit)
    if typed != abs_path:
        _cancel_dialog(dlg)
        return fail(EC.ERR_INPUT,
                    f"路径没有完整输入（实际: {typed!r}）",
                    {"dialog_hwnd": dlg, "typed": typed})

    # 点「打开」；找不到按钮就用 IDOK
    u = _u32()
    button = next((c[0] for c in _children(dlg)
                   if c[1] == "Button" and "打开" in c[2]), None)
    if button:
        u.SendMessageW(button, BM_CLICK, 0, 0)
    else:
        u.SendMessageW(dlg, WM_COMMAND, IDOK, 0)
    time.sleep(wait)

    # 对话框还在 = 选中失败（路径无效/文件不存在）
    if u.IsWindow(dlg):
        _cancel_dialog(dlg)
        log.warning("文件选择失败（对话框未关闭）: %s", abs_path)
        return fail(EC.ERR_FILE_SEND_FAILED,
                    f"文件选择失败，选择器没有关闭（检查文件是否存在/路径是否有效）: {abs_path}",
                    {"dialog_hwnd": dlg, "path": abs_path})

    # 对话框关闭 = 文件已选中（在聊天输入框里待发送），还要再回车才真正发出
    time.sleep(0.8)
    wx_input.press_enter(h, settle=0.6)
    log.info("文件已选中并回车发送: %s", abs_path)

    return ok(f"已发送文件: {os.path.basename(abs_path)}",
              {"hwnd": h, "path": abs_path, "dialog_hwnd": dlg})
