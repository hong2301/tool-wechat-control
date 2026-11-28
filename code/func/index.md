# code/func/ · 功能函数

**一个函数一个文件**，每个函数由原子函数组合而成，对应一条完整使用路径。
全部返回 `{ok, code, message, data}`。使用说明见 `doc/index.md`。

| 文件 | 函数 | 一句话 |
|---|---|---|
| `f_status.py` | `status(verbose=False)` | 微信状态总览 |
| `f_info.py` | `info(source=None)` | 库概况（分片/会话/消息数/时间跨度） |
| `f_chats.py` | `list_chats(source=None, keyword=None, limit=50)` | 会话列表 |
| `f_contacts.py` | `list_contacts(source=None, keyword=None, limit=200)` | 联系人列表 |
| `f_chat_detail.py` | `chat_detail(source=None, chat=None)` | 会话详情 + 群成员 |
| `f_parse.py` | `parse_database(...)` | 解析消息（核心） |
| `f_query.py` | `query_contact(contact, ...)` | 按联系人解析 |
| `f_send.py` | `send_to(contact, text=None, file_path=None)` | 给联系人/群聊发文本或文件（隐藏桌面） |
| `f_monitor.py` | `monitor(interval=1, window=300, self_name="salingo", pending_ttl=600)` | 待回复会话状态机 → `data/pending_reply.csv` + `data/reply_state.json` |

局域网测试页面在 `code/web/server.py`（`cli serve`），只调用上面这些函数，不含业务逻辑。
| `f_backup.py` | `backup(...)` | 解密（缺密钥自动提取） |
| `f_decrypt.py` | `decrypt_only(...)` | 只解密（不碰微信进程） |

`func/__init__.py` 只做转出，`from code.func import parse_database` 即可。

## 组合关系

```
status      ──> wx_process + wx_login + wx_data_dir + wx_key + engine
info        ──> wx_source.resolve_dir / resolve_default ──> wx_source.inspect
list_chats  ──> resolve ──> wx_contact.chats
list_contacts ─> resolve ──> wx_contact.contacts
chat_detail ──> resolve ──> wx_contact.find_chats + group_members
parse_database ─> resolve ──> timerange ──> find_chats / chat_table_index
               ─> wx_message.parse_chat ──> output.write_records
query_contact  ─> parse_database(chat=contact)
send_to       ─> wx_window.init_window ─> wx_chat.load_chat ─> wx_reply.send_text / wx_file.send_file
monitor       ─> wx_source.resolve_default ─> wx_message.poll_window ─> 会话状态机（pending/replying）
backup      ──> wx_data_dir.resolve ──> wx_key.ensure ──> wx_decrypt.decrypt_tree
decrypt_only ─> backup(auto_extract_key=False)
```

## `parse_database` 的实现要点

签名：

```python
parse_database(source=None, chat=None, date_from=None, date_to=None,
               msg_types=None, sender=None, keyword=None, wxid=None,
               fmt="json", out_dir=None, split=False, write=True,
               limit=None, desc=False, refresh=False, on_progress=None)
```

1. `source` 省略 → `wx_source.resolve_default()`（微信库优先，必要时解密；
   其次临时目录里的解密副本）。
2. `wxid` 省略 → `wx_contact.infer_own_wxid()`（发送者归属要用）。
3. `chat` 省略 → `wx_message.chat_table_index()` 列全部会话；给了 → `find_chats()`。
4. 每个会话调 `wx_message.parse_chat`，消息统一覆盖 `chat_name`。
5. `write=True` 导出：
   - `<label>_<from>_<to>.<fmt>`；多会话不 split → `<label>_all`，split → 每会话一个
   - 表格格式先经 `_tabular()`：`content` 换成可读 `text`，去掉 `xml_parsed`
6. `write=False` → 全量消息放 `data.messages`；否则只放前 20 条 + `sample`。

**`limit` 是每个会话的上限，不是总量。**

## 默认目录

| 用途 | 默认 |
|---|---|
| 导出 | `config.output_root()/exports`（默认 `data/exports`） |
| 解密 | `%TEMP%/wechat_ctrl/decrypted/<wxid>` |

## 新增一个功能函数

```python
# code/func/f_xxx.py
from __future__ import annotations

from ..atom import wx_source
from ..common.logs import get_logger
from ..common.result import fail, ok

log = get_logger(__name__)


def xxx(source: str = None) -> dict:
    """一句话说清这个函数干什么。"""
    r = wx_source.resolve_dir(source) if source else wx_source.resolve_default()
    if not r["ok"]:
        return r
    d = r["data"]["decrypted_dir"]
    log.info("xxx: %s", d)
    return ok("人话摘要", {"...": "..."})
```

然后在 `func/__init__.py` 加一行转出、在 `cli.py` 挂命令、更新本文档与
`doc/index.md`。
