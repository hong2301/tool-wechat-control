# -*- coding: utf-8 -*-
"""功能函数：会话详情。

单个会话的身份 + 消息条数；群聊额外给出成员列表（含群主）。
"""

from __future__ import annotations

from ..atom import wx_contact, wx_source
from ..common.logs import get_logger
from ..common.result import EC, fail, ok

log = get_logger(__name__)


def chat_detail(source: str = None, chat: str = None) -> dict:
    """会话详情。

    Args:
        source: 数据目录 / 已解密目录；省略=自动定位微信库
        chat: wxid / 显示名 / 备注（匹配到多个时返回 ERR_AMBIGUOUS_CONTACT）

    Returns:
        data = ``{chat_id, name, is_group, messages}``；群聊再加
        ``{members: [{wxid, display_name, is_owner}], member_count}``
    """
    r = wx_source.resolve_dir(source) if source else wx_source.resolve_default()
    if not r["ok"]:
        return r
    d = r["data"]["decrypted_dir"]

    if not chat:
        return fail(EC.ERR_NO_CONTACT, "未提供会话（wxid / 显示名）")
    f = wx_contact.find_chats(d, chat)
    if not f["ok"]:
        return f
    if len(f["data"]) != 1:
        return fail(EC.ERR_AMBIGUOUS_CONTACT,
                    f"「{chat}」匹配到 {len(f['data'])} 个会话，请用 wxid 精确指定",
                    f["data"])

    c = f["data"][0]
    detail = {
        "chat_id": c["username"],
        "name": c["display_name"],
        "is_group": bool(c.get("is_group")),
        "messages": c.get("msg_count", 0),
    }
    if detail["is_group"]:
        members = wx_contact.group_members(d, c["username"])
        detail["members"] = members
        detail["member_count"] = len(members)
    log.info("会话详情: %s（%d 条，群=%s）", detail["name"], detail["messages"],
             detail["is_group"])
    return ok(f"{detail['name']}（{detail['messages']} 条消息）", detail)
