# -*- coding: utf-8 -*-
"""功能函数：会话列表。

按消息条数降序列出「有消息的会话」，用来拿 `chat_id` 或确认数据范围。
"""

from __future__ import annotations

from ..atom import wx_contact, wx_source
from ..common.logs import get_logger
from ..common.result import EC, fail, ok

log = get_logger(__name__)


def list_chats(source: str = None, keyword: str = None, limit: int = 50) -> dict:
    """列出会话。

    Args:
        source: 数据目录 / 已解密目录；省略=自动定位微信库
        keyword: 按显示名或 wxid 过滤（不区分大小写）
        limit: 最多返回多少个

    Returns:
        data = ``{decrypted_dir, total, chats: [{chat_id, name, is_group, messages}]}``
    """
    r = wx_source.resolve_dir(source) if source else wx_source.resolve_default()
    if not r["ok"]:
        return r
    d = r["data"]["decrypted_dir"]

    chats = wx_contact.chats(d)
    if keyword:
        kw = str(keyword).lower()
        chats = [c for c in chats
                 if kw in str(c["display_name"]).lower() or kw in c["username"].lower()]
    if not chats:
        return fail(EC.ERR_NO_CHATS, f"没有匹配的会话（keyword={keyword}）",
                    {"decrypted_dir": d})

    total = len(chats)
    chats = chats[:int(limit)] if limit else chats
    rows = [{
        "chat_id": c["username"],
        "name": c["display_name"],
        "is_group": bool(c.get("is_group")),
        "messages": c.get("msg_count", 0),
    } for c in chats]
    log.info("列出会话: %d 个（返回 %d，keyword=%s）", total, len(rows), keyword)
    return ok(f"{total} 个会话（返回 {len(rows)} 个）",
              {"decrypted_dir": d, "total": total, "chats": rows})
