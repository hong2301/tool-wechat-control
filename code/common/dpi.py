# -*- coding: utf-8 -*-
"""DPI 感知。

点位是**物理像素**（用 ``鼠标坐标.ps1`` 量的，PowerShell 是 system DPI aware）。
Python 进程默认是 DPI unaware，在 125%/150% 缩放下 Windows 会把坐标虚拟化成
逻辑像素 —— 那样点位就会整体偏移。所以进程一启动就要声明成 per-monitor aware。

必须在**创建任何窗口之前**调用（入口函数第一件事）。
"""

import ctypes

from .logs import get_logger

log = get_logger(__name__)

_done = False


def enable() -> str:
    """尽量申请最高的 DPI 感知级别，返回实际级别名。"""
    global _done
    if _done:
        return current()
    _done = True

    u = ctypes.windll.user32
    # PER_MONITOR_AWARE_V2 = -4（Win10 1703+）
    try:
        if u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            log.debug("DPI: per-monitor v2")
            return current()
    except Exception:
        pass
    # PER_MONITOR_DPI_AWARE = 2（Win8.1+）
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        log.debug("DPI: per-monitor")
        return current()
    except Exception:
        pass
    # SYSTEM_DPI_AWARE（Vista+）
    try:
        if u.SetProcessDPIAware():
            log.debug("DPI: system aware")
            return current()
    except Exception:
        pass
    log.warning("DPI 感知设置失败，点位在缩放屏幕上可能偏移")
    return current()


def current() -> str:
    """当前进程的 DPI 感知级别。"""
    names = {0: "unaware", 1: "system", 2: "per-monitor"}
    try:
        u = ctypes.windll.user32
        str_p = ctypes.windll.shcore.GetThreadDpiAwarenessContext
        return "unknown"
    except Exception:
        pass
    try:
        ctx = ctypes.windll.user32.GetThreadDpiAwarenessContext()
        val = ctypes.windll.user32.GetAwarenessFromDpiAwarenessContext(ctx)
        return names.get(val, f"ctx={val}")
    except Exception:
        pass
    try:
        return names.get(ctypes.windll.shcore.GetProcessDpiAwareness(None), "unknown")
    except Exception:
        return "unknown"
