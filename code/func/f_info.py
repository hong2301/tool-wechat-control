# -*- coding: utf-8 -*-
"""功能函数：库概况。

回答「这个库里有什么」：几个分片、多少会话表、多少条消息、数据到哪天。
不做全量解析，很快（只统计行数）。
"""

from __future__ import annotations

from ..atom import wx_source
from ..common.logs import get_logger
from ..common.result import ok

log = get_logger(__name__)


def info(source: str = None) -> dict:
    """库概况。

    Args:
        source: 数据目录 / 已解密目录 / 分片文件；省略=自动定位微信库

    Returns:
        data = ``{decrypted_dir, shards, chat_tables, messages,
                  first_time, last_time, contact_db, session_db}``
    """
    r = wx_source.resolve_dir(source) if source else wx_source.resolve_default()
    if not r["ok"]:
        return r
    d = r["data"]["decrypted_dir"]
    log.info("库概况: %s", d)
    return wx_source.inspect(d)
