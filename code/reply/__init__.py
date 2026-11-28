# -*- coding: utf-8 -*-
"""AI 回复模块（二次开发自 peer-rpc）。

结构：

    reply/
    ├── peer_rpc/      克隆的 peer-rpc（Node，原样；直连 broker 的同步 RPC）
    ├── rules.json     判断规则（可改，不硬编码）
    ├── rules.py       规则引擎
    ├── client.py      问 salingo（子进程调 peer-rpc）
    └── service.py     主流程：待回复 → 规则 → salingo → 发回微信

用法：

    from reply.service import reply_once
    reply_once(dry_run=True)    # 只生成不发送
"""

from . import client, rules, service  # noqa: F401
