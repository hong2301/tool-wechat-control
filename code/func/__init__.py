# -*- coding: utf-8 -*-
"""功能函数：一个函数一个文件，由原子函数组合而成。

============================ ==============================================
模块                          函数
============================ ==============================================
``f_status.py``               :func:`status`
``f_info.py``                 :func:`info`
``f_chats.py``                :func:`list_chats`
``f_contacts.py``             :func:`list_contacts`
``f_chat_detail.py``          :func:`chat_detail`
``f_parse.py``                :func:`parse_database`
``f_query.py``                :func:`query_contact`
``f_backup.py``               :func:`backup`
``f_decrypt.py``              :func:`decrypt_only`
============================ ==============================================

全部返回 :func:`common.result.result` 结构。使用说明见 ``doc/index.md``。
"""

from .f_backup import backup  # noqa: F401
from .f_chat_detail import chat_detail  # noqa: F401
from .f_chats import list_chats  # noqa: F401
from .f_contacts import list_contacts  # noqa: F401
from .f_decrypt import decrypt_only  # noqa: F401
from .f_info import info  # noqa: F401
from .f_parse import parse_database  # noqa: F401
from .f_monitor import monitor  # noqa: F401
from .f_query import query_contact  # noqa: F401
from .f_screen import screen_info  # noqa: F401
from .f_send import send_file_to, send_test, send_text_to, send_to  # noqa: F401
from .f_status import status  # noqa: F401

__all__ = [
    "status",
    "info",
    "list_chats",
    "list_contacts",
    "chat_detail",
    "parse_database",
    "query_contact",
    "backup",
    "decrypt_only",
    "send_to",
    "send_text_to",
    "send_file_to",
    "monitor",
]
