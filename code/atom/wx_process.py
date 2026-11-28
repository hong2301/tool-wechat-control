# -*- coding: utf-8 -*-
"""原子函数：检查微信是否启动。

纯 ``ctypes`` 调 Win32 API，不依赖 pywin32 / psutil。

    is_running()  → bool
    pids()        → [int, ...]
    windows()     → [{hwnd, title, visible, pid, class}, ...]
    main_window() → hwnd | None
    check()       → 统一结果结构

「启动」只表示进程存在，**不代表已登录**——登录判定见 :mod:`atom.wx_login`。
"""

from __future__ import annotations

import ctypes
import sys
from typing import List, Optional

from ..common.logs import get_logger
from ..common.result import EC, fail, ok

log = get_logger(__name__)

# 覆盖 3.x（WeChat.exe）与 4.x（Weixin.exe）
WECHAT_EXES = {"wechat.exe", "weixin.exe"}
# 小程序 / 公众号文章 / 搜一搜 容器进程（搜一搜窗口属于它，不是 Weixin.exe）
WECHAT_APPEX = "wechatappex.exe"

TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


def _is_windows() -> bool:
    return sys.platform.startswith("win")


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_ulong),
        ("cntUsage", ctypes.c_ulong),
        ("th32ProcessID", ctypes.c_ulong),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", ctypes.c_ulong),
        ("cntThreads", ctypes.c_ulong),
        ("th32ParentProcessID", ctypes.c_ulong),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", ctypes.c_ulong),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


if _is_windows():
    _WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
else:  # pragma: no cover - 仅为了在非 Windows 上能 import
    _WNDENUMPROC = None


def _kernel32():
    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_ulong, ctypes.c_ulong]
    k32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W)]
    k32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W)]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    return k32


def _user32():
    u32 = ctypes.windll.user32
    u32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    u32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    return u32


def pids_by_exe(exe_names) -> List[int]:
    """按可执行文件名枚举 PID（不区分大小写）。"""
    if not _is_windows() or not exe_names:
        return []
    want = {n.lower() for n in exe_names}
    k32 = _kernel32()
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return []
    out: List[int] = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if k32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                if (entry.szExeFile or "").lower() in want:
                    out.append(int(entry.th32ProcessID))
                if not k32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        k32.CloseHandle(snap)
    return out


def process_map() -> dict:
    """``{pid: exe 名}`` 快照（Toolhelp，1~2ms）。"""
    if not _is_windows():
        return {}
    k32 = _kernel32()
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return {}
    out = {}
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if k32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                out[int(entry.th32ProcessID)] = entry.szExeFile or ""
                if not k32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        k32.CloseHandle(snap)
    return out


def process_name(pid: int) -> str:
    """PID → exe 名（拿不到返回空串）。"""
    return process_map().get(int(pid or 0), "")


def is_wechat_process(pid: int) -> bool:
    return process_name(pid).lower() in WECHAT_EXES


def pids() -> List[int]:
    """当前所有微信主进程 PID。"""
    ps = pids_by_exe(WECHAT_EXES)
    log.debug("微信进程: %s", ps or "未运行")
    return ps


def appex_pids() -> List[int]:
    """微信内嵌容器（WeChatAppEx.exe）的进程 PID——搜一搜窗口属于它。"""
    return pids_by_exe([WECHAT_APPEX])


def is_running() -> bool:
    """微信进程是否在运行。"""
    return bool(pids())


def windows(only_visible: bool = True, pid_filter=None) -> List[dict]:
    """枚举顶层窗口；``pid_filter`` 为 PID 集合时只返回这些进程的窗口。"""
    if not _is_windows():
        return []
    u32 = _user32()
    want = set(pid_filter) if pid_filter is not None else None
    exe_by_pid = process_map()
    out: List[dict] = []

    def _cb(hwnd, _lparam):
        pid = ctypes.c_ulong()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if want is not None and pid.value not in want:
            return True
        visible = bool(u32.IsWindowVisible(hwnd))
        if only_visible and not visible:
            return True
        title = ctypes.create_unicode_buffer(512)
        cls = ctypes.create_unicode_buffer(256)
        u32.GetWindowTextW(hwnd, title, 512)
        u32.GetClassNameW(hwnd, cls, 256)
        out.append({
            "hwnd": int(hwnd or 0),
            "title": title.value,
            "class": cls.value,
            "visible": visible,
            "pid": int(pid.value),
            "exe": exe_by_pid.get(int(pid.value), ""),
        })
        return True

    u32.EnumWindows(_WNDENUMPROC(_cb), 0)
    return out


def main_window() -> Optional[int]:
    """微信主窗口句柄：可见、属于微信进程、标题含「微信/WeChat」、面积最大者。

    ⚠️ **必须按 PID 过滤**：只按标题找会误命中别的程序（打开本项目的 VS Code
    标题就是「微信控制器 - Visual Studio Code」），曾导致把 VS Code 当成微信操作。
    """
    if not _is_windows():
        return None
    ws = [w for w in windows(only_visible=True, pid_filter=pids())
          if "微信" in w["title"] or "wechat" in w["title"].lower()]
    if not ws:
        return None

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    u32 = _user32()
    u32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]

    def area(hwnd):
        r = RECT()
        u32.GetWindowRect(hwnd, ctypes.byref(r))
        return max(0, r.right - r.left) * max(0, r.bottom - r.top)

    return max(ws, key=lambda w: area(w["hwnd"]))["hwnd"]


def window_rect(hwnd: int):
    """窗口屏幕矩形 ``{left, top, right, bottom, width, height}``；失败返回 None。"""
    if not _is_windows() or not hwnd:
        return None

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    u32 = _user32()
    u32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
    r = RECT()
    if not u32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return {
        "left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom,
        "width": r.right - r.left, "height": r.bottom - r.top,
    }


def window_info(hwnd: int) -> Optional[dict]:
    """主窗口/任意窗口的详情：标题、类名、矩形、是否可见。"""
    if not _is_windows() or not hwnd:
        return None
    for w in windows(only_visible=False, pid_filter=set(pids())):
        if w["hwnd"] == hwnd:
            w = dict(w)
            w["rect"] = window_rect(hwnd)
            return w
    rect = window_rect(hwnd)
    return {"hwnd": hwnd, "rect": rect} if rect else None


def info() -> dict:
    """进程 + 窗口快照（诊断用）。"""
    ps = pids()
    return {
        "platform_ok": _is_windows(),
        "running": bool(ps),
        "pids": ps,
        "exe_names": sorted(WECHAT_EXES),
        "main_window": main_window() if ps else None,
        "windows": windows(only_visible=True, pid_filter=ps) if ps else [],
    }


def check() -> dict:
    """检查微信是否启动，返回统一结果结构。"""
    if not _is_windows():
        return fail(EC.ERR_NOT_WINDOWS, f"当前平台 {sys.platform} 不支持进程检测")
    ps = pids()
    if not ps:
        return fail(EC.ERR_WECHAT_NOT_RUNNING,
                    "微信未运行（未找到 Weixin.exe / WeChat.exe 进程）",
                    {"running": False, "pids": []})
    hwnd = main_window()
    log.info("微信运行中 pids=%s main_window=%s", ps, hwnd)
    return ok(f"微信正在运行（PID: {', '.join(map(str, ps))}）",
              {"running": True, "pids": ps, "main_window": hwnd})
