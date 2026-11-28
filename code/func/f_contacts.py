# -*- coding: utf-8 -*-
"""功能函数：联系人列表。

含没聊过天的联系人；按 wxid / 显示名 / 备注 / 昵称 / 微信号模糊匹配。
"""

from __future__ import annotations

from ..atom import wx_contact, wx_source
from ..common.logs import get_logger
from ..common.result import EC, fail, ok

log = get_logger(__name__)


def list_contacts(source: str = None, keyword: str = None, limit: int = 200) -> dict:
    """列出联系人。

    Args:
        source: 数据目录 / 已解密目录；省略=自动定位微信库
        keyword: 在 wxid / 显示名 / 备注 / 昵称 / 微信号里模糊匹配
        limit: 最多返回多少个

    Returns:
        data = ``{decrypted_dir, total, contacts: [{wxid, display_name, remark,
                  nick_name, alias, is_group}]}``
    """
    r = wx_source.resolve_dir(source) if source else wx_source.resolve_default()
    if not r["ok"]:
        return r
    d = r["data"]["decrypted_dir"]

    cts = wx_contact.contacts(d)
    if keyword:
        kw = str(keyword).lower()
        cts = [c for c in cts
               if any(kw in str(c.get(k) or "").lower()
                      for k in ("wxid", "display_name", "remark", "nick_name", "alias"))]
    if not cts:
        return fail(EC.ERR_NO_CONTACT, f"没有匹配的联系人（keyword={keyword}）",
                    {"decrypted_dir": d})

    total = len(cts)
    rows = cts[:int(limit)] if limit else cts
    log.info("列出联系人: %d 个（返回 %d，keyword=%s）", total, len(rows), keyword)
    return ok(f"{total} 个联系人（返回 {len(rows)} 个）",
              {"decrypted_dir": d, "total": total, "contacts": rows})
