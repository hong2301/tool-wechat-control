# -*- coding: utf-8 -*-
"""功能函数：常驻监听新消息，维护「当天全部消息」的待回复 CSV。

设计（低开销）：

- 每 ``interval`` 秒跑一轮，每轮只取 ``window`` 秒内的消息（SQL 按 create_time 过滤）
- 源库没变化时不解密（``wx_source.resolve_default`` 内置 mtime 检查）
- 会话显示名只查一次，之后走内存映射
- 不解析媒体路径（监听用不到）
- 消息按 ``msg_id`` 去重，跨天自动清空重来

输出（英文文件名）：

    data/pending_reply.csv      列：time, name, content

``name`` 的格式：群聊是 ``群名/发言人``，单聊是对方显示名，自己发的是 ``我``。

    monitor(interval=300, window=300) → 统一结果结构（Ctrl+C 停止）
"""

from __future__ import annotations

import csv
import os
import time
from datetime import datetime

from ..atom import wx_contact, wx_message, wx_source
from ..common.logs import get_logger
from ..common.result import EC, fail, ok

log = get_logger(__name__)

DEFAULT_INTERVAL = 300      # 轮询间隔（秒）
DEFAULT_WINDOW = 300        # 每轮解析的时间窗口（秒）
CSV_COLUMNS = ["time", "name", "content"]


def _today_start_ts() -> int:
    d = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return int(d.timestamp())


def _date_str(ts: int) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _display_name(msg: dict) -> str:
    """CSV 的 name 列：群聊 群名/发言人，单聊 对方名，自己 我。"""
    side = msg.get("side")
    if side == "me":
        return "我"
    if side == "system":
        return "系统"
    chat_name = msg.get("chat_name") or msg.get("chat_id")
    if msg.get("is_group"):
        sender = msg.get("sender") or "未知"
        return f"{chat_name}/{sender}"
    return chat_name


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


def _resolve_dir() -> dict:
    """拿可解析的明文目录（必要时自动解密/刷新）。"""
    return wx_source.resolve_default()


def monitor(interval: int = DEFAULT_INTERVAL,
            window: int = DEFAULT_WINDOW,
            out_path: str = None,
            once: bool = False,
            backfill_today: bool = True,
            stop_after: int = None,
            on_new=None,
            on_progress=None) -> dict:
    """常驻监听新消息并维护待回复 CSV。

    Args:
        interval: 轮询间隔（秒），默认 300
        window: 每轮解析的时间窗口（秒），默认 300
        out_path: CSV 路径，默认 ``data/pending_reply.csv``
        once: 只跑一轮（测试用）
        backfill_today: 启动时先回溯当天 00:00 到现在的消息（默认 True）
        stop_after: 跑够多少轮就停（测试用）
        on_new: 发现新消息时的回调 ``callback(messages)``
        on_progress: 每轮进度回调 ``callback(info: dict)``

    Returns:
        data = ``{csv, rounds, total, today, last_round_new}``
    """
    interval = max(5, int(interval))
    window = max(10, int(window))

    r = _resolve_dir()
    if not r["ok"]:
        return r
    decrypted = r["data"]["decrypted_dir"]

    # 会话显示名映射（只查一次）
    chats = {c["username"]: c["display_name"] for c in wx_contact.chats(decrypted)}
    wxid = wx_contact.infer_own_wxid(decrypted)

    if out_path is None:
        from ..common.paths import data_dir
        out_path = os.path.join(data_dir(), "pending_reply.csv")

    # 当天起点
    now = int(time.time())
    day = _date_str(now)
    day_start = _today_start_ts()
    cursor = day_start if backfill_today else now - window

    seen = set()
    rows = []
    rounds = 0
    total = 0
    last_new = 0

    log.info("监听启动 interval=%ss window=%ss csv=%s", interval, window, out_path)
    log.info("回溯起点: %s（backfill_today=%s）",
             datetime.fromtimestamp(cursor).strftime("%Y-%m-%d %H:%M:%S"),
             backfill_today)

    try:
        while True:
            r = _resolve_dir()
            if r["ok"]:
                decrypted = r["data"]["decrypted_dir"]
            now = int(time.time())

            # 跨天：清空重来
            today = _date_str(now)
            if today != day:
                log.info("跨天 %s -> %s，重置待回复列表", day, today)
                day = today
                day_start = _today_start_ts()
                cursor = max(day_start, cursor)
                seen.clear()
                rows = []

            start = max(day_start, min(cursor - 2, now - window))
            msgs = wx_message.poll_window(decrypted, start, now,
                                          wxid=wxid, name_map=chats,
                                          resolve_media=False)

            fresh = [m for m in msgs if m["msg_id"] not in seen]
            for m in fresh:
                seen.add(m["msg_id"])
            last_new = len(fresh)
            total += last_new
            if fresh:
                rows.extend(fresh)
                rows.sort(key=lambda m: (m.get("timestamp") or 0, m.get("id") or 0))
                if on_new:
                    try:
                        on_new(fresh)
                    except Exception:
                        log.exception("on_new 回调异常")

            # 当天全部消息写盘（无论有无新消息，保证文件存在）
            _write_csv(rows, out_path)

            cursor = now
            rounds += 1
            info = {"round": rounds, "new": last_new, "today": len(rows),
                    "csv": out_path}
            log.info("第 %d 轮：新消息 %d，当天累计 %d", rounds, last_new, len(rows))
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

    return ok(f"监听结束：{rounds} 轮，累计 {total} 条新消息，当天 {len(rows)} 条",
              {"csv": out_path, "rounds": rounds, "total": total,
               "today": len(rows), "last_round_new": last_new})
