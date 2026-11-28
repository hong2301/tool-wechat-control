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

    log.info("加载聊天 %r（点击搜索框 %s,%s）", name, pt["x"], pt["y"])
    wx_input.click(h, pt["x"], pt["y"])
    time.sleep(0.25)
    wx_input.clear(h)
    time.sleep(0.12)
    # 慢一点逐字输入，避免 WM_CHAR 堆积导致丢字/乱序
    wx_input.type_text(h, str(name), per_char=0.06)
    # 输入完先等微信把搜索结果算出来，再回车
    time.sleep(0.5)
    wx_input.press_enter(h)
    # 回车后等聊天真正加载完，再交给发送步骤
    time.sleep(max(0.5, wait - 0.5))

    return ok(f"已加载聊天: {name}", {"hwnd": h, "name": str(name),
                                      "point": pt})
