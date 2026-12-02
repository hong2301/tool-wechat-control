# -*- coding: utf-8 -*-
"""原子函数：库结构探测（分片 / 消息表 / 会话反查）。

微信 4.x 的消息不在一个大表里，而是：

    message/message_0.db, message_1.db, ...     分片，每个库一批 Msg_<hash> 表
    Msg_<hash> 的 hash = md5(会话 id)            同一会话的消息可能散在多个分片
    Name2Id(rowid, user_name)                   分片内 rowid ↔ wxid

所以「解析某个会话」= 在**所有分片**里找 ``Msg_<md5(chat_id)>``，再合并按时间排序。

    kind_of(path)              → decrypted_dir / encrypted_dir / message_db / chats_index
    shards(decrypted_dir)      → [{db_path, db_idx, size_mb, chat_tables}]
    table_for_chat(db, chat_id)→ 表名 / None
    chat_id_for_table(db, tbl) → 会话 id / None（需要 Name2Id 里能对上 md5）
    overview(decrypted_dir)    → 分片数 / 会话表数 / 消息总数 / 时间跨度
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from typing import List, Optional

from ..common.logs import get_logger
from ..common.result import EC, fail, ok

log = get_logger(__name__)

_SQLITE_HEADER = b"SQLite format 3\x00"
_SHARD_RE = re.compile(r"^message_(\d+)\.db$", re.IGNORECASE)


def _head(path: str) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(16)
    except OSError:
        return b""


def kind_of(path: str) -> str:
    """判断输入是什么东西。"""
    if not path or not os.path.exists(path):
        return "missing"
    p = os.path.abspath(path)
    if os.path.isfile(p):
        if _head(p) != _SQLITE_HEADER:
            return "encrypted_db"
        if _SHARD_RE.match(os.path.basename(p)):
            return "message_db"
        try:
            conn = sqlite3.connect(p)
            names = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            conn.close()
        except sqlite3.Error:
            return "unknown_db"
        if {"chats", "messages"} <= names:
            return "chats_index"
        return "sqlite_db"
    if os.path.isdir(os.path.join(p, "message")):
        names = os.listdir(os.path.join(p, "message"))
        sample = next((n for n in names if n.endswith(".db")), None)
        if sample and _head(os.path.join(p, "message", sample)) == _SQLITE_HEADER:
            return "decrypted_dir"
        return "encrypted_dir"
    return "unknown_dir"


def md5_chat(chat_id: str) -> str:
    return hashlib.md5(str(chat_id).encode()).hexdigest()


def shards(decrypted_dir: str) -> List[dict]:
    """按编号列出 message 分片。"""
    msg_dir = os.path.join(decrypted_dir, "message")
    out = []
    if not os.path.isdir(msg_dir):
        return out
    for name in os.listdir(msg_dir):
        m = _SHARD_RE.match(name)
        if not m:
            continue
        p = os.path.join(msg_dir, name)
        try:
            size_mb = round(os.path.getsize(p) / 1024 / 1024, 1)
        except OSError:
            size_mb = 0
        out.append({
            "db_path": p,
            "db_idx": int(m.group(1)),
            "size_mb": size_mb,
            "chat_tables": chat_tables(p),
        })
    out.sort(key=lambda d: d["db_idx"])
    log.debug("分片 %d 个: %s", len(out),
              [(os.path.basename(s["db_path"]), len(s["chat_tables"])) for s in out])
    return out


def chat_tables(db_path: str) -> List[str]:
    """一个分片里的全部 ``Msg_*`` 表名。"""
    try:
        conn = sqlite3.connect(db_path)
        try:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    return sorted(r[0] for r in rows)


def table_for_chat(db_path: str, chat_id: str) -> Optional[str]:
    """会话 id → ``Msg_<md5>`` 表名（表不存在返回 None）。"""
    want = f"Msg_{md5_chat(chat_id)}"
    tables = chat_tables(db_path)
    if want in tables:
        return want
    # 微信有时对表名大小写/前缀处理不同，兜底做一次不区分大小写匹配
    low = want.lower()
    for t in tables:
        if t.lower() == low:
            return t
    return None


def name2id(db_path: str) -> dict:
    """**该分片自己的** ``{rowid: user_name}``；没有该表返回 {}。

    ⚠️ 必须按分片读，不能读一次全局复用：同一个账号的不同分片各有自己的
    ``Name2Id``，行数都不一样（本机实测 biz_message_0=2 / media_0=6 /
    message_0=39 / message_fts=39）。``real_sender_id`` 只在本分片内有意义，
    拿去查别的分片的 Name2Id 必然指错人。
    """
    try:
        conn = sqlite3.connect(db_path)
        try:
            rows = conn.execute("SELECT rowid, user_name FROM Name2Id").fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    out = {}
    for rid, uname in rows:
        if isinstance(uname, bytes):
            uname = uname.decode("utf-8", "replace")
        if rid is not None and uname:
            out[int(rid)] = str(uname).strip()
    return out


def chat_id_for_table(db_path: str, table_name: str) -> Optional[str]:
    """``Msg_<hash>`` → 会话 id：用分片 Name2Id 里所有 username 的 md5 反查。"""
    if not table_name.startswith("Msg_"):
        return None
    h = table_name[4:].lower()
    for uname in name2id(db_path).values():
        if md5_chat(uname) == h:
            return uname
    return None


def resolve_dir(path: str, force: bool = False) -> dict:
    """把输入统一成可解析的明文目录（必要时解密）。"""
    kind = kind_of(path)
    if kind == "missing":
        return fail(EC.ERR_NO_DB_DIR, f"路径不存在: {path}")
    log.debug("输入类型 %s: %s", kind, path)
    if kind == "decrypted_dir":
        return ok(f"已解密目录: {path}", {"decrypted_dir": os.path.abspath(path)})
    if kind == "encrypted_dir":
        from . import wx_decrypt
        r = wx_decrypt.ensure_decrypted(path, force=force)
        if not r["ok"]:
            return r
        return ok(r["message"], {"decrypted_dir": r["data"]["out_dir"]})
    if kind == "message_db":
        parent = os.path.dirname(os.path.abspath(path))
        return ok(f"使用分片所在目录: {os.path.dirname(parent)}",
                  {"decrypted_dir": os.path.dirname(parent), "single_shard": os.path.abspath(path)})
    if kind == "encrypted_db":
        return fail(EC.ERR_NOT_DECRYPTED,
                    f"这是加密库，请传目录（会自动解密）或先运行 decrypt: {path}")
    return fail(EC.ERR_UNSUPPORTED, f"无法识别输入类型（{kind}）: {path}")


def resolve_default(force: bool = False) -> dict:
    """不传 source 时定位可解析的明文目录。

    真源永远是微信自己的数据目录，所以：
    1. 微信默认位置（正在登录的账号 → 配置记录 → 全盘扫描）
       已是缓存过的明文就直接用，否则解密到临时目录
    2. 上面都找不到时，用临时目录里已有的解密副本

    Returns:
        ``data = {"decrypted_dir": ...}``
    """
    import glob
    from ..common.paths import cache_dir
    from . import wx_data_dir, wx_decrypt

    try:
        r = wx_data_dir.resolve()
    except Exception as e:
        log.warning("自动定位微信数据目录失败: %s", e)
        r = None
    if r and r["ok"]:
        db_path = r["data"]["db_path"]
        cached = os.path.join(cache_dir("decrypted"),
                              os.path.basename(os.path.dirname(db_path)))
        if kind_of(cached) == "decrypted_dir" and not force                 and not wx_decrypt.needs_refresh(db_path, cached):
            log.info("使用已解密缓存: %s", cached)
            return ok(f"使用已解密缓存: {cached}", {"decrypted_dir": cached})
        dec = wx_decrypt.ensure_decrypted(db_path, force=force)
        if dec["ok"]:
            return ok(dec["message"], {"decrypted_dir": dec["data"]["out_dir"]})

    root = cache_dir("decrypted")
    cands = sorted(glob.glob(os.path.join(root, "*", "message")),
                   key=os.path.getmtime, reverse=True) if os.path.isdir(root) else []
    for cand in cands:
        d = os.path.dirname(cand)
        if kind_of(d) == "decrypted_dir":
            log.info("使用临时目录里的解密副本: %s", d)
            return ok(f"使用已解密缓存: {d}", {"decrypted_dir": d})

    return fail(EC.ERR_NO_WECHAT_DATA,
                "没找到微信数据目录。请用 --source 指定，例如 "
                "D:/xwechat_files/wxid_xxx/db_storage")


def overview(decrypted_dir: str) -> dict:
    """库概况：分片、会话表、消息总数、时间跨度。"""
    shard_list = shards(decrypted_dir)
    total_rows = 0
    min_ts = None
    max_ts = None
    table_count = 0
    for sh in shard_list:
        try:
            conn = sqlite3.connect(sh["db_path"])
            for table in sh["chat_tables"]:
                table_count += 1
                try:
                    n, lo, hi = conn.execute(
                        f"SELECT COUNT(*), MIN(create_time), MAX(create_time) FROM [{table}]"
                    ).fetchone()
                except sqlite3.Error:
                    continue
                total_rows += n or 0
                if lo:
                    min_ts = lo if min_ts is None else min(min_ts, lo)
                if hi:
                    max_ts = hi if max_ts is None else max(max_ts, hi)
            conn.close()
        except sqlite3.Error:
            continue
    from ..common.timerange import format_ts
    return {
        "decrypted_dir": os.path.abspath(decrypted_dir),
        "shards": len(shard_list),
        "shard_files": [os.path.basename(s["db_path"]) for s in shard_list],
        "chat_tables": table_count,
        "messages": total_rows,
        "first_time": format_ts(min_ts),
        "last_time": format_ts(max_ts),
        "contact_db": os.path.isfile(os.path.join(decrypted_dir, "contact", "contact.db")),
        "session_db": os.path.isfile(os.path.join(decrypted_dir, "session", "session.db")),
    }


def inspect(path: str) -> dict:
    """探测输入并给出概况，返回统一结果结构。"""
    kind = kind_of(path)
    if kind in ("decrypted_dir", "encrypted_dir", "message_db"):
        r = resolve_dir(path)
        if not r["ok"]:
            return r
        data = overview(r["data"]["decrypted_dir"])
        data["kind"] = kind
        log.info("库概况: %d 分片 / %d 表 / %d 条消息 (%s ~ %s)",
                 data["shards"], data["chat_tables"], data["messages"],
                 data["first_time"], data["last_time"])
        return ok(f"{data['shards']} 个分片 / {data['chat_tables']} 个会话表 / "
                  f"{data['messages']} 条消息（{data['first_time']} ~ {data['last_time']}）",
                  data)
    if kind == "chats_index":
        return ok("这是索引库 data/chats.db（含 chats/messages/contacts 三张表）",
                  {"kind": kind, "path": os.path.abspath(path)})
    if kind == "encrypted_db":
        return fail(EC.ERR_NOT_DECRYPTED, f"加密库，需要先解密: {path}", {"kind": kind})
    return fail(EC.ERR_UNSUPPORTED, f"无法识别的输入（{kind}）: {path}", {"kind": kind})
