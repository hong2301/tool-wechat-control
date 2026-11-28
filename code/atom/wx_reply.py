# -*- coding: utf-8 -*-
"""原子函数：回复文本。

前置条件：窗口已初始化 + 目标聊天已加载（焦点在聊天输入框）。
**本原子不自己做这两步**，由功能函数保证顺序。

流程：全选删除 → 输入文本 → 回车发送。

    send_text(text, hwnd=None) → 统一结果结构
"""

from __future__ import annotations

import time

from ..common.logs import get_logger
from ..common.result import EC, fail, ok
from . import desk, wx_input

log = get_logger(__name__)


def _hwnd(hwnd: int = None) -> int:
    if hwnd:
        return hwnd
    h, _desk = desk.find_wechat()
    return h or 0


def send_text(text: str, hwnd: int = None, wait: float = 0.4) -> dict:
    """在当前聊天输入框里发送一段文本。

    Args:
        text: 要发送的文字（支持中文）
        hwnd: 微信主窗口；省略时自动找
        wait: 回车后等待时间（秒）

    Returns:
        data = ``{hwnd, text, length}``
    """
    if text is None or not str(text):
        return fail(EC.ERR_INPUT, "发送内容为空")
    h = _hwnd(hwnd)
    if not h:
        return fail(EC.ERR_NO_MAIN_WINDOW, "找不到微信主窗口（先做窗口初始化）")

    text = str(text)
    log.info("发送文本 %d 字", len(text))
    wx_input.clear(h)
    time.sleep(0.12)
    ok_type = wx_input.type_text(h, text, per_char=0.05)
    if not ok_type:
        return fail(EC.ERR_INPUT, "输入文本失败（窗口消息未送达）")
    # 输入完等输入框状态稳定，再回车发送
    time.sleep(0.4)
    wx_input.press_enter(h)
    time.sleep(wait)

    return ok(f"已发送 {len(text)} 字", {"hwnd": h, "text": text,
                                        "length": len(text)})
