# -*- coding: utf-8 -*-
"""功能函数：常驻监听新消息，按会话维护「当天全部消息」的待回复 CSV。

输出（一个会话一个文件）：

    data/pending_reply/在五和🏡.csv
    data/pending_reply/张三.csv
    ...

    列：time, name, content
    name：群聊是发言人，单聊是对方显示名，自己发的是「我」

低开销：

- 每 ``interval`` 秒跑一轮，每轮只取 ``window`` 秒内的消息（SQL 按 create_time 过滤）
- 源库没变化时不解密（内置 mtime 检查）
- 会话显示名只查一次，之后走内存映射
- 不解析媒体路径
- 消息按 ``msg_id`` 去重，跨天自动清空重来

    monitor(interval=300, window=300) → 统一结果结构（Ctrl+C 停止）
"""

from __future__ import annotations

import csv
import os
import time
from datetime import datetime

from ..atom import wx_contact, wx_data_dir, wx_decrypt, wx_message, wx_source
from ..common.logs import get_logger
from ..common.result import ok

log = get_logger(__name__)

DEFAULT_INTERVAL = 1        # 轮询间隔（秒）——每秒检查一次
DEFAULT_WINDOW = 300        # 每轮解析的时间窗口（秒）——最近 5 分钟
CSV_COLUMNS = ["time", "name", "content"]
INDEX_COLUMNS = ["time", "chat", "name", "content"]
INDEX_NAME = "_index.csv"      # 按时间倒序的总览（最新在前）


# ---------------------------------------------------------------------------
def _today_start_ts() -> int:
    d = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return int(d.timestamp())


def _date_str(ts: int) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _display_name(msg: dict) -> str:
    """name 列：群聊发言人 / 单聊对方名 / 自己=我 / 系统=系统。"""
    side = msg.get("side")
    if side == "me":
        return "我"
    if side == "system":
        return "系统"
    if msg.get("is_group"):
        return msg.get("sender") or "未知"
    return msg.get("chat_name") or msg.get("chat_id") or ""


def _safe_name(text: str, fallback: str) -> str:
    bad = '<>:"/\\|?*'
    name = "".join("_" if (c in bad or ord(c) < 32) else c for c in str(text or ""))
    name = name.strip().strip(".")
    return name[:80] or fallback


def _write_csv(rows: list, path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for m in rows:
            w.writerow({
                "time": m.get("time") or "",
                "name": _display_name(m),
                "content": (m.get("text") or "").replace("\r", " "),
            })
    os.replace(tmp, path)


def _write_index(groups: dict, chats: dict, path: str) -> None:
    """总览：当天全部消息按时间倒序（最新在前），带会话名。"""
    rows = []
    for chat_id, items in groups.items():
        chat_name = chats.get(chat_id) or (items[0].get("chat_name") if items else "") or chat_id
        for m in items:
            rows.append({
                "time": m.get("time") or "",
                "chat": chat_name,
                "name": _display_name(m),
                "content": (m.get("text") or "").replace("\r", " "),
            })
    rows.sort(key=lambda r: r["time"] or "", reverse=True)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=INDEX_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    os.replace(tmp, path)


def _chat_csv_path(out_dir: str, chat_id: str, chat_name: str, used: dict) -> str:
    """一个会话一个 CSV；重名时加 chat_id 前 6 位。"""
    base = _safe_name(chat_name, chat_id[:12])
    name = base
    if name in used and used[name] != chat_id:
        name = f"{base}_{chat_id[:6]}"
    used[name] = chat_id
    return os.path.join(out_dir, name + ".csv")


# ---------------------------------------------------------------------------
def monitor(interval: int = DEFAULT_INTERVAL,
            window: int = DEFAULT_WINDOW,
            out_dir: str = None,
            once: bool = False,
            backfill_today: bool = True,
            stop_after: int = None,
            on_new=None,
            on_progress=None) -> dict:
    """常驻监听新消息，按会话写待回复 CSV。

    Args:
        interval: 轮询间隔（秒），默认 300
        window: 每轮解析的时间窗口（秒），默认 300
        out_dir: 输出目录，默认 ``data/pending_reply``
        once: 只跑一轮（测试用）
        backfill_today: 启动时先回溯当天 00:00 到现在的消息（默认 True）
        stop_after: 跑够多少轮就停（测试用）
        on_new: 发现新消息时的回调 ``callback(messages)``
        on_progress: 每轮进度回调 ``callback(info: dict)``

    Returns:
        data = ``{out_dir, files, chats, rounds, total, today}``
    """
    interval = max(1, int(interval))
    window = max(10, int(window))

    r = wx_source.resolve_default()
    if not r["ok"]:
        return r
    decrypted = r["data"]["decrypted_dir"]

    chats = {c["username"]: c["display_name"] for c in wx_contact.chats(decrypted)}
    wxid = wx_contact.infer_own_wxid(decrypted)

    src_db = ""
    try:
        d = wx_data_dir.resolve()
        if d["ok"]:
            src_db = d["data"]["db_path"]
    except Exception:
        pass

    if out_dir is None:
        from ..common.paths import data_dir
        out_dir = os.path.join(data_dir(), "pending_reply")
    os.makedirs(out_dir, exist_ok=True)

    now = int(time.time())
    day = _date_str(now)
    day_start = _today_start_ts()
    cursor = day_start if backfill_today else now - window

    seen = set()
    groups = {}          # chat_id -> [msg]
    rounds = 0
    total = 0
    last_new = 0
    files = []

    log.info("监听启动 interval=%ss window=%ss dir=%s", interval, window, out_dir)
    log.info("回溯起点: %s（backfill_today=%s）",
             datetime.fromtimestamp(cursor).strftime("%Y-%m-%d %H:%M:%S"),
             backfill_today)

    last_src_mtime = -1.0
    first = True

    try:
        while True:
            now = int(time.time())

            today = _date_str(now)
            if today != day:
                log.info("跨天 %s -> %s，重置待回复列表", day, today)
                day = today
                day_start = _today_start_ts()
                cursor = max(day_start, cursor)
                seen.clear()
                groups.clear()

            # 每秒只做一次 stat：源库没变化就不必扫 SQL
            src_mtime = wx_decrypt._max_mtime(os.path.join(src_db, "message")) if src_db else 0.0
            changed = first or src_mtime != last_src_mtime

            fresh = []
            if changed:
                r = wx_source.resolve_default()
                if r["ok"]:
                    decrypted = r["data"]["decrypted_dir"]
                # 首轮：回溯当天 00:00 到现在；之后只取增量
                # `now - window` 是兜底（进程卡住/落后时最多回看 5 分钟）
                if first and backfill_today:
                    start = day_start
                else:
                    start = max(day_start, cursor - 2, now - window)
                msgs = wx_message.poll_window(decrypted, start, now,
                                              wxid=wxid, name_map=chats,
                                              resolve_media=False)
                fresh = [m for m in msgs if m["msg_id"] not in seen]
                for m in fresh:
                    seen.add(m["msg_id"])
                    groups.setdefault(m["chat_id"], []).append(m)
                last_src_mtime = src_mtime
                first = False

                # 只重写有变化的会话文件
                dirty = set(m["chat_id"] for m in fresh)
                used = {}
                files = []
                for chat_id in sorted(dirty):
                    items = groups.get(chat_id) or []
                    if not items:
                        continue
                    items.sort(key=lambda m: (m.get("timestamp") or 0, m.get("id") or 0))
                    chat_name = chats.get(chat_id) or items[0].get("chat_name") or chat_id
                    path = _chat_csv_path(out_dir, chat_id, chat_name, used)
                    _write_csv(items, path)
                    files.append(path)

                # 总览（按时间倒序）——文件列表里的第一个，最新消息在最上面
                index_path = os.path.join(out_dir, INDEX_NAME)
                _write_index(groups, chats, index_path)
                files.insert(0, index_path)

                if fresh and on_new:
                    try:
                        on_new(fresh)
                    except Exception:
                        log.exception("on_new 回调异常")

            last_new = len(fresh)
            total += last_new
            cursor = now
            rounds += 1
            info = {"round": rounds, "new": last_new, "today": len(seen),
                    "chats": len(groups), "out_dir": out_dir}
            log.info("第 %d 轮：新消息 %d，当天 %d 条 / %d 个会话",
                     rounds, last_new, len(seen), len(groups))
            if on_progress:
                try:
                    on_progress(info)
                except Exception:
                    log.exception("on_progress 回调异常")

            if once or (stop_after and rounds >= stop_after):
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        log.info("监听中断（Ctrl+C）")

    return ok(f"监听结束：{rounds} 轮，累计 {total} 条新消息，"
              f"当天 {len(seen)} 条 / {len(groups)} 个会话",
              {"out_dir": out_dir, "files": files, "chats": len(groups),
               "rounds": rounds, "total": total, "today": len(seen)})
