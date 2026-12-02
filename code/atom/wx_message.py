# -*- coding: utf-8 -*-
"""原子函数：解析聊天消息（核心）。

给定**已解密的目录**和**会话 id**，把 ``Msg_<md5(chat_id)>`` 表里的行解析成
结构化消息列表，支持时间范围 / 类型 / 发送者 / 关键词过滤。

字段来源全部由引擎负责（zstd 解压、XML 富媒体解析、Name2Id 发送者归属、
媒体文件定位），本模块只做四件事：

1. **跨分片合并**：同一会话的消息可能散在多个 ``message_N.db``
2. **过滤**：时间范围、消息类型、发送者（我 / 系统 / 未定 / 某人）、关键词
3. **补字段**：``msg_id``（跨分片唯一）、``time``、``type_name``、``text``（可读文本）、
   ``quote``（引用块）、媒体绝对路径
4. **统一返回**（:func:`parse_chat`）

消息类型（``local_type`` 低 16 位）
----------------------------------
1 文本 / 3 图片 / 6 文件 / 34 语音 / 42 名片 / 43 视频 / 47 表情 /
48 位置 / 49 链接·小程序·引用·红包等 / 50 网络电话 / 10000·10002 系统

发送者归属（``side``）
----------------------
``me`` / ``other`` / ``system`` / ``unknown`` —— 依据分片内 ``Name2Id``（权威），
拿不到时才退回内容证据 / ``origin_source``。``sender`` 是显示名。
"""

from __future__ import annotations

import os
import re
import sqlite3
from typing import List, Optional

from ..common.engine import ensure_engine
from ..common.logs import get_logger
from ..common.result import EC, fail, ok
from ..common.timerange import format_ts
from . import wx_source

log = get_logger(__name__)

LOCAL_TYPE_MASK = 0xFFFF
SYSTEM_TYPES = (10000, 10002)
SELF_SENDER = "__self__"
SYS_SENDER = "__sys__"
UNKNOWN_SENDER = "__unknown__"

_COLUMNS = ("local_id", "local_type", "origin_source", "create_time", "status",
            "message_content", "real_sender_id", "packed_info_data")


# sender_map 缓存：build_sender_map 会扫 2000 行找 sender 前缀，每轮对每个
# 会话表都做一遍（14 张表 → 近 0.6 秒）。数据没变就没必要重算。
_SENDER_MAP_CACHE = {}


def _sender_map_cached(api, db_path: str, conn, table: str, own_wxid, chat_id: str) -> dict:
    try:
        mtime = os.path.getmtime(db_path)
    except OSError:
        mtime = 0.0
    key = (db_path, table, own_wxid, chat_id)
    hit = _SENDER_MAP_CACHE.get(key)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        m = api["build_sender_map"](conn, table, own_wxid=own_wxid, chat_id=chat_id)
    except Exception:
        m = {}
    _SENDER_MAP_CACHE[key] = (mtime, m)
    if len(_SENDER_MAP_CACHE) > 500:
        for k in list(_SENDER_MAP_CACHE)[:100]:
            _SENDER_MAP_CACHE.pop(k, None)
    return m


# ---------------------------------------------------------------------------
# 引擎侧能力
# ---------------------------------------------------------------------------
def _msg_api():
    ensure_engine()
    from engine.services.message import _row_to_message, _build_sender_map
    from engine.services.sender_model import ShardSenderModel, load_name2id
    from engine.constants import MSG_TYPES_CN
    return {
        "row_to_message": _row_to_message,
        "build_sender_map": _build_sender_map,
        "SenderModel": ShardSenderModel,
        "load_name2id": load_name2id,
        "types_cn": MSG_TYPES_CN,
    }


def type_name(msg_type: int) -> str:
    ensure_engine()
    from engine.constants import MSG_TYPES_CN
    t = int(msg_type or 0) & LOCAL_TYPE_MASK
    return MSG_TYPES_CN.get(t, f"未知类型({t})")


# ---------------------------------------------------------------------------
# 媒体路径
# ---------------------------------------------------------------------------
def _storage_roots(decrypted_dir: str) -> List[str]:
    """媒体文件的候选根目录（媒体相对路径的 base）。"""
    roots: List[str] = []
    try:
        from engine.services.media import _get_base_storage
        base = _get_base_storage(decrypted_dir)
        if base and os.path.isdir(base):
            roots.append(base)
    except Exception:
        pass
    try:
        from ..common import config
        for d in config.load_key_store().get("db_dirs") or []:
            parent = os.path.dirname(os.path.abspath(d))
            if os.path.isdir(parent):
                roots.append(parent)
    except Exception:
        pass
    # 去重保序
    seen, out = set(), []
    for r in roots:
        key = os.path.normcase(os.path.abspath(r))
        if key not in seen:
            seen.add(key)
            out.append(os.path.abspath(r))
    return out


def resolve_media_path(decrypted_dir: str, local_path: Optional[str]) -> Optional[str]:
    """把引擎给的媒体相对路径转成绝对路径（找不到返回 None）。"""
    if not local_path:
        return None
    p = str(local_path).replace("/", os.sep)
    if os.path.isabs(p):
        return p if os.path.exists(p) else None
    roots = _storage_roots(decrypted_dir)
    for root in roots:
        cand = os.path.join(root, p)
        if os.path.exists(cand):
            return cand
    # 源目录已不在本机（比如从别的机器备份来的）：把可推断的路径也带上
    return os.path.join(roots[0], p) if roots else None


# ---------------------------------------------------------------------------
# 可读文本
# ---------------------------------------------------------------------------
_SYSMSG_RE = re.compile(r"<content>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</content>", re.S)


def compose_text(msg: dict) -> str:
    """把一条消息压成一行可读文本（导出表格 / 给 agent 看用）。"""
    parsed = msg.get("xml_parsed")
    if isinstance(parsed, dict):
        t = parsed.get("text")
        if t:
            return str(t)
        title = parsed.get("title")
        if title:
            return str(title)
    mtype = int(msg.get("msg_type") or 0) & LOCAL_TYPE_MASK
    content = msg.get("content") or ""
    if mtype == 1:
        return content
    if mtype in SYSTEM_TYPES:
        m = _SYSMSG_RE.search(content)
        if m:
            return f"[系统] {m.group(1).strip()}"
        return content.strip() or "[系统消息]"
    if mtype == 49:
        return "[链接/应用]"
    return type_name(mtype)


# ---------------------------------------------------------------------------
# 过滤
# ---------------------------------------------------------------------------
def _sender_match(msg: dict, sender: Optional[str], chat_id: str) -> bool:
    if not sender:
        return True
    sender = str(sender).strip()
    side = msg.get("sender_side")
    if sender == SELF_SENDER:
        return side == "me"
    if sender == SYS_SENDER:
        return side == "system" or (int(msg.get("msg_type") or 0) & LOCAL_TYPE_MASK) in SYSTEM_TYPES
    if sender == UNKNOWN_SENDER:
        return side == "unknown"
    if msg.get("sender_wxid") == sender:
        return True
    # 单聊：对方就是 chat_id；也允许按显示名精确匹配
    if not msg.get("is_group") and sender == chat_id:
        return True
    return str(msg.get("sender_name") or "") == sender or str(msg.get("sender") or "") == sender


def _keyword_match(msg: dict, keyword: str) -> bool:
    kw = keyword.lower()
    for field in ("content", "text"):
        v = msg.get(field)
        if isinstance(v, str) and kw in v.lower():
            return True
    parsed = msg.get("xml_parsed")
    if isinstance(parsed, dict):
        for k in ("title", "des", "text"):
            v = parsed.get(k)
            if isinstance(v, str) and kw in v.lower():
                return True
    return False


# ---------------------------------------------------------------------------
# 单分片读取
# ---------------------------------------------------------------------------
def _select_columns(conn, table: str) -> str:
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info([{table}])")}
    parts = []
    for name in _COLUMNS:
        parts.append(f"[{name}]" if name in cols else f"NULL AS [{name}]")
    return ", ".join(parts)


def _rows_from_shard(db_path: str, table: str, start_ts, end_ts, msg_types,
                     limit: int = None, desc: bool = False) -> list:
    conn = sqlite3.connect(db_path)
    try:
        where = ["create_time > 1000000000"]
        params: list = []
        if start_ts:
            where.append("create_time >= ?")
            params.append(int(start_ts))
        if end_ts:
            where.append("create_time <= ?")
            params.append(int(end_ts))
        if msg_types:
            types = [int(t) for t in msg_types]
            where.append(f"(local_type & {LOCAL_TYPE_MASK}) IN "
                         f"({','.join('?' for _ in types)})")
            params.extend(types)
        order = "DESC" if desc else "ASC"
        sql = (f"SELECT {_select_columns(conn, table)} FROM [{table}] "
               f"WHERE {' AND '.join(where)} ORDER BY create_time {order}")
        if limit:
            sql += f" LIMIT {int(limit)}"
        rows = conn.execute(sql, params).fetchall()
        log.debug("分片 %s 表 %s: %d 行（条件 %s）", os.path.basename(db_path),
                  table, len(rows), " AND ".join(where))
        return rows
    finally:
        conn.close()


def _chat_shards(decrypted_dir: str, chat_id: str, single_shard: str = None) -> List[tuple]:
    """``[(db_path, table_name), ...]`` —— 该会话消息所在的分片与表。"""
    pair = []
    if single_shard:
        t = wx_source.table_for_chat(single_shard, chat_id)
        return [(single_shard, t)] if t else []
    for sh in wx_source.shards(decrypted_dir):
        t = wx_source.table_for_chat(sh["db_path"], chat_id)
        if t:
            pair.append((sh["db_path"], t))
    return pair


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def load_chat_messages(decrypted_dir: str, chat_id: str,
                       start_ts: int = None, end_ts: int = None,
                       msg_types: list = None, sender: str = None,
                       keyword: str = None, wxid: str = None,
                       desc: bool = False, limit: int = None,
                       parse_xml: bool = True, resolve_media: bool = True,
                       chat_name: str = None, single_shard: str = None) -> dict:
    """读取并解析一个会话的消息（纯数据，异常由 :func:`parse_chat` 兜）。

    Returns:
        ``{chat_id, chat_name, is_group, messages, total, shards, first_time, last_time}``
    """
    api = _msg_api()
    is_group = str(chat_id).endswith("@chatroom")
    pairs = _chat_shards(decrypted_dir, chat_id, single_shard)
    if not pairs:
        raise FileNotFoundError(f"没有找到会话 {chat_id} 的消息表")
    log.info("解析会话 %s（%s）分片=%s 范围=%s~%s", chat_id,
             "群" if is_group else "单聊", [os.path.basename(p) for p, _t in pairs],
             format_ts(start_ts), format_ts(end_ts))
    import time
    t0 = time.time()

    if chat_name is None:
        try:
            from . import wx_contact
            chat_name = wx_contact.resolve_name(decrypted_dir, chat_id)
        except Exception:
            chat_name = chat_id

    collected = []
    for db_path, table in pairs:
        conn = sqlite3.connect(db_path)
        try:
            name2id = api["load_name2id"](conn)
            sender_map = _sender_map_cached(api, db_path, conn, table, wxid, chat_id)
        except sqlite3.Error:
            name2id, sender_map = {}, {}
        finally:
            conn.close()
        model = api["SenderModel"](name2id, chat_id, wxid) if wxid else None  # noqa: F841

        # desc + 无 sender/keyword 过滤（过滤在 python 层，下推会截断错）时，
        # 直接把 LIMIT 下推到 SQL：原来读整张会话表（几百条）再取前 N 条，
        # 450 条的群聊要 2 秒；下推后只读 N 条。
        push_limit = limit if (limit and desc and not sender and not keyword) else None
        for row in _rows_from_shard(db_path, table, start_ts, end_ts, msg_types,
                                    limit=push_limit, desc=bool(push_limit)):
            msg = api["row_to_message"](
                row, chat_id, decrypted_dir, parse_xml=parse_xml,
                sender_map=sender_map, own_wxid=wxid, name2id=name2id)
            _enrich(msg, chat_id, chat_name, is_group, decrypted_dir,
                    resolve_media=resolve_media)
            if not _sender_match(msg, sender, chat_id):
                continue
            if keyword and not _keyword_match(msg, keyword):
                continue
            collected.append(msg)

    collected.sort(key=lambda m: (m.get("timestamp") or 0, m.get("id") or 0),
                   reverse=bool(desc))
    total = len(collected)
    if limit:
        collected = collected[: int(limit)]

    stamps = [m["timestamp"] for m in collected if m.get("timestamp")]
    log.info("会话 %s 解析完成: %d 条（返回 %d），耗时 %.2fs", chat_id, total,
             len(collected), time.time() - t0)
    return {
        "chat_id": chat_id,
        "chat_name": chat_name,
        "is_group": is_group,
        "shards": [os.path.basename(p) for p, _t in pairs],
        "messages": collected,
        "total": total,
        "returned": len(collected),
        "first_time": format_ts(min(stamps)) if stamps else None,
        "last_time": format_ts(max(stamps)) if stamps else None,
    }


def _enrich(msg: dict, chat_id: str, chat_name: str, is_group: bool,
            decrypted_dir: str, resolve_media: bool = True) -> dict:
    """补统一字段（在上游字段基础上原地加，不覆盖）。"""
    ts = msg.get("create_time")
    base_type = int(msg.get("msg_type") or 0) & LOCAL_TYPE_MASK
    msg["msg_id"] = f"{chat_id}:{msg.get('id')}:{ts}"
    msg["chat_id"] = chat_id
    msg["chat_name"] = chat_name
    msg["is_group"] = is_group
    msg["timestamp"] = ts
    msg["time"] = format_ts(ts)
    msg["type"] = base_type
    msg["type_name"] = type_name(base_type)
    # 统一字段名：side / sender（调用方不必记 is_sender / sender_side / sender_name）
    msg["side"] = msg.get("sender_side") or ("me" if msg.get("is_sender") else "other")
    msg["sender"] = msg.get("sender_name")
    # 系统消息（10000/10002）**无条件**归到 system。
    # 上游 sender_model 的判定顺序是 Name2Id → 内容证据 → origin_source==1
    # → 系统类型 → unknown，所以 origin_source==1 的系统消息会先被判成 me
    # （本机实测 85 条系统消息里有 7 条 origin=1）。系统消息既不是「我」发的，
    # 也不是「对方」发的，单独一类才对——否则前端会显示成我说的话。
    if base_type in SYSTEM_TYPES:
        msg["side"] = "system"
        msg["sender"] = "系统消息"
    msg["text"] = compose_text(msg)

    parsed = msg.get("xml_parsed")
    if isinstance(parsed, dict) and parsed.get("quote_content"):
        msg["quote"] = {
            "content": parsed.get("quote_content"),
            "wxid": parsed.get("quote_username"),
        }

    media = msg.get("media_info")
    if isinstance(media, dict):
        if media and resolve_media:
            local_path = media.get("local_path")
            abs_path = resolve_media_path(decrypted_dir, local_path)
            media["abs_path"] = abs_path
            media["exists"] = bool(abs_path and os.path.isfile(abs_path))
            if local_path and not media["exists"]:
                log.debug("媒体文件未找到: %s", local_path)
        if media.get("duration"):
            msg["duration"] = media["duration"]
    return msg


def parse_chat(decrypted_dir: str, chat_id: str, **kwargs) -> dict:
    """解析单个会话，返回统一结果结构。"""
    try:
        data = load_chat_messages(decrypted_dir, chat_id, **kwargs)
    except FileNotFoundError as e:
        return fail(EC.ERR_CHAT_NOT_FOUND, str(e), {"chat_id": chat_id})
    except Exception as e:
        return fail(EC.ERR_QUERY, f"{type(e).__name__}: {e}", {"chat_id": chat_id})
    if not data["messages"]:
        return fail(EC.ERR_NO_MESSAGES,
                    f"会话「{data['chat_name']}」在该时间范围内没有消息",
                    data)
    return ok(f"{data['chat_name']}: {data['returned']} 条消息"
              f"（{data['first_time']} ~ {data['last_time']}）", data)


# ---------------------------------------------------------------------------
# 全库：会话 = 表 的索引
# ---------------------------------------------------------------------------
def chat_table_index(decrypted_dir: str) -> List[dict]:
    """列出库里每个会话消息表：``[{chat_id, chat_name, is_group, db_path, table}]``。

    会话 id 靠 md5 反查。**反查池子必须包含 contact + session 的全部 username**：
    分片自己的 ``Name2Id`` 只是「出现过」的子集（本机 51 个联系人只进了 39 个），
    一个从没发过言的群只在 contact 里、Name2Id 里没有 —— 只查 Name2Id 会把它
    退化成 ``unknown_<hash>``，全库导出时就解析不出来。
    """
    from . import wx_contact
    names = {c["username"]: c for c in wx_contact.chats(decrypted_dir)}
    # 反查池：contact 全集 + session 全集，再叠加各分片的 Name2Id
    pool = set(names)
    try:
        pool |= {c["wxid"] for c in wx_contact.contacts(decrypted_dir) if c.get("wxid")}
    except Exception:
        log.exception("读 contact 全集失败，反查池只剩 session")
    out = []
    for sh in wx_source.shards(decrypted_dir):
        mapping = wx_source.name2id(sh["db_path"])
        ids = pool | {u for u in mapping.values() if u}
        md5_to_id = {wx_source.md5_chat(u): u for u in ids}
        for table in sh["chat_tables"]:
            h = table[4:]
            chat_id = md5_to_id.get(h) or md5_to_id.get(h.lower())
            if not chat_id:
                chat_id = f"unknown_{h[:8]}"
            meta = names.get(chat_id, {})
            out.append({
                "chat_id": chat_id,
                "chat_name": meta.get("display_name") or chat_id,
                "is_group": chat_id.endswith("@chatroom"),
                "db_path": sh["db_path"],
                "table": table,
            })
    return out


def chat_id_from_table(db_path: str, table: str) -> Optional[str]:
    """单表 → 会话 id（反查失败返回 None）。"""
    return wx_source.chat_id_for_table(db_path, table)


# ---------------------------------------------------------------------------
# 监听用：只取时间窗口内的消息（轻量，不复用 chat 级缓存）
# ---------------------------------------------------------------------------
def poll_window(decrypted_dir: str, start_ts: int, end_ts: int = None,
                wxid: str = None, name_map: dict = None,
                parse_xml: bool = True, resolve_media: bool = False,
                only_chats: list = None, latest_only: bool = False) -> List[dict]:
    """取 ``[start_ts, end_ts]`` 内所有会话的消息（按时间升序）。

    与 :func:`load_chat_messages` 的区别：

    - 不按会话走，而是遍历所有分片的全部 ``Msg_*`` 表，SQL 直接按 ``create_time`` 过滤
      （监听只关心最近几分钟，通常每个表只有几行）
    - ``resolve_media=False`` 默认不解析媒体文件路径（监听用不到，省 IO）

    Args:
        name_map: ``{chat_id: 显示名}``，传进来可避免每条消息都查联系人库
        only_chats: 只解析这些会话的 ``Msg_`` 表（增量用；None = 全部）
        latest_only: 每个会话只取**最新一条**（监听只要"最后一句是谁说的"）。
            走 SQL ``ORDER BY create_time DESC LIMIT 1``，不再解析整张表

    Returns:
        消息列表（字段同 :func:`load_chat_messages`），已按时间升序。
    """
    api = _msg_api()
    name_map = name_map or {}
    out: List[dict] = []

    for sh in wx_source.shards(decrypted_dir):
        conn = sqlite3.connect(sh["db_path"])
        try:
            mapping = api["load_name2id"](conn)
            md5_to_id = {wx_source.md5_chat(u): u for u in mapping.values()}
            only_md5 = None
            if only_chats is not None:
                only_md5 = {wx_source.md5_chat(c) for c in only_chats}
            for table in sh["chat_tables"]:
                h = table[4:]
                if only_md5 is not None and h not in only_md5:
                    continue
                chat_id = md5_to_id.get(h) or md5_to_id.get(h.lower())                     or f"unknown_{h[:8]}"
                is_group = chat_id.endswith("@chatroom")
                sender_map = _sender_map_cached(api, sh["db_path"], conn, table,
                                                wxid, chat_id)
                rows = _rows_from_shard(sh["db_path"], table, start_ts, end_ts, None,
                                        limit=1 if latest_only else None,
                                        desc=bool(latest_only))
                for row in rows:
                    msg = api["row_to_message"](
                        row, chat_id, decrypted_dir, parse_xml=parse_xml,
                        sender_map=sender_map, own_wxid=wxid, name2id=mapping)
                    _enrich(msg, chat_id, name_map.get(chat_id, chat_id), is_group,
                            decrypted_dir, resolve_media=resolve_media)
                    out.append(msg)
        except sqlite3.Error:
            continue
        finally:
            conn.close()

    out.sort(key=lambda m: (m.get("timestamp") or 0, m.get("id") or 0))
    log.debug("poll_window %s~%s: %d 条", start_ts, end_ts, len(out))
    return out
