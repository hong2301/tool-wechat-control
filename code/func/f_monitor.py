# -*- coding: utf-8 -*-
"""功能函数：常驻监听，维护「待回复会话列表」（会话状态机）。

规则（按用户口径）：

- 只关心**最近 window 秒（默认 300 = 5 分钟）**内的消息，不存历史
- 待回复列表**只记会话名称 + 最后消息时间**，不存内容（需要时再翻库）
- 进入条件：窗口内有新消息 **且最后一句不是自己发的**（自己的名字 ``salingo``）
- 淘汰：会话进入列表超过 ``pending_ttl`` 秒（默认 600 = 10 分钟）自动移除
- 状态：``idle``（没有新消息）/ ``new``（有新消息但不该我回）/ ``pending``（待回复）/ ``replying``（回复中）
- 扫描时**先排除 replying**；没有新消息的跳过

输出：

    data/pending_reply.csv     chat, last_time, status
    data/reply_state.json      pending / replying 的完整状态（给 AI 回复模块用）

    monitor(interval=1, window=300) → 统一结果结构（Ctrl+C 停止）
"""

from __future__ import annotations

import csv
import json
import os
import sqlite3
import time
from datetime import datetime

from ..atom import wx_contact, wx_data_dir, wx_decrypt, wx_message, wx_source
from ..common.logs import get_logger
from ..common.result import ok

log = get_logger(__name__)

DEFAULT_INTERVAL = 1        # 轮询间隔（秒）
DEFAULT_WINDOW = 300        # 只看最近 5 分钟
DEFAULT_TTL = 600           # 待回复/回复中超过 10 分钟淘汰
NAME_MAP_TTL = 60           # 名字映射（新好友/新群）多久重建一次
FULL_SCAN_EVERY = 30        # 每 30 秒强制全量一次，兜住 session 表没更新的情况
DEFAULT_SELF_NAME = "salingo"

STATUS_IDLE = "idle"
STATUS_NEW = "new"
STATUS_PENDING = "pending"
STATUS_REPLYING = "replying"

# 白名单缓存：配置改完 1 秒内生效，不用每轮都读盘
_WL_CACHE = {"at": 0.0, "dm": [], "groups": []}


def _whitelist() -> dict:
    """读 reply.json 的 dm / groups（1 秒缓存）。

    **白名单由监控模块负责**：不在这里的会话根本不写进待回复列表，
    回复模块那边就完全不用考虑白名单（它拿到的都是该回的）。
    """
    now = time.time()
    if now - _WL_CACHE["at"] < 1.0:
        return _WL_CACHE
    try:
        from ..common.config import load_reply_config
        cfg = load_reply_config()
        _WL_CACHE["dm"] = list(cfg.get("dm") or [])
        _WL_CACHE["groups"] = list(cfg.get("groups") or [])
        _WL_CACHE["at"] = now
    except Exception:
        log.exception("读白名单失败，沿用上次的")
    return _WL_CACHE


def _in_whitelist(cid: str, name: str, is_group: bool) -> bool:
    items = _whitelist()["groups" if is_group else "dm"]
    if not items:
        return False
    for x in items:
        x = str(x or "").strip()
        if not x:
            continue
        if cid and x == cid:
            return True
        if name and (x == name or x in name or name in x):
            return True
    return False

# replying 超过这个秒数就当作「死会话」清掉（进程崩了、异常退出没走 mark_done）
REPLYING_TTL_S = 180

CSV_COLUMNS = ["chat", "last_time", "status"]


# ---------------------------------------------------------------------------
def _fmt(ts: int) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


try:
    import msvcrt
except ImportError:                      # 非 Windows 无锁，单机仍可用
    msvcrt = None


class _FileLock:
    """跨进程互斥：monitor 和 reply 都会读写同一个 state 文件。"""

    def __init__(self, path: str, timeout: float = 10.0):
        self.path = path + ".lock"
        self.timeout = timeout
        self._fh = None

    def __enter__(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        self._fh = open(self.path, "a+b")
        end = time.time() + self.timeout
        while True:
            try:
                if msvcrt:
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
                return self
            except OSError:
                if time.time() > end:
                    log.warning("等文件锁超时，继续执行: %s", self.path)
                    return self
                time.sleep(0.02)

    def __exit__(self, *exc):
        try:
            if msvcrt:
                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        try:
            self._fh.close()
        except OSError:
            pass


def _replace_retry(tmp: str, path: str, tries: int = 10, delay: float = 0.05) -> None:
    """Windows 上目标文件被别的进程打开时 os.replace 会报拒绝访问，重试几次。"""
    last = None
    for _ in range(tries):
        try:
            os.replace(tmp, path)
            return
        except PermissionError as e:
            last = e
            time.sleep(delay)
    # 兜底：直接把内容写进目标（非原子，但不至于中断监听）
    try:
        with open(tmp, "rb") as f:
            buf = f.read()
        with open(path, "wb") as f:
            f.write(buf)
        os.remove(tmp)
        log.warning("os.replace 失败，已直接覆盖写入: %s", path)
    except OSError:
        raise last


def _build_name_map(decrypted_dir: str, quiet: bool = False) -> dict:
    """``{wxid/chatroom_id: 显示名}``。

    先用联系人表铺底（session 空的账号也能拿到昵称），再叠会话列表。
    **必须在循环里定期重建**：运行期间新加的好友/新拉进的群不会自动出现，
    chat_name 会退化成 ``xxx@chatroom``，白名单按名字就匹配不上。

    ``quiet=True`` 时把 wx_contact 的 info 日志压掉（`chats()` 会打
    「会话数: N」，60 秒一条、一天 1440 条，纯噪音）。
    """
    import logging as _logging
    _lg = None
    _old_level = None
    if quiet:
        _lg = _logging.getLogger("wxctrl.atom.wx_contact")
        _old_level = _lg.level
        _lg.setLevel(_logging.WARNING)
    out = {}
    try:
        for c in wx_contact.contacts(decrypted_dir):
            if c.get("wxid"):
                out[c["wxid"]] = c.get("display_name") or c["wxid"]
    except Exception:
        log.warning("读取联系人表失败，chat_name 可能退化为 wxid")
    try:
        for c in wx_contact.chats(decrypted_dir):
            if c.get("username"):
                out[c["username"]] = c.get("display_name") or c["username"]
    except Exception:
        log.warning("读取会话列表失败")
    finally:
        if _lg is not None and _old_level is not None:
            _lg.setLevel(_old_level)
    return out


def _session_last_ts(decrypted_dir: str) -> dict:
    """``{chat_id: last_timestamp}``，来自 session.db。

    用来判断「哪些会话有新消息」，只解析这些会话的 Msg_ 表（14 张 → 1~2 张）。
    读不到就返回空 dict（调用方会退回全量）。
    """
    p = os.path.join(decrypted_dir, "session", "session.db")
    if not os.path.isfile(p):
        return {}
    out = {}
    try:
        conn = sqlite3.connect(p)
        try:
            for uname, ts in conn.execute(
                    "SELECT username, last_timestamp FROM SessionTable"):
                if uname and ts:
                    out[str(uname)] = int(ts)
        finally:
            conn.close()
    except sqlite3.Error as e:
        log.warning("读 session.db 失败（将退回全量扫描）: %s", e)
        return {}
    return out


def _load_state(path: str) -> dict:
    for _ in range(5):
        try:
            with _FileLock(path):
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            if isinstance(data, dict):
                data.setdefault("pending", {})
                data.setdefault("replying", {})
                data.setdefault("done", {})
                return data
            break
        except (OSError, ValueError):
            time.sleep(0.05)
    return {"pending": {}, "replying": {}, "done": {}}


def _save_state(path: str, state: dict, trust_replying: bool = True) -> None:
    """写 state。

    ``trust_replying=False`` 时，保存前把内存里的 ``replying`` 换成磁盘上的
    最新版本 —— monitor 只负责读它判断「这个会话在回复中」，**绝不写它**。

    为什么必须这样：monitor 主循环是
        load(state) → 同步三块 → 解密/扫描（几百 ms）→ save(全量)
    如果这期间 reply 已经把某个会话从 replying 里删掉了（mark_done），
    monitor 拿的是旧快照，save 时会把它**写回去**（复活）——那个会话就再也
    不会进 pending，整条链路卡到 10 分钟 TTL 才自愈。
    """
    if not trust_replying:
        try:
            fresh = _load_state(path)
            # replying 归 reply 独占：用磁盘最新的，别拿旧快照写回去
            state["replying"] = fresh.get("replying") or {}
            # done 也是 reply 写的：合并时取最大值，绝不让旧快照覆盖倒退
            merged = dict(fresh.get("done") or {})
            for k, v in (state.get("done") or {}).items():
                merged[k] = max(int(v or 0), int(merged.get(k) or 0))
            state["done"] = merged
        except Exception:
            log.exception("读最新 state 失败，沿用内存里的")
    state["updated_at"] = _fmt(int(time.time()))
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with _FileLock(path):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        _replace_retry(tmp, path)


def _write_csv(path: str, state: dict) -> None:
    rows = []
    for scope in ("pending", "replying"):
        for meta in state.get(scope, {}).values():
            rows.append({
                "chat": meta.get("chat_name", ""),
                "last_time": meta.get("last_time", ""),
                "status": scope,
            })
    rows.sort(key=lambda r: r["last_time"] or "", reverse=True)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with _FileLock(path):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow(r)
        _replace_retry(tmp, path)


def _is_self(msg: dict, self_name: str) -> bool:
    """这条消息是不是我自己发的。"""
    if msg.get("side") == "me":
        return True
    sender = str(msg.get("sender") or "").strip()
    if not self_name:
        return False
    return sender.lower() == str(self_name).strip().lower()


# ---------------------------------------------------------------------------
def monitor(interval: int = DEFAULT_INTERVAL,
            window: int = DEFAULT_WINDOW,
            out_path: str = None,
            state_path: str = None,
            self_name: str = None,
            pending_ttl: int = DEFAULT_TTL,
            once: bool = False,
            stop_after: int = None,
            stop_event=None,
            on_new=None,
            on_progress=None) -> dict:
    """常驻监听，维护待回复会话列表。

    Args:
        interval: 轮询间隔（秒），默认 1
        window: 只看最近多少秒的消息，默认 300
        out_path: 会话列表 CSV，默认 ``data/pending_reply.csv``
        state_path: 状态文件，默认 ``data/reply_state.json``
        self_name: 自己的微信名（判断"最后一句是我"）。None = 读个人配置
            ``~/.wechat_controller/reply.json`` 的 ``self_name``，读不到才用 salingo
        pending_ttl: 待回复/回复中超过多少秒淘汰，默认 600
        once: 只跑一轮（测试）
        stop_after: 跑够多少轮就停（测试）
        on_new: 每轮有新待回复会话时的回调 ``callback(list)``
        on_progress: 每轮进度回调 ``callback(info: dict)``

    Returns:
        data = ``{out_path, state_path, rounds, pending, replying, chats}``
    """
    interval = max(0.1, float(interval))     # 支持 0.2/0.3 这种亚秒间隔
    window = max(10, int(window))
    if not self_name:
        try:
            from ..common.config import load_reply_config
            self_name = load_reply_config().get("self_name") or DEFAULT_SELF_NAME
        except Exception:
            self_name = DEFAULT_SELF_NAME

    r = wx_source.resolve_default()
    if not r["ok"]:
        return r
    decrypted = r["data"]["decrypted_dir"]

    # 会话列表只是一部分账号有；用联系人/群名补全，否则 chat_name 会退化成 wxid
    chats = _build_name_map(decrypted)
    wxid = wx_contact.infer_own_wxid(decrypted)

    src_db = ""
    try:
        d = wx_data_dir.resolve()
        if d["ok"]:
            src_db = d["data"]["db_path"]
    except Exception:
        pass

    if out_path is None or state_path is None:
        from ..common.paths import data_dir
        base = data_dir()
        out_path = out_path or os.path.join(base, "pending_reply.csv")
        state_path = state_path or os.path.join(base, "reply_state.json")

    state = _load_state(state_path)
    rounds = 0
    last_src_mtime = -1.0
    first = True
    first_wrote = False          # 首轮一定落盘（建文件）
    seen_session_ts = {}         # 上轮各会话的 last_timestamp
    last_full_scan = 0.0         # 上次全量扫描时间
    last_map_refresh = 0.0       # 上次重建名字映射的时间

    log.info("监听启动 interval=%ss window=%ss ttl=%ss self=%r",
             interval, window, pending_ttl, self_name)
    log.info("输出: %s / %s", out_path, state_path)

    while True:
        try:
                now = int(time.time())

                # reply 是另一个进程，它把「已处理到哪条」写进同一个 state 文件。
                # monitor 的 state 在内存里长驻，不重读就看不到 → 会一直把已
                # 处理过的消息写回 pending。每轮只同步 done 这一段
                # （pending/replying 仍以 monitor 内存为准）。
                try:
                    _fresh = _load_state(state_path)
                    # done 由 reply 写，pending/replying 由 reply 增删 —— 三段都
                    # 要以文件为准，否则 monitor 每轮 _save_state 会把 reply 的
                    # 清理覆盖回旧值（pending 永远清不掉、reply 每秒重读同一批）。
                    for _k in ("pending", "replying", "done"):
                        state[_k] = _fresh.get(_k) or {}
                except Exception:
                    pass

                # 名字映射每 60 秒重建一次：新加的好友 / 新拉进的群只有重建后
                # 才能拿到显示名，否则白名单按名字永远匹配不上。
                if time.time() - last_map_refresh >= NAME_MAP_TTL:
                    try:
                        _new = _build_name_map(decrypted, quiet=True)
                        # 只在「出现了之前没有的会话」时记一行：新加的好友 /
                        # 新拉进的群都靠这个才算真正生效，平时静默不刷屏。
                        _added = set(_new) - set(chats)
                        if _added:
                            log.info("名字映射更新：新增 %d 个会话 %s", len(_added),
                                     list(_added)[:3])
                        chats = _new
                        last_map_refresh = time.time()
                    except Exception:
                        log.warning("重建名字映射失败，继续用旧的")

                src_mtime = wx_decrypt._max_mtime(os.path.join(src_db, "message")) if src_db else 0.0
                changed = first or src_mtime != last_src_mtime
                touched = []

                # 增量：只解析「session 表里 last_timestamp 变了的会话」。
                # 三层兜底防漏：
                #   ① 首轮 / 每 FULL_SCAN_EVERY 秒 → 全量
                #   ② session 表读不出来 → 全量
                #   ③ 消息库 mtime 变了但 session 一个都没变（异常）→ 全量
                only_chats = None
                if changed and not first:
                    full_due = (time.time() - last_full_scan) >= FULL_SCAN_EVERY
                    sess = _session_last_ts(decrypted)
                    if full_due or not sess:
                        only_chats = None
                    else:
                        hits = [cid for cid, ts in sess.items()
                                if ts > seen_session_ts.get(cid, 0)]
                        only_chats = hits if hits else None
                    seen_session_ts = sess
                    if only_chats is None:
                        last_full_scan = time.time()

                if changed:
                    r = wx_source.resolve_default()
                    if r["ok"]:
                        decrypted = r["data"]["decrypted_dir"]

                    msgs = wx_message.poll_window(
                        decrypted, now - window, now, wxid=wxid, name_map=chats,
                        resolve_media=False, only_chats=only_chats,
                        latest_only=True)     # 监听只要每个会话的最后一条

                    # 按会话聚合：最后一条消息 + 是否有消息
                    per_chat = {}
                    for m in msgs:
                        cid = m["chat_id"]
                        cur = per_chat.get(cid)
                        if cur is None or (m.get("timestamp") or 0) >= (cur.get("timestamp") or 0):
                            per_chat[cid] = m

                    for cid, last in per_chat.items():
                        meta = {
                            "chat_name": last.get("chat_name") or chats.get(cid) or cid,
                            "last_time": last.get("time") or "",
                            "last_ts": int(last.get("timestamp") or 0),
                        }
                        # 回复中：不动（交给 AI 回复模块）
                        if cid in state["replying"]:
                            state["replying"][cid].update(meta)
                            continue
                        # 系统消息（入群提示/撤回/拍一拍等）不算「对方说话」，
                        # 否则会进待回复 → 回一句「你已加入群聊」这种
                        if last.get("side") == "system":
                            continue
                        if _is_self(last, self_name):
                            # 最后一句是我 —— 不需要回复（从待回复里拿掉）
                            state["pending"].pop(cid, None)
                            continue
                        # reply 已经处理过这条消息（回过或按规则跳过）→ 不再写回
                        # pending。否则 monitor 在时间窗口内每秒都会把它加回来，
                        # reply 每轮清掉、monitor 每秒加回，形成空转死循环。
                        if meta["last_ts"] and meta["last_ts"] <= int(
                                (state.get("done") or {}).get(cid) or 0):
                            state["pending"].pop(cid, None)
                            continue
                        # 白名单（monitor 负责）：不在名单里的会话根本不进
                        # 待回复列表 —— 回复模块那边就不用再判一遍。
                        if not _in_whitelist(cid, meta["chat_name"],
                                             cid.endswith("@chatroom")):
                            state["pending"].pop(cid, None)
                            continue

                        # 对方最后说话 → 待回复（保留首次进入时间）
                        old = state["pending"].get(cid) or {}
                        meta["since"] = old.get("since") or now
                        state["pending"][cid] = meta
                        touched.append(meta)

                    last_src_mtime = src_mtime
                    first = False

                # 淘汰过期（待回复 + 回复中都按 since 算）
                expired = []
                for scope in ("pending", "replying"):
                    for cid, meta in list(state[scope].items()):
                        since = int(meta.get("since") or 0)
                        if since and now - since > pending_ttl:
                            state[scope].pop(cid, None)
                            expired.append(cid)

                # 无变化时不写盘：0.2 秒一轮的话，每秒写 10 次 state+csv
                # 是纯浪费（每次约 2.8ms）。只有重算过 / 有淘汰 / 首轮才落盘。
                dirty = bool(changed or expired or first_wrote is False)
                if dirty:
                    _write_csv(out_path, state)
                    # replying 归 reply 独占，monitor 只读不写（防竞态复活）
                    _save_state(state_path, state, trust_replying=False)
                    first_wrote = True

                if touched and on_new:
                    try:
                        on_new(touched)
                    except Exception:
                        log.exception("on_new 回调异常")

                rounds += 1
                info = {"round": rounds, "touched": len(touched),
                        "pending": len(state["pending"]),
                        "replying": len(state["replying"]),
                        "expired": len(expired)}
                if changed:
                    log.info("第 %d 轮：新待回复 %d，pending=%d replying=%d 淘汰=%d",
                             rounds, len(touched), info["pending"],
                             info["replying"], len(expired))
                if on_progress:
                    try:
                        on_progress(info)
                    except Exception:
                        log.exception("on_progress 回调异常")

                if once or (stop_after and rounds >= stop_after):
                    break
                if stop_event is not None:
                    if stop_event.wait(interval):
                        break
                else:
                    time.sleep(interval)
        except KeyboardInterrupt:
            log.info("监听中断（Ctrl+C）")
            break
        except Exception:
            log.exception("本轮监听失败，%ss 后重试", interval)
            time.sleep(interval)

    return ok(f"监听结束：{rounds} 轮，待回复 {len(state['pending'])}，"
              f"回复中 {len(state['replying'])}",
              {"out_path": out_path, "state_path": state_path,
               "rounds": rounds, "pending": len(state["pending"]),
               "replying": len(state["replying"]),
               "chats": {cid: m.get("chat_name") for cid, m in
                         state["pending"].items()}})


# ---------------------------------------------------------------------------
# 给 AI 回复模块用的状态操作（目前 AI 模块还没接，先把接口留好）
# ---------------------------------------------------------------------------
def list_pending(state_path: str = None,
                 ttl_seconds: int = REPLYING_TTL_S) -> list:
    """取待回复会话（AI 回复模块从这里取）。

    两条保护：

    1. **同一时刻只回一个会话**：``replying`` 非空就不取新的。回复是串行的
       （同一个微信窗口、同一套点位），并发会让两个会话抢窗口、互相关掉对方。
    2. **死会话自愈**：``replying`` 超过 ``ttl_seconds``（默认 10 分钟）视为卡死
       （进程崩过、异常退出没走 mark_done）。这里不靠定时器，就在每次取待回复
       时顺手清掉——反正回复模块每 0.2 秒就会调一次。
    """
    from ..common.paths import data_dir
    state_path = state_path or os.path.join(data_dir(), "reply_state.json")
    state = _load_state(state_path)

    # 1) 清死人：replying 里超时的
    now = int(time.time())
    replying = state.get("replying") or {}
    stale = [cid for cid, m in replying.items()
             if now - int((m or {}).get("since") or 0) > ttl_seconds]
    if stale:
        for cid in stale:
            replying.pop(cid, None)
        state["replying"] = replying
        _save_state(state_path, state)
        log.warning("清掉 %d 个超时 replying（>%ds）: %s",
                    len(stale), ttl_seconds, stale)

    # 2) 清理过死会话 → 本轮也结束（用户定的流程：过期就删、流程结束，
    #    不紧接着取新任务，让下一轮用干净状态重新开始）
    if stale:
        return []

    # 3) 还有活跃的回复中会话 → 说明上一轮还在处理，本轮结束，不抢新的
    if replying:
        return []

    return [dict(chat_id=cid, **meta) for cid, meta in state["pending"].items()]


def mark_replying(chat_id: str, state_path: str = None) -> bool:
    """把某个会话从 pending 移到 replying（开始回复）。"""
    from ..common.paths import data_dir
    state_path = state_path or os.path.join(data_dir(), "reply_state.json")
    state = _load_state(state_path)
    meta = state["pending"].pop(chat_id, None)
    if not meta:
        return False
    meta["since"] = int(time.time())
    state["replying"][chat_id] = meta
    _save_state(state_path, state)
    return True


def mark_done(chat_id: str, state_path: str = None, last_ts: int = None) -> bool:
    """回复完成：从 replying 移除，并记下「处理到哪条消息」。

    ``last_ts`` 写进 ``state["done"]``：monitor 之后看到同一会话的最后一条消息
    时间戳 <= 这个值，就不会再把它写回 pending（避免秒级空转）。
    """
    from ..common.paths import data_dir
    state_path = state_path or os.path.join(data_dir(), "reply_state.json")
    state = _load_state(state_path)
    existed = state["replying"].pop(chat_id, None) is not None
    if last_ts:
        done = state.setdefault("done", {})
        done[chat_id] = max(int(last_ts), int(done.get(chat_id) or 0))
        if len(done) > 500:                       # 防止无限增长
            for k in sorted(done, key=lambda x: done[x])[:len(done) - 500]:
                done.pop(k, None)
    _save_state(state_path, state)
    return existed
