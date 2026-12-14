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
import os
import threading
import time
from typing import Optional

from code.atom import wx_message, wx_source
from code.common.logs import get_logger
from code.func import send_text_to
from code.func.f_monitor import list_pending, mark_done, mark_replying
from code.reply import llm as llm_mod, preset_control
from code.reply import presets as presets_mod
from . import client, rules as rules_mod

log = get_logger(__name__)

MAX_SEND_RETRIES = 3        # 发送失败最多重试几次
MAX_HANDLE_SECONDS = 180    # 单轮处理的上限秒数，超了就放弃这一轮（防卡死）
RETRY_DELAY_SEC = 30        # 失败后隔多久再试（避免每秒狂调 AI）
CONTEXT_LIMIT = 12          # 送给 salingo 的最近消息条数


# ---------------------------------------------------------------------------
# 已回复记录：防止「刚回复的消息还没进库 → 监听重新入列 → 再回一次」
# 存 data/reply_handled.json（独立文件，不和监听的 reply_state.json 抢）
# ---------------------------------------------------------------------------
def _state_path() -> str:
    from code.common.paths import data_dir
    # 独立文件：reply_state.json 由监听进程独占（每秒读写），
    # 共用会互相覆盖 last_replied，导致重复回复。
    return os.path.join(data_dir(), "reply_handled.json")


def _read_state() -> dict:
    try:
        with open(_state_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write_state(state: dict) -> None:
    try:
        with open(_state_path(), "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _already_handled(chat_id: str, last_ts: int) -> bool:
    st = _read_state()
    done = int((st.get("last_replied") or {}).get(chat_id, 0))
    return bool(last_ts) and last_ts <= done


def _cached_reply(chat_id: str, last_ts: int) -> str:
    """重试时复用上次生成的回复。

    发送失败多半是点位/窗口这种**确定性错误**，重新问 AI 只会白烧 token，
    而且用户看到的就是同一句话。
    """
    st = _read_state()
    item = (st.get("reply_cache") or {}).get(chat_id) or {}
    if int(item.get("last_ts") or 0) == int(last_ts or 0):
        return str(item.get("text") or "")
    return ""


def _save_reply_cache(chat_id: str, last_ts: int, text: str) -> None:
    st = _read_state()
    cache = st.setdefault("reply_cache", {})
    cache[chat_id] = {"last_ts": int(last_ts or 0), "text": text}
    if len(cache) > 200:
        for k in list(cache)[:len(cache) - 200]:
            cache.pop(k, None)
    _write_state(st)


def _clear_reply_cache(chat_id: str) -> None:
    st = _read_state()
    cache = st.get("reply_cache") or {}
    if chat_id in cache:
        cache.pop(chat_id, None)
        _write_state(st)


def _mark_failed(chat_id: str, chat_name: str, last_ts: int, error: str) -> None:
    """放弃的回复留痕到 reply_handled.json 的 failed 列表（日志之外可查）。"""
    st = _read_state()
    fails = list(st.get("failed") or [])
    fails.append({"chat_id": chat_id, "chat_name": chat_name,
                  "last_ts": int(last_ts or 0), "error": str(error)[:300],
                  "at": time.strftime("%Y-%m-%d %H:%M:%S")})
    st["failed"] = fails[-100:]
    _write_state(st)


def _retry_info(chat_id: str) -> dict:
    st = _read_state()
    return dict((st.get("retry") or {}).get(chat_id) or {})


def _bump_retry(chat_id: str) -> int:
    """失败 +1，并记下次可重试时间。返回累计失败次数。"""
    st = _read_state()
    retry = st.setdefault("retry", {})
    info = dict(retry.get(chat_id) or {})
    n = int(info.get("n") or 0) + 1
    info["n"] = n
    info["next_at"] = int(time.time()) + RETRY_DELAY_SEC
    retry[chat_id] = info
    _write_state(st)
    return n


def _clear_retry(chat_id: str) -> None:
    st = _read_state()
    retry = st.get("retry") or {}
    if chat_id in retry:
        retry.pop(chat_id, None)
        _write_state(st)


def _retry_blocked(chat_id: str) -> bool:
    info = _retry_info(chat_id)
    return int(info.get("next_at") or 0) > int(time.time())


AT_SEEN_MAX = 50            # @ 去重表上限（超了删最旧的）


def _at_seen() -> dict:
    """已处理过的 @ 消息表：``{at_key: {chat, time, text, handled_at}}``。"""
    st = _read_state()
    return dict(st.get("at_seen") or {})


def _add_at_seen(keys: list, chat_name: str, by_key: dict = None) -> None:
    """把「判定过的 @」写进表。

    用户定的规则是**判定完就写**：不管最后回没回、发没发成功，只要这条 @
    参与过一次判定就不再算「新 @」。否则它在下一次判定里又会被当必回，
    而那时我方回复可能还没落库（~12 秒），就会连环回复。
    """
    if not keys:
        return
    st = _read_state()
    seen = st.setdefault("at_seen", {})
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for k in keys:
        if k in seen:
            continue
        meta = (by_key or {}).get(k) or {}
        seen[k] = {
            "chat": chat_name,
            "time": meta.get("time") or "",
            "text": str(meta.get("text") or "")[:40],
            "handled_at": now,
        }
    if len(seen) > AT_SEEN_MAX:
        old = sorted(seen, key=lambda x: seen[x].get("handled_at") or "")
        for k in old[:len(seen) - AT_SEEN_MAX]:
            seen.pop(k, None)
    _write_state(st)


def _last_reply_at(chat_id: str) -> int:
    """这个会话上次「发送成功」的时间戳（用于群聊冷却）。"""
    st = _read_state()
    return int((st.get("last_reply_at") or {}).get(chat_id) or 0)


def _set_reply_at(chat_id: str) -> None:
    st = _read_state()
    st.setdefault("last_reply_at", {})[chat_id] = int(time.time())
    if len(st["last_reply_at"]) > 500:
        for k in list(st["last_reply_at"])[:100]:
            st["last_reply_at"].pop(k, None)
    _write_state(st)


def _mark_handled(chat_id: str, last_ts: int) -> None:
    if not last_ts:
        return
    st = _read_state()
    st.setdefault("last_replied", {})[chat_id] = int(last_ts)
    _write_state(st)


_NAME_CACHE = {}          # {chat_id: 显示名}，一个会话一辈子查一次


def _resolve_chat_name(chat_id: str, chat_name: str) -> str:
    """名字退化成 ``chat_id`` / ``xxx@chatroom`` / ``wxid_xxx`` 时补解析一次。

    monitor 写 pending 时用的是**当时**的名字映射：新拉进的群 / 新加的好友
    在映射里还没有，就会写成 chatroom id 或 wxid。之后映射重建了也不会回溯
    改写已经入列的那条 —— 所以只能在消费侧（这里）补一次。
    """
    if chat_name and chat_name != chat_id             and not chat_name.endswith("@chatroom")             and not chat_name.startswith("wxid_"):
        return chat_name
    if chat_id in _NAME_CACHE:
        return _NAME_CACHE[chat_id] or chat_name
    try:
        from code.atom import wx_contact
        r = wx_source.resolve_default()
        if r["ok"]:
            real = wx_contact.resolve_name(r["data"]["decrypted_dir"], chat_id)
            if real and real != chat_id:
                _NAME_CACHE[chat_id] = real
                log.info("补解析会话名: %s -> %s", chat_id, real)
                return real
    except Exception:
        log.warning("补解析会话名失败: %s", chat_id)
    _NAME_CACHE[chat_id] = ""      # 查不到也记住，别每轮都查
    return chat_name


def _recent_messages(chat_id: str, limit: int = CONTEXT_LIMIT) -> list:
    """取会话最近 N 条消息（时间升序）。

    必须传 ``wxid``（本人账号）：引擎只有在拿到 own_wxid 时才用 Name2Id 权威判定
    ``side``，否则退回 ``is_sender = (origin_source == 1)`` 的兜底 —— 那个兜底在
    「本机发出的消息」上会把对方消息也标成我方（Dobadoo 这种没发过消息的新账号
    100% 踩中），导致 reply 判成「最后一句是我」而永远不回。
    """
    r = wx_source.resolve_default()
    if not r["ok"]:
        return []
    d = r["data"]["decrypted_dir"]
    own = None
    try:
        from code.atom import wx_contact
        own = wx_contact.infer_own_wxid(d)
    except Exception:
        log.warning("推断本人 wxid 失败，side 判定可能退化为 origin_source")
    try:
        data = wx_message.load_chat_messages(d, chat_id, desc=True, limit=limit,
                                             wxid=own, resolve_media=False)
        msgs = data.get("messages") or []
        msgs.reverse()
        return msgs
    except Exception as e:
        log.warning("取上下文失败 %s: %s", chat_id, e)
        return []


def _mark_done_verified(chat_id: str, last_ts: int = 0) -> None:
    """mark_done + 回读校验。

    monitor 主循环曾经用旧快照把 replying 写回去（复活），那条会话就再也
    进不了 pending。现在 monitor 已经不写 replying 了，这里再兜一层：
    清完回读，如果还在就再清一次并告警（能暴露残留频率）。
    """
    mark_done(chat_id, last_ts=last_ts)
    try:
        from code.common.paths import data_dir
        from code.func.f_monitor import _load_state
        p = os.path.join(data_dir(), "reply_state.json")
        if chat_id in (_load_state(p).get("replying") or {}):
            log.warning("replying 被覆盖，重试清理 %s", chat_id)
            mark_done(chat_id, last_ts=last_ts)
    except Exception:
        log.exception("mark_done 校验失败 %s", chat_id)


def _match_preset_command(is_group: bool, messages: list, rules: dict):
    """最后一条消息是不是「控制指令」（改这个会话的回复频率）。"""
    cfg = rules.get("preset_control") or {}
    if not cfg.get("enabled", True):
        return None
    last = messages[-1] if messages else None
    if not last:
        return None
    self_name = rules.get("self_name") or ""
    return preset_control.detect(
        messages, "", is_group, self_name, cfg,
        at_me=rules_mod._at_me(last, self_name),
        mentioned=rules_mod._mentions_me(last, self_name))


def _apply_preset(chat_name: str, cmd: dict) -> None:
    """把档位写进 reply_overrides（面板/回复模块下一轮就读到）。"""
    from code.common.config import load_reply_config, save_reply_config
    cfg = load_reply_config()
    ov = dict(cfg.get("reply_overrides") or {})
    ov[chat_name] = dict(cmd["values"])
    save_reply_config({"reply_overrides": ov})


def _msg_clock(m: dict) -> str:
    """消息的 HH:MM，**只认 ``time`` 字段**（引擎给的 "2026-11-29 19:31:00"）。

    不用 ``timestamp`` 整数：那是排序/去重用的，拿来当展示时间是另一套
    来源，两套并存迟早对不上。缺 time 就不显示前缀。
    """
    t = str((m or {}).get("time") or "")
    return t[11:16] if len(t) >= 16 else ""


def _build_prompt(chat_name: str, is_group: bool, messages: list,
                  has_at: bool = False) -> str:
    """只负责转发：原始对话 + 一句「微信那边来消息」，不写提示词。

    判断/语气交给 salingo 自己（它的 AGENTS.md 里有）。
    """
    head = (f"你的微信来消息了：{chat_name}" +
            ("（群聊）" if is_group else "（私聊）"))
    # 带上时间：之前只给「谁：内容」，salingo 全靠猜，说时间不准。
    # 每条前加 [HH:MM]（来自消息的 time 字段），头部再给一次「现在」。
    lines = [head, f"现在 {time.strftime('%H:%M')}"]
    # 被 @ 时不问（必回）；没被 @ 时提醒它「看看要不要回复」。
    # 但**不再指定 [不回复了] 那种占位标记**——要不要发由 reply 侧的
    # judge 模型看它自己写了什么来判（llm.should_send）。
    if not has_at:
        lines.append("看看要不要回复")
    lines.append("")
    for m in messages[-CONTEXT_LIMIT:]:
        who = "我" if m.get("side") == "me" else (m.get("sender") or chat_name)
        text = (m.get("text") or "").replace("\n", " ")
        hhmm = _msg_clock(m)
        prefix = f"[{hhmm}] " if hhmm else ""
        lines.append(f"{prefix}{who}：{text}")
    return "\n".join(lines)


def _context(chat_name: str, is_group: bool, messages: list) -> dict:
    return {
        "chat_name": chat_name,
        "is_group": bool(is_group),
        "recent": [
            {"who": "我" if m.get("side") == "me" else (m.get("sender") or chat_name),
             "text": m.get("text") or "",
             "time": m.get("time") or _msg_clock(m)}
            for m in messages[-CONTEXT_LIMIT:]
        ],
    }


def _force_clear_replying() -> int:
    """把 state 里所有 replying 清掉（不推进 done，下一轮会重新进 pending）。

    用途：「本轮处理卡死」的兜底。client.ask 或微信窗口操作万一无限阻塞，
    主循环靠 join 超时放弃这一轮，这里把状态复位，保证下一轮还能继续干活。
    """
    from code.common.paths import data_dir
    from code.func import f_monitor as fm
    try:
        sp = os.path.join(data_dir(), "reply_state.json")
        state = fm._load_state(sp)
        n = len(state.get("replying") or {})
        if n:
            log.warning("强制清空 %d 个 replying（上一轮处理卡死）", n)
            state["replying"] = {}
            fm._save_state(sp, state)
        return n
    except Exception:
        log.exception("清理 replying 失败")
        return 0


def reply_loop(interval: float = 0.2,
               stop_event=None,
               **kwargs) -> dict:
    """常驻回复循环：每 ``interval`` 秒跑一次 :func:`reply_once`。

    Args:
        interval: 轮询间隔（秒，支持小数），默认 0.2
        stop_event: ``threading.Event``，set 后退出
        **kwargs: 透传给 reply_once（dry_run / rules_path / timeout_ms / max_chats）

    Returns:
        ``{"ok": True, "rounds": n, "handled": [...], "skipped": [...]}``
    """
    rounds = 0
    all_handled, all_skipped = [], []
    log.info("回复循环启动 interval=%ss（单轮上限 ≥%ss，按待回复会话数动态上调）",
             interval, MAX_HANDLE_SECONDS)
    while True:
        if stop_event is not None and stop_event.is_set():
            break
        # 每轮放进线程跑，主线程 join 超时 —— 这样 client.ask / 微信窗口
        # 万一无限阻塞，整个服务也不会永远停在那一轮（之前卡过 40 分钟）。
        box = {}

        def _one_round(box=box):
            try:
                box["r"] = reply_once(**kwargs)
            except Exception as e:
                box["err"] = e

        # 超时预算按本轮会话数动态算：一轮里每个会话最长
        # 「等 AI(timeout_ms) + 发送」约 (timeout+60) 秒，串行处理几个就要几倍。
        # 固定 180 秒在多会话时会误杀（3 个会话 × 90 秒就已经超了）。
        _budget = MAX_HANDLE_SECONDS
        try:
            from code.func.f_monitor import list_pending
            _n = max(1, len(list_pending()))
            _per = int(kwargs.get("timeout_ms") or client.DEFAULT_TIMEOUT_MS) / 1000 + 60
            _budget = max(MAX_HANDLE_SECONDS, int(_n * _per))
        except Exception:
            pass

        th = threading.Thread(target=_one_round, daemon=True)
        th.start()
        th.join(_budget)
        if th.is_alive():
            log.warning("本轮处理超过 %ss 未结束，放弃这一轮（线程留在后台）", _budget)
            _force_clear_replying()
            rounds += 1
        else:
            if "err" in box:
                log.exception("回复循环异常", exc_info=box["err"])
            else:
                r = box.get("r") or {}
                rounds += 1
                all_handled.extend(r.get("handled") or [])
                all_skipped.extend(r.get("skipped") or [])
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
               timeout_ms: int = None,
               max_chats: int = None) -> dict:
    """跑一轮回复。

    Args:
        dry_run: True 时只生成回复、不发送（打印出来）
        rules_path: 规则文件
        peer_addr: salingo 地址（默认 client.SALINGO_ADDR）
        timeout_ms: 等 salingo 的超时；None = 读配置 reply_timeout_seconds（默认 90 秒）
        max_chats: 本轮最多处理几个会话（防一次处理太多）

    Returns:
        ``{"ok": bool, "handled": [...], "skipped": [...]}``
    """
    rules = rules_mod.load_rules(rules_path)
    if not timeout_ms:
        timeout_ms = int(rules.get("reply_timeout_seconds") or 90) * 1000
    pending = list_pending()
    if not pending:
        # 静默返回：0.2 秒一轮，这里打日志会刷屏。
        # 想看为什么空，看 monitor 那行「第 N 轮：… pending=x replying=y」。
        return {"ok": True, "message": "没有待回复会话",
                "handled": [], "skipped": []}

    # 每轮只处理一个：回复是串行的（同一个微信窗口、同一套点位），
    # 一次拿多个会在 settle 期间让 replying 堆叠成两个。
    # 下一轮 list_pending 看到 replying 非空就会返回空，天然串行。
    max_chats = max(1, int(max_chats or 1))
    pending = pending[:max_chats]

    handled, skipped = [], []
    _t0 = time.time()
    log.info("本轮待回复 %d 个会话", len(pending))

    for item in pending:
        chat_id = item.get("chat_id") or ""
        chat_name = _resolve_chat_name(chat_id, item.get("chat_name") or chat_id)
        is_group = chat_id.endswith("@chatroom")

        last_ts = int(item.get("last_ts") or 0)
        if _retry_blocked(chat_id):
            # 上次发送失败，还没到重试时间 —— 静默等（不打日志，避免每秒刷屏）
            continue

        # **关键词只是候选，不在这里改档位**。
        # 真正决定要不要切的是第 10 步：把小猫自己应的话喂给 judge 模型。
        # 这里只做三件事：记候选、跳过冷却、跳过概率（see decide 的
        # skip_probability）——否则「安静点」这条指令会被 10% 概率或冷却吞掉，
        # 根本走不到 AI，也就没有「小猫的话」可判。
        messages = _recent_messages(chat_id)
        _candidate = None
        if messages:
            _candidate = _match_preset_command(is_group, messages, rules)
            if _candidate:
                log.info("关键词命中 %s：%s「%s」→ 候选「%s」"
                         "（跳过冷却/概率，等小猫应答再决定）",
                         chat_name, _candidate["sender"], _candidate["text"],
                         _candidate["label"])

        if _already_handled(chat_id, last_ts):
            # 处理过也要把它取走：monitor 在时间窗口内会持续把这条消息写回
            # pending，不清理就会每轮空转（日志刷屏、pending 永不消失）。
            mark_replying(chat_id)
            _mark_done_verified(chat_id, last_ts=last_ts)
            skipped.append({"chat_id": chat_id, "chat_name": chat_name,
                            "reason": "这条消息已经处理过"})
            log.info("跳过 %s：这条消息已经处理过", chat_name)
            continue

        if not messages:
            # 拿不到上下文（消息还没落库）——同样要取走，等下一轮新消息再进
            mark_replying(chat_id)
            _mark_done_verified(chat_id, last_ts=last_ts)
            skipped.append({"chat_id": chat_id, "chat_name": chat_name,
                            "reason": "取不到上下文"})
            log.info("跳过 %s：取不到上下文", chat_name)
            continue

        # 冷却：来自「默认 + 本会话覆盖」，0 = 不冷却（私聊默认 0）
        # 放在控制指令之后 —— 指令已经执行完了，这里只决定「这条消息回不回」。
        _cd = 0 if _candidate else int(
            rules_mod.reply_params(rules, chat_id, chat_name,
                                   is_group)["cooldown_seconds"])
        if _cd:
            _last = _last_reply_at(chat_id)
            if _last and time.time() - _last < _cd:
                mark_replying(chat_id)
                _mark_done_verified(chat_id, last_ts=last_ts)
                skipped.append({"chat_id": chat_id, "chat_name": chat_name,
                                "reason": f"冷却中（{_cd}s）"})
                log.info("跳过 %s：冷却中（%ds 内刚回过）", chat_name, _cd)
                continue

        _at_all = rules_mod.find_at_messages(messages, rules.get("self_name") or "")
        _at_by_key = {rules_mod.at_key(chat_id, m): m for m in _at_all}
        decision = rules_mod.decide(chat_id, chat_name, is_group, messages,
                                    rules=rules, at_seen=_at_seen(),
                                    skip_probability=bool(_candidate))
        # 判定完就把「本次看到的新 @」写进表（用户要求：不管回没回都记）
        _add_at_seen(decision.get("at_new") or [], chat_name, _at_by_key)
        if not decision["reply"]:
            # 跳过也要「取走」（mark_replying -> mark_done），否则群聊概率会
            # 每轮重抽、日志刷屏。下一轮有新消息时会重新进入 pending。
            mark_replying(chat_id)
            _mark_done_verified(chat_id, last_ts=last_ts)
            _mark_handled(chat_id, last_ts)
            log.info("跳过 %s：%s", chat_name, decision["reason"])
            skipped.append({"chat_id": chat_id, "chat_name": chat_name,
                            "reason": decision["reason"],
                            "log_only": decision["log_only"]})
            continue

        log.info("判定 %s：%s", chat_name, decision["reason"])

        # 标记回复中（避免下一轮重复处理）
        mark_replying(chat_id)
        sent_ok = False
        skip_by_model = False
        ai_gave_up = False
        # judge 模型配置 + 对方最后说的那句话（后面 should_send /
        # confirm_preset 都要用，提前算好，避免两条分支各写一遍）
        _llm_cfg = (rules.get("preset_control") or {}).get("llm") or {}
        _user_text = ""
        for _m in reversed(messages):
            if str(_m.get("side") or "") != "me":
                _user_text = str(_m.get("text") or "")
                break
        try:
            # 上次生成过、只是没发出去 → 直接复用，不再问 AI
            reply_text = _cached_reply(chat_id, last_ts)
            if reply_text:
                log.info("复用上次生成的回复 %s（%d 字，不再问 AI）",
                         chat_name, len(reply_text))
            else:
                prompt = _build_prompt(chat_name, is_group, messages,
                                       has_at=bool(_at_all))
                ctx = _context(chat_name, is_group, messages)
                log.info("问 %s：%s", client._peer_name(peer_addr), chat_name)
                ans = client.ask(prompt, context=ctx, addr=peer_addr,
                                 timeout_ms=timeout_ms)
                if not ans["ok"]:
                    # AI 没回（超时/不可用）：**什么都不发，直接退出**。
                    # 用户明确不要「我这会儿有点卡」这种兜底话术——那像机器人，
                    # 而且真人本来也经常不回消息。
                    log.warning("%s 没回 %s：%s", client._peer_name(peer_addr),
                                chat_name, ans.get("status") or ans.get("error"))
                    # 超时就当这一轮结束：不重试（重试 = 再等 90 秒，用户已经
                    # 等了这么久，再来一次只会让他更懵）、不兜底、不推进任何东西。
                    ai_gave_up = True
                    handled.append({"chat_id": chat_id, "chat_name": chat_name,
                                    "ok": False, "status": ans.get("status"),
                                    "error": ans.get("error")})
                    continue

                reply_text = (ans.get("text") or "").strip()
                if not reply_text:
                    handled.append({"chat_id": chat_id, "chat_name": chat_name,
                                    "ok": False, "status": "empty_reply",
                                    "error": f"{client._peer_name(peer_addr)} 回了空内容"})
                    continue
                # 要不要发：交给 judge 模型看「对方说的 + 它准备回的」。
                # 不再用「[不回复了]」占位标记（太固化），也不再靠关键词。
                # 模型挂了 → should_send 返回 True，宁可发也不吞消息。
                # 给 judge 的上下文：整段对话（10 条）——
                # 「互道再见又来回说」这种循环只能从语境看出来，看一句话判不了
                _ctx = chr(10).join(
                    f"{'我' if m.get('side') == 'me' else (m.get('sender') or chat_name)}"
                    f"：{m.get('text') or ''}"
                    for m in messages[-10:])
                _send_ok_by_judge = llm_mod.should_send(
                    reply_text, chat_name, is_group, _llm_cfg,
                    context_text=_ctx)
                if not _send_ok_by_judge:
                    skip_by_model = True
                    log.info("judge 判这条不该发 %s：%r", chat_name,
                             reply_text[:30])
                    # 必须 continue —— 不 continue 就会照常走到 send_text_to，
                    # 那 judge 的判断等于没生效（[不回复了] 就是这么被发出去的）。
                    # continue 会进 finally 的 elif skip_by_model 分支做 mark_done。
                    continue
                _save_reply_cache(chat_id, last_ts, reply_text)

            if dry_run:
                sent_ok = True          # dry-run 不算失败，别进重试
                log.info("[dry-run] 回复 %s：%s", chat_name, reply_text)
                handled.append({"chat_id": chat_id, "chat_name": chat_name,
                                "ok": True, "dry_run": True,
                                "reply": reply_text})
                continue

            # ⑩ 第 10 步：关键词命中只是**触发条件**。真正切哪一档由模型
            #    看【对话 + 猫自己的回复】判出来——不是关键词先定好再确认。
            #    猫说「好，我闭嘴」→ mute；说「你想得美」→ 不调。
            if _candidate:
                _convo = chr(10).join(
                    f"{'我' if m.get('side') == 'me' else (m.get('sender') or chat_name)}"
                    f"：{m.get('text') or ''}"
                    for m in messages[-CONTEXT_LIMIT:])
                _pick = llm_mod.decide_preset(_convo, reply_text, _llm_cfg)
                if _pick:
                    try:
                        _vals = presets_mod.values_for(
                            "group" if is_group else "dm", _pick)
                        _apply_preset(chat_name, {"values": _vals,
                                                  "label": _pick})
                        log.info("第 10 步判为「%s」→ %s 档位改为 %s",
                                 _pick, chat_name, _vals)
                    except Exception:
                        log.exception("改档位失败 %s", chat_name)
                else:
                    log.info("第 10 步判为不调整（猫回：%r）→ %s 档位不变",
                             reply_text[:24], chat_name)

            sent = send_text_to(chat_name, reply_text)
            sent_ok = bool(sent["ok"])
            handled.append({"chat_id": chat_id, "chat_name": chat_name,
                            "ok": sent_ok, "code": sent["code"],
                            "reply": reply_text,
                            "message": sent["message"]})
            log.info("已回复 %s：%s（%d 字）", chat_name,
                     "成功" if sent["ok"] else sent["message"],
                     len(reply_text or ""))
        except Exception as e:
            log.exception("回复 %s 异常", chat_name)
            handled.append({"chat_id": chat_id, "chat_name": chat_name,
                            "ok": False, "status": "exception",
                            "error": f"{type(e).__name__}: {e}"})
        finally:
            if ai_gave_up:
                # AI 没回：这条消息算处理过了（推进 done + handled），
                # 不重试、不发任何话术。下一轮不会重复问 AI。
                _mark_done_verified(chat_id, last_ts=last_ts)
                _mark_handled(chat_id, last_ts)
                _clear_retry(chat_id)
                _clear_reply_cache(chat_id)
            elif skip_by_model:
                # 模型判断不用回：这是「处理完成」，不是「发送失败」。
                # 必须在这里清 replying / 记 done，否则：
                #   1) finally 会当成失败去 _bump_retry（重试 3 次后记 failed）
                #   2) replying 没人清，list_pending 会一直返回空（等 600s TTL）
                _mark_done_verified(chat_id, last_ts=last_ts)
                _mark_handled(chat_id, last_ts)
                _clear_retry(chat_id)
                _clear_reply_cache(chat_id)
            elif sent_ok:
                # 只有真发出去才推进 done / 记 handled —— 否则这条消息会被
                # _already_handled 永久跳过（发送失败也推进 = 静默丢消息）。
                _mark_handled(chat_id, last_ts)
                _clear_retry(chat_id)
                _clear_reply_cache(chat_id)
                _set_reply_at(chat_id)
                # 发完立刻释放 replying：重复回复靠 _mark_handled(last_ts) 兜，
                # 不靠「保持 replying N 秒」这种时间窗。
                _mark_done_verified(chat_id, last_ts=last_ts)
            else:
                n = _bump_retry(chat_id)
                if n >= MAX_SEND_RETRIES:
                    # 连续失败到达上限：放弃重试，但要留痕（日志 + failed 列表）
                    _mark_failed(chat_id, chat_name, last_ts, "连续发送失败")
                    log.warning("放弃 %s：连续 %d 次发送失败，这条消息不再重试"
                                "（已记入 reply_handled.json 的 failed）", chat_name, n)
                    _mark_handled(chat_id, last_ts)
                    _mark_done_verified(chat_id, last_ts=last_ts)
                    _clear_reply_cache(chat_id)
                    _clear_retry(chat_id)
                else:
                    log.warning("发送失败 %s（第 %d/%d 次），%d 秒后重试",
                                chat_name, n, MAX_SEND_RETRIES, RETRY_DELAY_SEC)
                    # 不推进 done：只把 replying 清掉，下一轮还会进待回复
                    _mark_done_verified(chat_id)
            time.sleep(0.2)

    if handled or skipped:
        log.info("本轮结束：回复 %d，跳过 %d，耗时 %.1fs",
                 len(handled), len(skipped), time.time() - _t0)
    return {"ok": True,
            "message": f"处理 {len(handled)} 个，跳过 {len(skipped)} 个",
            "handled": handled, "skipped": skipped}
