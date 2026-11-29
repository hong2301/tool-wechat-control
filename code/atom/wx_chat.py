# -*- coding: utf-8 -*-
"""原子函数：加载指定聊天（会话）。

前置条件：窗口已初始化（右半屏、位置稳定）。**本原子不自己做初始化**，
由功能函数保证顺序。

流程：点击搜索框（点位 ``chat_search``）→ 全选删除 → 输入联系人/群名 → 回车。

    load_chat(name, hwnd=None) → 统一结果结构
"""

from __future__ import annotations

import time

from ..common import config
from ..common.logs import get_logger
from ..common.result import EC, fail, ok
from . import desk, wx_input

log = get_logger(__name__)


def _hwnd(hwnd: int = None) -> int:
    if hwnd:
        return hwnd
    h, _desk = desk.find_wechat()
    return h or 0


def load_chat(name: str, hwnd: int = None, wait: float = 0.45) -> dict:
    """点击搜索框、输入名字、回车打开对应聊天。

    Args:
        name: 联系人或群聊名称（显示名/备注/微信号均可，微信搜索框自己匹配）
        hwnd: 微信主窗口；省略时自动找（隐藏桌面优先）
        wait: 回车后等待加载的时间（秒）

    Returns:
        data = ``{hwnd, name}``
    """
    if not name or not str(name).strip():
        return fail(EC.ERR_NO_CONTACT, "未提供联系人或群聊名称")
    h = _hwnd(hwnd)
    if not h:
        return fail(EC.ERR_NO_MAIN_WINDOW, "找不到微信主窗口（先做窗口初始化）")

    pt0 = config.get_point("chat_icon")       # 点位0：聊天入口
    pt1 = config.get_point("chat_search")     # 点位1：搜索框
    if not pt1:
        return fail(EC.ERR_NO_POINT,
                    "缺少点位 chat_search（微信搜索框）")

    if pt0:
        if desk.point_in_window(h, pt0):
            cx, cy = desk.point_to_client(h, pt0)
            wx_input.click(h, cx, cy)
            time.sleep(0.10)
        else:
            log.warning("点位 chat_icon %s 不在窗口内，跳过", pt0)

    if not desk.point_in_window(h, pt1):
        return fail(EC.ERR_NO_POINT,
                    f"点位 chat_search {pt1} 不在微信窗口内（窗口/分辨率变了？）")
    cx, cy = desk.point_to_client(h, pt1)
    wx_input.click(h, cx, cy)
    time.sleep(0.10)
    wx_input.type_text(h, str(name))
    time.sleep(0.20)
    wx_input.press_enter(h)
    time.sleep(max(0.2, wait - 0.2))

    # 回车后如果冒出了「搜一搜」= 没匹配到聊天（退化成网络搜索）
    from . import wx_window as _ww
    desktop_name = (desk.HIDDEN if desk.find_window(desk.HIDDEN, "微信", "Qt")
                    else desk.MAIN)
    others = _ww._search_windows(desktop_name, h)
    if desk.has_embedded_page(h) or others:
        log.warning("加载聊天失败（出现搜一搜）: %r", name)
        _ww.close_search_page(h, desktop_name)
        return fail(EC.ERR_NO_CONTACT,
                    f"找不到聊天「{name}」（搜索无匹配，微信退回了搜一搜）",
                    {"hwnd": h, "name": str(name)})

    return ok(f"已加载聊天: {name}", {"hwnd": h, "name": str(name),
                                      "point": pt1})
