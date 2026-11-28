# -*- coding: utf-8 -*-
"""功能函数：给指定联系人/群聊发送文本或文件。

**强制组合顺序**（原子函数不能单独用）：

    wx_window.init_window()   窗口初始化（启动/登录/单窗口/右半屏）
    wx_chat.load_chat(name)   加载指定聊天
    wx_reply.send_text(text)  发送文本
    wx_file.send_file(path)   发送文件

对外三个入口：

    send_text_to(contact, text)              发文本
    send_file_to(contact, file_path)         发文件
    send_to(contact, text=None, file_path=None)   兼容入口（两者都发）
"""

from __future__ import annotations

import os

from ..atom import wx_chat, wx_file, wx_reply, wx_window
from ..common.logs import get_logger
from ..common.result import EC, fail, ok

log = get_logger(__name__)


def send_text_to(contact: str, text: str, wait: float = 0.6) -> dict:
    """给联系人/群聊发送一段文本（内部完成 初始化 + 加载聊天）。"""
    return _run(contact, text=text, file_path=None, wait=wait)


def send_test(text: str = None, contact: str = "文件传输助手") -> dict:
    """直接发一条测试消息（默认发给文件传输助手）。"""
    import time as _t
    body = text or ("测试消息 " + _t.strftime("%H:%M:%S"))
    return send_text_to(contact or "文件传输助手", body)


def send_file_to(contact: str, file_path: str, wait: float = 1.2) -> dict:
    """给联系人/群聊发送一个文件（内部完成 初始化 + 加载聊天 + 选中 + 回车发送）。"""
    return _run(contact, text=None, file_path=file_path, wait=wait)


def send_to(contact: str, text: str = None, file_path: str = None,
            wait: float = 1.0) -> dict:
    """兼容入口：文本和/或文件；两者都给则先发文本再发文件。"""
    if not text and not file_path:
        return fail(EC.ERR_UNSUPPORTED, "至少提供 text 或 file_path 之一")
    return _run(contact, text=text, file_path=file_path, wait=wait)


# ---------------------------------------------------------------------------
def _run(contact: str, text: str = None, file_path: str = None,
         wait: float = 1.0) -> dict:
    if not contact or not str(contact).strip():
        return fail(EC.ERR_NO_CONTACT, "未提供联系人或群聊名称")

    steps = []

    # 1. 窗口初始化（不可跳过）
    r = wx_window.init_window()
    steps.append({"step": "init_window", "ok": r["ok"], "code": r["code"],
                  "message": r["message"]})
    if not r["ok"]:
        return fail(r["code"], r["message"], {"contact": contact, "steps": steps})
    hwnd = r["data"]["hwnd"]

    # 2. 加载聊天（不可跳过）
    r = wx_chat.load_chat(contact, hwnd=hwnd)
    steps.append({"step": "load_chat", "ok": r["ok"], "code": r["code"],
                  "message": r["message"]})
    if not r["ok"]:
        return fail(r["code"], r["message"], {"contact": contact, "steps": steps})
    hwnd = r["data"]["hwnd"]

    # 3. 文本
    if text:
        r = wx_reply.send_text(text, hwnd=hwnd)
        steps.append({"step": "send_text", "ok": r["ok"], "code": r["code"],
                      "message": r["message"]})
        if not r["ok"]:
            return fail(r["code"], r["message"],
                        {"contact": contact, "steps": steps})

    # 4. 文件
    if file_path:
        r = wx_file.send_file(file_path, hwnd=hwnd)
        steps.append({"step": "send_file", "ok": r["ok"], "code": r["code"],
                      "message": r["message"]})
        if not r["ok"]:
            return fail(r["code"], r["message"],
                        {"contact": contact, "steps": steps})

    parts = []
    if text:
        parts.append(f"文本 {len(text)} 字")
    if file_path:
        parts.append(f"文件 {os.path.basename(os.path.abspath(file_path))}")
    summary = "、".join(parts)
    log.info("发送完成 -> %s: %s", contact, summary)
    return ok(f"已发送给「{contact}」：{summary}",
              {"contact": contact, "steps": steps})
