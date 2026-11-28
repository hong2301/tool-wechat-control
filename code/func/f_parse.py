# -*- coding: utf-8 -*-
"""功能函数：解析指定数据库的数据（时间范围）。

这是「解析」的主入口，组合原子函数：

    wx_source（认输入 → 明文目录）
      → timerange（时间范围）
      → wx_contact（可选：按联系人筛会话）
      → wx_message（逐会话解析）
      → output（写 json / jsonl / csv / xlsx）

``source`` 支持：

- 微信原始目录（``.../db_storage``）——自动解密（缺密钥时自动提取）
- 已解密目录（含 ``message/``）
- 单个 ``message_N.db`` 分片
- ``chats.db`` 索引库不支持（它只有元数据，没有消息正文）

``chat`` 省略时解析**全库所有会话**（注意数据量）。
"""

from __future__ import annotations

import os
import time
from collections import Counter
from typing import List

from ..atom import wx_contact, wx_message, wx_source
from ..common import config, output, timerange
from ..common.logs import get_logger
from ..common.result import EC, fail, ok

log = get_logger(__name__)


def _label(source: str, decrypted_dir: str, wxid: str = None) -> str:
    if wxid:
        return wxid
    base = os.path.basename(os.path.abspath(source or decrypted_dir))
    if base.lower() == "db_storage":
        return os.path.basename(os.path.dirname(os.path.abspath(decrypted_dir)))
    return base or "wechat"


def _stats(messages: List[dict]) -> dict:
    types = Counter(m.get("type_name") for m in messages)
    sides = Counter(m.get("side") for m in messages)
    stamps = [m.get("timestamp") for m in messages if m.get("timestamp")]
    return {
        "messages": len(messages),
        "by_type": dict(types.most_common()),
        "by_side": dict(sides),
        "first_time": timerange.format_ts(min(stamps)) if stamps else None,
        "last_time": timerange.format_ts(max(stamps)) if stamps else None,
        "media_files": sum(1 for m in messages
                           if isinstance(m.get("media_info"), dict)
                           and m["media_info"].get("exists")),
    }


def parse_database(source: str = None,
                   chat: str = None,
                   date_from=None,
                   date_to=None,
                   msg_types: str = None,
                   sender: str = None,
                   keyword: str = None,
                   wxid: str = None,
                   fmt: str = "json",
                   out_dir: str = None,
                   split: bool = False,
                   write: bool = True,
                   limit: int = None,
                   desc: bool = False,
                   refresh: bool = False,
                   on_progress=None) -> dict:
    """解析数据库消息。

    Args:
        source: 数据目录 / 分片文件（省略 = 自动定位正在登录的账号）
        chat: 会话筛选（wxid / 显示名 / 备注 / 微信号）；省略 = 全部会话
        date_from / date_to: 时间范围（见 :mod:`common.timerange`）
        msg_types: 逗号分隔的类型，如 ``"1,3,49"``
        sender: ``__self__`` / ``__sys__`` / ``__unknown__`` / 某个 wxid
        keyword: 正文关键词
        wxid: 本人账号（判断"我"的消息；省略时按目录名推断）
        fmt: 输出格式（json/jsonl/csv/tsv/xlsx/md）
        out_dir: 输出目录（默认 ``data/exports``）
        split: 多会话时每个会话一个文件
        write: False 则只在返回值里给消息，不写文件
        limit: 每个会话最多返回多少条
        desc: True = 最新在前
        refresh: True = 强制重新解密（微信刚发的新消息可能还在 WAL，
                 不刷新会读到缓存里的旧副本）；默认复用临时目录里的明文
        on_progress: ``callback(detail, pct)``

    Returns:
        data = ``{source, decrypted_dir, wxid, range, chats, stats, outputs, messages?}``
    """
    # 1. 输入 → 明文目录
    log.info("解析请求: source=%s chat=%s 范围=%s~%s 类型=%s 发送者=%s 关键词=%s",
             source, chat, date_from, date_to, msg_types, sender, keyword)
    r = (wx_source.resolve_dir(source, force=refresh) if source
         else wx_source.resolve_default(force=refresh))
    if not r["ok"]:
        return r
    decrypted_dir = r["data"]["decrypted_dir"]
    single_shard = r["data"].get("single_shard")

    if wxid is None:
        wxid = wx_contact.infer_own_wxid(decrypted_dir)

    # 2. 时间范围
    try:
        start_ts, end_ts = timerange.parse_range(date_from, date_to)
    except ValueError as e:
        return fail(EC.ERR_BAD_DATE, str(e))

    types = None
    if msg_types:
        try:
            types = [int(t.strip()) for t in str(msg_types).split(",") if t.strip()]
        except ValueError:
            return fail(EC.ERR_UNSUPPORTED, f"消息类型格式错误: {msg_types}（例: 1,3,49）")

    # 3. 确定会话
    if chat:
        f = wx_contact.find_chats(decrypted_dir, chat)
        if not f["ok"]:
            return f
        chats = f["data"]
    else:
        index = wx_message.chat_table_index(decrypted_dir)
        if single_shard:
            index = [i for i in index if i["db_path"] == single_shard]
        seen, chats = set(), []
        for item in index:
            if item["chat_id"] in seen:
                continue
            seen.add(item["chat_id"])
            chats.append({
                "username": item["chat_id"],
                "display_name": item["chat_name"],
                "is_group": item["is_group"],
                "tables": [],
            })
        if not chats:
            return fail(EC.ERR_NO_CHATS, f"该目录下没有找到任何会话: {decrypted_dir}")

    # 4. 逐会话解析
    all_messages: List[dict] = []
    chat_stats = []
    log.info("待解析会话 %d 个", len(chats))
    for i, c in enumerate(chats, 1):
        if on_progress:
            on_progress(f"解析 {c['display_name']}", i / max(len(chats), 1))
        pr = wx_message.parse_chat(
            decrypted_dir, c["username"],
            start_ts=start_ts, end_ts=end_ts, msg_types=types,
            sender=sender, keyword=keyword, wxid=wxid,
            desc=desc, limit=limit,
            chat_name=c["display_name"], single_shard=single_shard)
        msgs = (pr.get("data") or {}).get("messages") or []
        for m in msgs:
            m["chat_name"] = c["display_name"]
        all_messages.extend(msgs)
        chat_stats.append({
            "chat_id": c["username"],
            "chat_name": c["display_name"],
            "is_group": bool(c.get("is_group")),
            "count": len(msgs),
            "first_time": (pr.get("data") or {}).get("first_time"),
            "last_time": (pr.get("data") or {}).get("last_time"),
            "code": pr["code"],
        })

    data = {
        "source": source,
        "decrypted_dir": decrypted_dir,
        "wxid": wxid,
        "single_shard": single_shard,
        "range": {
            "from": timerange.format_ts(start_ts),
            "to": timerange.format_ts(end_ts),
            "input_from": date_from,
            "input_to": date_to,
        },
        "filter": {"chat": chat, "types": types, "sender": sender, "keyword": keyword},
        "chats": chat_stats,
        "stats": _stats(all_messages),
        "outputs": [],
    }
    if not all_messages:
        data["messages"] = []
        return fail(EC.ERR_NO_MESSAGES,
                    f"在 {timerange.describe_range(start_ts, end_ts)} 内没有符合条件的消息",
                    data)

    # 5. 写出
    if write:
        try:
            data["outputs"] = _write(all_messages, chats, chat_stats, fmt,
                                     out_dir, split, start_ts, end_ts,
                                     decrypted_dir, label=_label(source, decrypted_dir, wxid))
            log.info("已导出 %d 条 -> %s", len(all_messages), data["outputs"])
        except Exception as e:
            log.exception("写文件失败")
            data["messages"] = all_messages[:20]
            return fail(EC.ERR_OUTPUT, f"写文件失败: {e}", data)
    else:
        data["messages"] = all_messages

    sample = all_messages[:3]
    data["sample"] = sample
    return ok(f"解析 {len(all_messages)} 条消息（{data['stats']['first_time']} ~ "
              f"{data['stats']['last_time']}），涉及 {len(chats)} 个会话", data)


def _tabular(messages: List[dict]) -> List[dict]:
    """表格格式（csv/tsv/xlsx/md）用的扁平视图。

    - ``content`` 换成可读文本 ``text``（图片/链接等原始 XML 不适合进表格）
    - 去掉 ``xml_parsed`` / ``content_raw`` 这类大字段
    """
    out = []
    for m in messages:
        row = dict(m)
        row["content"] = row.get("text") or row.get("content") or ""
        row.pop("xml_parsed", None)
        row.pop("content_raw", None)
        row.pop("sample", None)
        out.append(row)
    return out


def _write(messages, chats, chat_stats, fmt, out_dir, split,
           start_ts, end_ts, decrypted_dir, label) -> List[str]:
    """导出到 ``<输出目录>/exports``（默认 ``data/exports``）。"""
    target = out_dir or os.path.join(config.output_root(), "exports")
    os.makedirs(target, exist_ok=True)
    tabular = fmt in ("csv", "tsv", "xlsx", "md")
    records = _tabular(messages) if tabular else messages

    # 文件名用**实际生效**的起止日期（`--from 3d` 这类相对写法也落成具体日期）
    suffix = "_".join(x for x in (
        timerange.format_ts(start_ts, "%Y%m%d") or "",
        timerange.format_ts(end_ts, "%Y%m%d") or "") if x)
    suffix = suffix or time.strftime("%Y%m%d_%H%M%S")
    outputs = []

    if split and len(chats) > 1:
        for cs in chat_stats:
            items = [r for r in records if r.get("chat_id") == cs["chat_id"]]
            if not items:
                continue
            path = output.build_path(target, cs["chat_name"], fmt, suffix)
            output.write_records(items, path, fmt,
                                 columns=output.MESSAGE_COLUMNS, sheet_name="messages")
            outputs.append(path)
        return outputs

    name = label if len(chats) > 1 else chat_stats[0]["chat_name"]
    if len(chats) > 1:
        name = f"{label}_all"
    path = output.build_path(target, name, fmt, suffix)
    output.write_records(records, path, fmt,
                         columns=output.MESSAGE_COLUMNS, sheet_name="messages")
    outputs.append(path)
    return outputs
