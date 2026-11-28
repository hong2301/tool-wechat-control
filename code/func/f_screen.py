# -*- coding: utf-8 -*-
"""屏幕 / DPI 自检：部署到新机器时确认点位坐标系没跑偏。

    python code/cli.py dpi

输出里的关键三项：
- ``awareness`` 必须是 ``per-monitor`` 或 ``system``（不能是 ``unaware``）
- ``scale`` 不是 100% 时，点位必须是按**物理像素**量的
- 标点位别用这里的 ``cursor``（进程桌面上下文可能不同），用 ``鼠标坐标.ps1``
"""

import ctypes

from ..common import dpi
from ..common.result import ok


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def screen_info() -> dict:
    """分辨率、缩放、DPI 感知级别、当前光标位置。"""
    u = ctypes.windll.user32

    work = _RECT()
    u.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0)   # SPI_GETWORKAREA

    pt = _POINT()
    u.GetCursorPos(ctypes.byref(pt))

    phys_w = u.GetSystemMetrics(0)
    phys_h = u.GetSystemMetrics(1)

    scale = None
    dpi_x = dpi_y = None
    try:                                      # GetDpiForSystem（Win10+）
        dpi_x = int(u.GetDpiForSystem())
        dpi_y = dpi_x
    except Exception:
        try:                                  # 老系统回退
            hdc = u.GetDC(0)
            dpi_x = u.GetDeviceCaps(hdc, 88)  # LOGPIXELSX
            dpi_y = u.GetDeviceCaps(hdc, 90)  # LOGPIXELSY
            u.ReleaseDC(0, hdc)
        except Exception:
            pass
    if dpi_x:
        scale = round(dpi_x / 96.0 * 100)

    data = {
        "screen": f"{phys_w}x{phys_h}",
        "work_area": {"left": work.left, "top": work.top,
                      "right": work.right, "bottom": work.bottom,
                      "width": work.right - work.left,
                      "height": work.bottom - work.top},
        "dpi": {"x": dpi_x, "y": dpi_y, "scale": f"{scale}%" if scale else "?"},
        "awareness": dpi.current(),
        "cursor": {"x": pt.x, "y": pt.y},
    }
    return ok(
        f"屏幕 {data['screen']}，工作区 {data['work_area']['width']}"
        f"x{data['work_area']['height']}，缩放 {data['dpi']['scale']}，"
        f"DPI 感知 {data['awareness']}", data)
