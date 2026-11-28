# -*- coding: utf-8 -*-
"""回复主流程：待回复会话 → 规则过滤 → 调 salingo → 发回微信。

    reply_once(dry_run=False) → {"ok": bool, "handled": [...], "skipped": [...]}
    reply_loop(interval=5)    → 常驻循环（Ctrl+C / stop_event 停止）

依赖的都是现成的能力：

- ``func.f_monitor``：``list_pending`` / ``mark_replying`` / ``mark_done``
- ``atom.wx_message``：取会话最近消息当上下文
- ``func.f_send``：``send_text_to`` 发回微信（内部自动 初始化 + 加载聊天）
- ``reply.client``：同步问 salingo

约定：**失败也要 mark_done**——把会话从 replying 拿出来，下一轮监听会重新
把它放进 pending（对方最后说话 + 有新消息），不会漏。
"""

from __future__ import annotations

import json
import time
from typing import Optional

from code.atom import wx_message, wx_source
from code.common.logs import get_logger
from code.func import send_text_to
from code.func.f_monitor import list_pending, mark_done, mark_replying
from . import client, rules as rules_mod

log = get_logger(__name__)

CONTEXT_LIMIT = 12          # 送给 salingo 的最近消息条数


def _recent_messages(chat_id: str, limit: int = CONTEXT_LIMIT) -> list:
    """取会话最近 N 条消息（时间升序）。"""
    r = wx_source.resolve_default()
    if not r["ok"]:
        return []
    d = r["data"]["decrypted_dir"]
    try:
        data = wx_message.load_chat_messages(d, chat_id, desc=True, limit=limit,
                                             resolve_media=False)
        msgs = data.get("messages") or []
        msgs.reverse()
        return msgs
    except Exception as e:
        log.warning("取上下文失败 %s: %s", chat_id, e)
        return []


def _build_prompt(chat_name: str, is_group: bool, messages: list) -> str:
    """把「买家对话」拼成 salingo 能接上的文本。

    salingo 侧只能看到它跟我们这个 peer 的往来，**看不到买家的微信记录**，
    所以这里必须把买家是谁、聊到哪、最后一句是什么说清楚。
    """
    lines = [f"【买家】{chat_name}" + ("（群聊，发言人可能不止一个）" if is_group else "")]
    lines.append("【最近对话】")
    for m in messages[-CONTEXT_LIMIT:]:
        if m.get("side") == "me":
            who = "店主"                        # salingo 代表的一方
        elif is_group:
            who = m.get("sender") or chat_name  # 群里按发言人标
        else:
            who = chat_name                     # 单聊就是买家
        text = (m.get("text") or "").replace("\n", " ")
        lines.append(f"{who}：{text}")
    lines.append("")
    lines.append("（最后一句是买家说的，需要回复。用店主的口吻，一两句话，不要解释）")
    return "\n".join(lines)


def _context(chat_name: str, is_group: bool, messages: list) -> dict:
    return {
        "chat_name": chat_name,
        "is_group": bool(is_group),
        "recent": [
            {"who": "我" if m.get("side") == "me" else (m.get("sender") or chat_name),
             "text": m.get("text") or "",
             "time": m.get("time") or ""}
            for m in messages[-CONTEXT_LIMIT:]
        ],
    }


def reply_loop(interval: int = 5,
               stop_event=None,
               **kwargs) -> dict:
    """常驻回复循环：每 ``interval`` 秒跑一次 :func:`reply_once`。

    Args:
        interval: 轮询间隔（秒），默认 5
        stop_event: ``threading.Event``，set 后退出
        **kwargs: 透传给 reply_once（dry_run / rules_path / timeout_ms / max_chats）

    Returns:
        ``{"ok": True, "rounds": n, "handled": [...], "skipped": [...]}``
    """
    rounds = 0
    all_handled, all_skipped = [], []
    log.info("回复循环启动 interval=%ss", interval)
    while True:
        if stop_event is not None and stop_event.is_set():
            break
        try:
            r = reply_once(**kwargs)
            rounds += 1
            all_handled.extend(r.get("handled") or [])
            all_skipped.extend(r.get("skipped") or [])
        except Exception:
            log.exception("回复循环异常")
        if stop_event is not None:
            if stop_event.wait(interval):
                break
        else:
            time.sleep(interval)
    log.info("回复循环结束：%d 轮", rounds)
    return {"ok": True, "rounds": rounds,
            "handled": all_handled, "skipped": all_skipped}


def reply_once(dry_run: bool = False,
               rules_path: str = None,
               peer_addr: str = None,
               timeout_ms: int = client.DEFAULT_TIMEOUT_MS,
               max_chats: int = None) -> dict:
    """跑一轮回复。

    Args:
        dry_run: True 时只生成回复、不发送（打印出来）
        rules_path: 规则文件
        peer_addr: salingo 地址（默认 client.SALINGO_ADDR）
        timeout_ms: 等 salingo 的超时
        max_chats: 本轮最多处理几个会话（防一次处理太多）

    Returns:
        ``{"ok": bool, "handled": [...], "skipped": [...]}``
    """
    rules = rules_mod.load_rules(rules_path)
    pending = list_pending()
    if not pending:
        return {"ok": True, "message": "没有待回复会话",
                "handled": [], "skipped": []}

    if max_chats:
        pending = pending[:int(max_chats)]

    handled, skipped = [], []
    log.info("本轮待回复 %d 个会话", len(pending))

    for item in pending:
        chat_id = item.get("chat_id") or ""
        chat_name = item.get("chat_name") or chat_id
        is_group = chat_id.endswith("@chatroom")

        messages = _recent_messages(chat_id)
        decision = rules_mod.decide(chat_id, chat_name, is_group, messages,
                                    state=item, rules=rules)
        if not decision["reply"]:
            # 跳过也要「取走」（mark_replying -> mark_done），否则群聊概率会
            # 每轮重抽、日志刷屏。下一轮有新消息时会重新进入 pending。
            mark_replying(chat_id)
            mark_done(chat_id)
            log.info("跳过 %s：%s", chat_name, decision["reason"])
            skipped.append({"chat_id": chat_id, "chat_name": chat_name,
                            "reason": decision["reason"],
                            "log_only": decision["log_only"]})
            continue

        # 标记回复中（避免下一轮重复处理）
        mark_replying(chat_id)
        try:
            prompt = _build_prompt(chat_name, is_group, messages)
            ctx = _context(chat_name, is_group, messages)
            log.info("问 salingo：%s", chat_name)
            ans = client.ask(prompt, context=ctx, addr=peer_addr,
                             timeout_ms=timeout_ms)
            if not ans["ok"]:
                log.warning("salingo 没回 %s：%s", chat_name,
                            ans.get("status") or ans.get("error"))
                handled.append({"chat_id": chat_id, "chat_name": chat_name,
                                "ok": False, "status": ans.get("status"),
                                "error": ans.get("error")})
                continue

            reply_text = (ans.get("text") or "").strip()
            if not reply_text:
                handled.append({"chat_id": chat_id, "chat_name": chat_name,
                                "ok": False, "status": "empty_reply",
                                "error": "salingo 回了空内容"})
                continue

            if dry_run:
                log.info("[dry-run] 回复 %s：%s", chat_name, reply_text)
                handled.append({"chat_id": chat_id, "chat_name": chat_name,
                                "ok": True, "dry_run": True,
                                "reply": reply_text})
                continue

            sent = send_text_to(chat_name, reply_text)
            handled.append({"chat_id": chat_id, "chat_name": chat_name,
                            "ok": sent["ok"], "code": sent["code"],
                            "reply": reply_text,
                            "message": sent["message"]})
            log.info("已回复 %s：%s", chat_name,
                     "成功" if sent["ok"] else sent["message"])
        except Exception as e:
            log.exception("回复 %s 异常", chat_name)
            handled.append({"chat_id": chat_id, "chat_name": chat_name,
                            "ok": False, "status": "exception",
                            "error": f"{type(e).__name__}: {e}"})
        finally:
            # 成功/失败都拿出来：失败的下一轮会重新进 pending
            mark_done(chat_id)
            time.sleep(0.2)

    return {"ok": True,
            "message": f"处理 {len(handled)} 个，跳过 {len(skipped)} 个",
            "handled": handled, "skipped": skipped}
