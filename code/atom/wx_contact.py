# -*- coding: utf-8 -*-
"""原子函数：联系人 / 会话 / 群成员。

数据来源（已解密目录）：

    contact/contact.db   contact 表（好友、群、公众号）、chat_room、chatroom_member
    session/session.db   SessionTable（会话列表）
    message/*.db         Msg_<hash> 表（哪些会话真的有消息）

    contacts(dir)          → 全部联系人（含显示名）
    chats(dir)             → 有消息的会话（含消息条数、分片表）
    find_chats(dir, key)   → 按 显示名/备注/微信号/wxid 匹配，返回统一结果
    resolve_name(dir, wxid)
    group_members(dir, chatroom_id)
"""

from __future__ import annotations

import os
import re
import sqlite3
from typing import List, Optional

from ..common.engine import ensure_engine
from ..common.logs import get_logger
from ..common.result import EC, fail, ok

log = get_logger(__name__)


def _contact_db(decrypted_dir: str) -> Optional[str]:
    for rel in (("contact", "contact.db"), ("Contact", "contact.db")):
        p = os.path.join(decrypted_dir, *rel)
        if os.path.isfile(p):
            return p
    return None


def _display(uname: str, remark: str, nick: str, alias: str) -> str:
    uname = (uname or "").strip()
    for v in (remark, nick, alias):
        v = (v or "").strip()
        if v and v != uname:
            return v
    return uname


def contacts(decrypted_dir: str) -> List[dict]:
    """全部联系人 ``[{wxid, display_name, remark, nick_name, alias, is_group}]``。"""
    db = _contact_db(decrypted_dir)
    if not db:
        return []
    out = []
    try:
        conn = sqlite3.connect(db)
        try:
            rows = conn.execute(
                "SELECT username, remark, nick_name, alias FROM contact"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    for uname, remark, nick, alias in rows:
        uname = (uname or "").strip()
        if not uname:
            continue
        out.append({
            "wxid": uname,
            "display_name": _display(uname, remark, nick, alias),
            "remark": (remark or "").strip(),
            "nick_name": (nick or "").strip(),
            "alias": (alias or "").strip(),
            "is_group": uname.endswith("@chatroom"),
        })
    return out


def chats(decrypted_dir: str) -> List[dict]:
    """有消息的会话列表（按消息条数降序）。"""
    ensure_engine()
    from chat_list import scan_chats
    try:
        chat_list, _id_to_name, _name_to_id = scan_chats(decrypted_dir)
    except Exception:
        return []
    for c in chat_list:
        c["is_group"] = bool(c.get("is_group"))
    log.info("会话数: %d（消息总数 %d）", len(chat_list),
             sum(c.get("msg_count", 0) for c in chat_list))
    return chat_list


def find_chats(decrypted_dir: str, key: str, limit: int = 10) -> dict:
    """按关键字找会话：精确（wxid/显示名/备注/别名）> 子串模糊。"""
    if not key or not str(key).strip():
        return fail(EC.ERR_NO_CONTACT, "未提供联系人（wxid / 显示名 / 备注 / 微信号）")

    chat_list = chats(decrypted_dir)
    if not chat_list:
        return fail(EC.ERR_NO_CHATS, f"该目录下没有可用会话: {decrypted_dir}")

    cts = contacts(decrypted_dir)
    by_wxid = {c["wxid"]: c for c in cts}
    needle = str(key).strip().lower()

    def _extra(c):
        info = by_wxid.get(c["username"], {})
        return [info.get("alias", ""), info.get("remark", ""), info.get("nick_name", "")]

    exact = []
    for c in chat_list:
        pool = [c["username"], c["display_name"]] + _extra(c)
        if any(str(v or "").strip().lower() == needle for v in pool):
            exact.append(c)
    if exact:
        log.info("精确匹到 %d 个会话: %s", len(exact), [c["username"] for c in exact])
        return ok(f"精确匹配 {len(exact)} 个会话", exact[:limit])

    fuzzy = []
    for c in chat_list:
        pool = [c["username"], c["display_name"]] + _extra(c)
        if any(needle in str(v or "").strip().lower() for v in pool):
            fuzzy.append(c)
    if not fuzzy:
        log.warning("未找到联系人: %s", key)
        return fail(EC.ERR_NO_CONTACT,
                    f"未找到联系人「{key}」。可以先用 `chats` 看有哪些会话。",
                    {"key": key})
    if len(fuzzy) > limit:
        log.warning("模糊匹配过多: %s -> %d 个", key, len(fuzzy))
        # 太多命中：只把最可能有用的几条带回去，提示用 wxid 精确定位
        return fail(EC.ERR_AMBIGUOUS_CONTACT,
                    f"「{key}」匹配到 {len(fuzzy)} 个会话，请用 wxid 或更完整的名字",
                    fuzzy[:limit])
    log.info("模糊匹到 %d 个会话: %s", len(fuzzy), [c["username"] for c in fuzzy])
    return ok(f"模糊匹配 {len(fuzzy)} 个会话", fuzzy)


def resolve_name(decrypted_dir: str, wxid: str) -> str:
    """wxid → 显示名（拿不到就原样返回 wxid）。"""
    if not wxid:
        return wxid
    ensure_engine()
    try:
        from engine.services.name_resolver import resolve_wxid
        return resolve_wxid(decrypted_dir, wxid) or wxid
    except Exception:
        for c in contacts(decrypted_dir):
            if c["wxid"] == wxid:
                return c["display_name"]
        return wxid


def group_members(decrypted_dir: str, chatroom_id: str) -> List[dict]:
    """群成员 ``[{wxid, display_name, is_owner}]``。

    优先用 ``chatroom_member`` 关联表；老版本没有该表时退回解析
    ``chat_room.ext_buffer`` 里的 wxid 串。
    """
    db = _contact_db(decrypted_dir)
    if not db:
        return []
    try:
        conn = sqlite3.connect(db)
    except sqlite3.Error:
        return []

    by_wxid = {c["wxid"]: c for c in contacts(decrypted_dir)}
    out = []
    owner = ""
    try:
        row = conn.execute(
            "SELECT id, owner FROM chat_room WHERE username = ?", (chatroom_id,)
        ).fetchone()
        if row:
            room_id, owner = row[0], (row[1] or "")
        has_member_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chatroom_member'"
        ).fetchone()
        if row and has_member_table:
            rows = conn.execute(
                "SELECT c.username FROM chatroom_member m "
                "JOIN contact c ON c.id = m.member_id WHERE m.room_id = ?",
                (room_id,),
            ).fetchall()
            for (uname,) in rows:
                uname = (uname or "").strip()
                if not uname:
                    continue
                info = by_wxid.get(uname)
                out.append({
                    "wxid": uname,
                    "display_name": info["display_name"] if info else uname,
                    "is_owner": uname == owner,
                })
        if not out:
            # 老库：从 ext_buffer 里抽 wxid 串
            ext = conn.execute(
                "SELECT ext_buffer FROM chat_room WHERE username = ?", (chatroom_id,)
            ).fetchone()
            blob = ext[0] if ext and isinstance(ext[0], bytes) else b""
            seen = set()
            for m in re.finditer(rb"wxid_[A-Za-z0-9_\-]{4,40}", blob):
                uname = m.group(0).decode("ascii", "replace")
                if uname in seen:
                    continue
                seen.add(uname)
                info = by_wxid.get(uname)
                out.append({
                    "wxid": uname,
                    "display_name": info["display_name"] if info else uname,
                    "is_owner": uname == owner,
                })
    except sqlite3.Error:
        pass
    finally:
        conn.close()
    out.sort(key=lambda m: (not m["is_owner"], m["display_name"]))
    return out


def check_contacts(decrypted_dir: str) -> dict:
    """联系人库是否可用。"""
    db = _contact_db(decrypted_dir)
    if not db:
        return fail(EC.ERR_NO_DECRYPTED_DIR,
                    f"目录里没有 contact/contact.db: {decrypted_dir}")
    n = len(contacts(decrypted_dir))
    return ok(f"联系人库正常（{n} 个联系人）", {"contact_db": db, "contacts": n})


# ---------------------------------------------------------------------------
# 本人账号（own wxid）推断
# ---------------------------------------------------------------------------
#
# 发送者归属（me / other）需要知道「本人」是哪个 wxid。解密出来的目录名通常不带
# 账号信息（比如任意目录名），所以要自己找。按可靠性从高到低：
#
# 1. 路径里带 ``xwechat_files/<wxid>/db_storage``
# 2. 本机配置记录的数据目录（只有唯一账号时）
# 3. **单聊表投票**：单聊的参与者只有 {本人, 对方}，所以每个单聊表里
#    出现的、又不是对方 chat_id 的 id，基本都是本人；取票数最高者。
#    （实测本机备份数据：33 票、唯一候选，非常干净）
_WXID_RE = re.compile(r"(wxid_[A-Za-z0-9_\-]{4,40})")


def _wxid_from_path(path: str) -> Optional[str]:
    m = _WXID_RE.search(str(path or ""))
    return m.group(1) if m else None


def _wxid_candidates_from_config() -> List[str]:
    out = []
    try:
        from ..common import config
        for d in config.load_key_store().get("db_dirs") or []:
            w = _wxid_from_path(os.path.dirname(os.path.abspath(d)))
            if w and w not in out:
                out.append(w)
    except Exception:
        pass
    return out


def _vote_own_wxid(decrypted_dir: str) -> Optional[str]:
    from ..atom import wx_source
    from collections import Counter
    votes: Counter = Counter()
    for sh in wx_source.shards(decrypted_dir):
        mapping = wx_source.name2id(sh["db_path"])
        if not mapping:
            continue
        md5_to_id = {wx_source.md5_chat(u): u for u in mapping.values()}
        try:
            conn = sqlite3.connect(sh["db_path"])
        except sqlite3.Error:
            continue
        try:
            for table in sh["chat_tables"]:
                cid = md5_to_id.get(table[4:])
                if not cid or cid.endswith("@chatroom"):
                    continue
                try:
                    used = {r[0] for r in conn.execute(
                        f"SELECT DISTINCT real_sender_id FROM [{table}]")}
                except sqlite3.Error:
                    continue
                for name in {mapping[r] for r in used if r in mapping} - {cid}:
                    votes[name] += 1
        finally:
            conn.close()
    if not votes:
        return None
    best, n = votes.most_common(1)[0]
    # 只有显著领先才算数（避免把偶发的第三方当作本人）
    second = votes.most_common(2)[1][1] if len(votes) > 1 else 0
    return best if n >= max(2, second * 2) else None


def infer_own_wxid(decrypted_dir: str, explicit: str = None) -> Optional[str]:
    """推断「本人」的 wxid（用于发送者归属）。拿不到返回 None。"""
    if explicit:
        return explicit
    w = _wxid_from_path(decrypted_dir)
    if w:
        log.info("本人 wxid（路径推断）: %s", w)
        return w
    cands = _wxid_candidates_from_config()
    if len(cands) == 1:
        log.info("本人 wxid（配置推断）: %s", cands[0])
        return cands[0]
    w = _vote_own_wxid(decrypted_dir)
    if w:
        log.info("本人 wxid（单聊表投票）: %s", w)
        return w
    if cands:
        log.warning("本人 wxid 只能退回配置第一个候选: %s", cands[0])
        return cands[0]
    log.warning("无法推断本人 wxid，发送者归属会降级")
    return None
