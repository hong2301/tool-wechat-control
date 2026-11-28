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


def load_chat(name: str, hwnd: int = None, wait: float = 0.9) -> dict:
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

    pt = config.get_point("chat_search")
    if not pt:
        return fail(EC.ERR_NO_POINT,
                    "缺少点位 chat_search（微信搜索框）。"
                    "用 mouse_coords 采集后 points set 保存")

    # 搜一搜会吃掉输入：内嵌的点分离按钮再关，独立的直接关（不能用 Esc）
    from . import wx_window as _ww
    if desk.has_embedded_page(h) or _ww._qt_windows(desk.HIDDEN if desk.find_window(desk.HIDDEN, "微信", "Qt") else desk.MAIN)[1:]:
        _ww.close_search_page(h, desk.HIDDEN if desk.find_window(desk.HIDDEN, "微信", "Qt") else desk.MAIN)

    log.info("加载聊天 %r（搜索框屏幕 %s,%s）", name, pt["x"], pt["y"])
    # 点击展开搜索框 -> 退格清空 -> **重新点击**确保输入焦点还在搜索框
    # （连发退格到空框时，微信可能把搜索框收起/失焦，后面的输入就丢了）
    cx, cy = desk.point_to_client(h, pt)
    wx_input.click(h, cx, cy)
    time.sleep(0.25)
    wx_input.clear(h, count=20)
    time.sleep(0.12)
    wx_input.click(h, cx, cy)
    time.sleep(0.15)
    # 慢一点逐字输入，避免 WM_CHAR 堆积导致丢字/乱序
    wx_input.type_text(h, str(name), per_char=0.06)
    # 输入完先等微信把搜索结果算出来，再回车
    time.sleep(0.5)
    wx_input.press_enter(h)
    # 回车后等聊天真正加载完，再交给发送步骤
    time.sleep(max(0.5, wait - 0.5))

    # 回车后如果冒出了「搜一搜」= 没有匹配到聊天（退化成网络搜索）
    from . import wx_window as _ww
    desktop_name = desk.HIDDEN if desk.find_window(desk.HIDDEN, "微信", "Qt") else desk.MAIN
    others = [w for w in _ww._qt_windows(desktop_name) if w["hwnd"] != h]
    if desk.has_embedded_page(h) or others:
        log.warning("加载聊天失败（出现搜一搜）: %r", name)
        _ww.close_search_page(h, desktop_name)
        return fail(EC.ERR_NO_CONTACT,
                    f"找不到聊天「{name}」（搜索无匹配，微信退回了搜一搜）",
                    {"hwnd": h, "name": str(name)})

    return ok(f"已加载聊天: {name}", {"hwnd": h, "name": str(name),
                                      "point": pt})
