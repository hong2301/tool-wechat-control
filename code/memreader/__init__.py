# -*- coding: utf-8 -*-
"""从微信进程内存读新消息（实验模块，见 index.md）。

只读、不篡改目标进程。当前状态：底层读写已就绪，消息对象结构待定位。
"""

from . import winmem  # noqa: F401

__all__ = ["winmem"]
