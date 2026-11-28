# -*- coding: utf-8 -*-
"""功能函数：按联系人解析（`parse_database` 的语义化包装）。"""

from __future__ import annotations

from ..common.logs import get_logger
from .f_parse import parse_database

log = get_logger(__name__)


def query_contact(contact: str, source: str = None, **kwargs) -> dict:
    """按联系人 + 时间范围解析并导出。

    参数与 :func:`func.f_parse.parse_database` 完全一致，只是把会话名换成
    ``contact``（wxid / 显示名 / 备注）。

    Args:
        contact: 联系人（wxid / 显示名 / 备注）
        source: 数据目录 / 已解密目录；省略=自动定位微信库
        **kwargs: 见 ``parse_database``（date_from / date_to / msg_types /
                  sender / keyword / fmt / out_dir / split / write / limit / desc）

    Returns:
        与 ``parse_database`` 相同。
    """
    log.info("按联系人解析: %s", contact)
    return parse_database(source=source, chat=contact, **kwargs)
