# -*- coding: utf-8 -*-
"""规则引擎：判断一条待回复会话「该不该自动回」。

规则全部来自 ``rules.json``（可改，不硬编码）。判断顺序（命中即返回）：

1. 开关关闭 / 会话在拉黑列表
2. 会话名命中 ``skip_keywords``（公众号 / 系统通知 / 文件传输助手…）
3. 白名单（私聊 ``dm`` / 群聊 ``groups``）
4. 三档概率：私聊 提及/其他；群聊 @我/提及/其他
5. 最后一句是自己发的（``reply_if_last_is_me=false`` 时跳过）
6. 消息太旧（``max_age_minutes``）

    decide(chat_id, chat_name, is_group, messages, rules, at_seen)
        → {"reply": bool, "reason": str, "log_only": bool, "at_new": list}
"""

from __future__ import annotations

import json
import random
import time
from typing import Optional

from code.common.logs import get_logger

log = get_logger(__name__)

DEFAULT_RULES_PATH = None  # None = 同目录 rules.json


def rules_path() -> str:
    """规则文件：个人目录 ``~/.wechat_controller/reply.json``。"""
    from code.common.config import reply_config_path
    return DEFAULT_RULES_PATH or reply_config_path()


def load_rules(path: str = None) -> dict:
    """读规则：显式 path（测试用）> 个人配置 reply.json。"""
    if path:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError) as e:
            log.warning("读取规则失败 %s: %s", path, e)
            return {"enabled": False}
    from code.common.config import load_reply_config
    return load_reply_config()


def _last_msg(messages: list) -> Optional[dict]:
    return messages[-1] if messages else None


def _is_self(msg: dict, self_name: str) -> bool:
    """这条消息是不是我自己发的（与 f_monitor._is_self 保持一致）。"""
    if not msg:
        return False
    if msg.get("side") == "me":
        return True
    sender = str(msg.get("sender") or "").strip()
    if not self_name:
        return False
    return sender.casefold() == str(self_name).strip().casefold()


def _in_list(chat_id: str, name: str, items: list) -> bool:
    """白名单匹配：chat_id 精确；显示名允许包含关系（卷心菜 ↔ 卷心菜🥬）。"""
    for x in items or []:
        x = str(x or "").strip()
        if not x:
            continue
        if chat_id and x == chat_id:
            return True
        if name and (x == name or x in name or name in x):
            return True
    return False


def _at_me(msg: dict, self_name: str) -> bool:
    """是不是**真的 @ 我**（文本里有 ``@名字``）。

    微信 @ 出来的形式是 ``@Salingo ``（@+显示名+四分之一空格），
    所以判 ``"@name" in text`` 就够，大小写不敏感。
    """
    text = str((msg or {}).get("text") or "").casefold()
    name = str(self_name or "").strip().casefold()
    return bool(name) and (("@" + name) in text)


def _mentions_me(msg: dict, self_name: str) -> bool:
    """提到了我的名字，但**不是 @**（比如「夸 salingo 可以」）。

    @ 和「提到名字」是两档概率：@ 必回，只提到走 mention 档。
    """
    text = str((msg or {}).get("text") or "").casefold()
    name = str(self_name or "").strip().casefold()
    if not name:
        return False
    if ("@" + name) in text:          # 是 @，不算"只提到"
        return False
    return name in text


REPLY_KEYS = ("at", "mention", "other", "cooldown_seconds")


def reply_params(rules: dict, chat_id: str, chat_name: str,
                 is_group: bool) -> dict:
    """取这个会话最终生效的回复参数（两档：默认 + 覆盖）。

    优先级：``reply_overrides[chat_id]`` > ``reply_overrides[chat_name]``
            > ``reply_defaults["group"|"dm"]``（逐 key 继承，深合并一层）
    """
    defaults = (rules.get("reply_defaults") or {})
    base = dict(defaults.get("group" if is_group else "dm") or {})
    ov = (rules.get("reply_overrides") or {})
    patch = {}
    for key in (chat_id, chat_name):
        if key and isinstance(ov.get(key), dict):
            patch.update(ov[key])
    base.update(patch)

    fallback = {"at": 1.0, "mention": 1.0, "other": 1.0,
                "cooldown_seconds": 0}
    out = {}
    for k in REPLY_KEYS:
        v = base.get(k)
        if v is None:
            v = fallback[k]
        out[k] = float(v) if k != "cooldown_seconds" else int(v)
    return out


def _scan_tail(messages: list, pred) -> bool:
    """从后往前扫「还没被我回复的」消息，命中 pred 就 True。

    只看最后一条会漏：@ 完经常有人插话，最后一条就不是 @ 了。
    遇到我方消息就停（那之前的已经处理过）。
    """
    for m in reversed(messages or []):
        if (m or {}).get("side") == "me":
            break
        if pred(m):
            return True
    return False


def at_key(chat_id: str, msg: dict) -> str:
    """一条 @ 消息的唯一 id：``chat_id:ts:正文前20字``。

    只用 ts 不够（微信同秒多条不罕见），加上正文前缀才不撞。
    """
    ts = int((msg or {}).get("timestamp") or 0)
    text = str((msg or {}).get("text") or "")[:20]
    return f"{chat_id}:{ts}:{text}"


def find_at_messages(messages: list, self_name: str) -> list:
    """这批消息里**所有**「@ 我」的消息（含已处理过的，去重交给调用方）。"""
    out = []
    for m in messages or []:
        m = m or {}
        if m.get("side") == "me":
            continue
        if _at_me(m, self_name):
            out.append(m)
    return out


def _at_recently(messages: list, self_name: str) -> bool:
    return _scan_tail(messages, lambda m: _at_me(m, self_name))


def _named_anywhere(msg: dict, self_name: str) -> bool:
    """文本里出现我的名字就算，不区分有没有 ``@`` 前缀。

    私聊没有 @ 功能（用户确认），但「长按头像显示对方名字」等同于提到了
    对方名字，所以私聊里名字出现就按 mention 档处理，语义跟群里的 @ 一致。
    """
    text = str((msg or {}).get("text") or "").casefold()
    name = str(self_name or "").strip().casefold()
    return bool(name) and (name in text)


def _mentioned_recently(messages: list, self_name: str) -> bool:
    """群里：提到了我的名字但**不是 @**（@ 由 find_at_messages 单独处理）。"""
    return _scan_tail(messages, lambda m: _mentions_me(m, self_name))


def _named_recently(messages: list, self_name: str) -> bool:
    """私聊：只要名字出现就算（@ 与否都算）。"""
    return _scan_tail(messages, lambda m: _named_anywhere(m, self_name))


def in_whitelist(chat_id: str, chat_name: str, is_group: bool,
                 rules: dict) -> bool:
    """这个会话在不在白名单里（私聊看 dm，群聊看 groups）。

    给 reply_once 开头用：不在名单里的会话不查库、不检测关键词，
    直接丢掉——省一次 ~140ms 的消息查询。
    """
    items = rules.get("groups" if is_group else "dm") or []
    return bool(items) and _in_list(chat_id, str(chat_name or ""), items)


def decide(chat_id: str, chat_name: str, is_group: bool,
           messages: list, rules: dict = None,
           at_seen: dict = None, skip_probability: bool = False) -> dict:
    """判断该不该回。

    Args:
        messages: 该会话最近的消息（时间升序，含 side/text/sender/timestamp）
        rules: 规则 dict；省略时读 rules.json
        at_seen: 已处理过的 @ 去重表（``{key: {...}}``）
        skip_probability: 跳过三档概率（控制指令命中时用——那条消息必须
            送进 AI，让小猫自己决定答不答应）
    """
    rules = rules if rules is not None else load_rules()
    self_name = rules.get("self_name") or "salingo"

    at_new_keys: list = []
    hit_mode = ""

    def _no(reason: str, log_only: bool = False):
        return {"reply": False, "reason": reason, "log_only": log_only,
                "at_new": at_new_keys}

    if not rules.get("enabled", True):
        return _no("规则总开关关闭")

    if not messages:
        return _no("没有消息")

    # 拉黑
    if chat_id in (rules.get("skip_chat_ids") or []):
        return _no(f"会话在拉黑列表: {chat_id}")
    name = str(chat_name or "")
    for kw in rules.get("skip_keywords") or []:
        if kw and kw in name:
            return _no(f"会话名命中跳过关键词「{kw}」")

    last = _last_msg(messages)

    # 白名单**不在这里判**：monitor 写待回复列表前已经筛过，
    # 能进来的都是该回的。decide 只负责「这条该不该现在回」。
    if is_group:
        # 三档概率（at / mention / other）来自「默认 + 本会话覆盖」。
        # @ 要去重：同一条 @ 被处理过就不再算「新 @」，否则在我方回复落库前
        # （~12s）那段窗口里，每次来新闲聊都会重新扫到旧 @ → 连环必回。
        prm = reply_params(rules, chat_id, name, is_group)
        if skip_probability:
            prm = {"at": 1.0, "mention": 1.0, "other": 1.0,
                   "cooldown_seconds": prm["cooldown_seconds"]}
        at_all = find_at_messages(messages, self_name)
        at_new = [m for m in at_all if at_key(chat_id, m) not in (at_seen or {})]
        at_new_keys = [at_key(chat_id, m) for m in at_new]

        if at_new:
            prob = prm["at"]
            if prob <= 0 or random.random() >= prob:
                return _no(f"@ 我概率未命中（{prob:.0%}）")
            hit_mode = f"@ 我命中（{prob:.0%}，新 @ ×{len(at_new)}）"
        elif _mentioned_recently(messages, self_name):
            prob = prm["mention"]
            if prob <= 0 or random.random() >= prob:
                return _no(f"提到名字概率未命中（{prob:.0%}）")
            hit_mode = f"提到名字命中（{prob:.0%}）"
        else:
            prob = prm["other"]
            if prob <= 0 or random.random() >= prob:
                return _no(f"群聊概率未命中（{prob:.0%}）")
            hit_mode = f"群聊概率命中（{prob:.0%}）"
    else:
        # 私聊没有 @ 功能，但「提到我的名字」语义等同于群里的 @：
        # 长按头像看到的就是名字，所以名字出现走 mention 档（默认必回）。
        prm = reply_params(rules, chat_id, name, is_group)
        if skip_probability:
            prm = {"at": 1.0, "mention": 1.0, "other": 1.0,
                   "cooldown_seconds": prm["cooldown_seconds"]}
        if _named_recently(messages, self_name):
            prob = prm["mention"]
            if prob <= 0 or random.random() >= prob:
                return _no(f"私聊提及名字概率未命中（{prob:.0%}）")
            hit_mode = f"私聊提及名字命中（{prob:.0%}）"
        else:
            prob = prm["other"]
            if prob <= 0 or random.random() >= prob:
                return _no(f"私聊概率未命中（{prob:.0%}）")
            hit_mode = f"私聊概率命中（{prob:.0%}）"

    # 最后一句是不是自己
    if _is_self(last, self_name) and not rules.get("reply_if_last_is_me", False):
        return _no("最后一句是自己发的")

    # 太旧
    max_age = int(rules.get("max_age_minutes") or 10) * 60
    ts = int(last.get("timestamp") or 0)
    if ts and time.time() - ts > max_age:
        return _no(f"消息已超过 {max_age // 60} 分钟")

    # 没有敏感词这一层：危险动作靠白名单 + 频率上限 + 模型自己的边界兜，
    # 用关键词判会把正常对话也拦掉（群里聊「密码」不该不回）。
    if not is_group:
        reason = f"通过（{hit_mode}）" if hit_mode else "通过（私聊白名单）"
        at_new_keys = []
    else:
        reason = f"通过（{hit_mode}）" if hit_mode else "通过（群聊）"
    return {"reply": True, "reason": reason, "log_only": False,
            "at_new": at_new_keys}
