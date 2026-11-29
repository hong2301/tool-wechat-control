# -*- coding: utf-8 -*-
"""规则引擎：判断一条待回复会话「该不该自动回」。

规则全部来自 ``rules.json``（可改，不硬编码）。判断顺序（命中即返回）：

1. 开关关闭 / 会话在拉黑列表
2. 会话名命中 ``skip_keywords``（公众号 / 系统通知 / 文件传输助手…）
3. 群聊：``groups.enabled=false`` 一律跳过；``require_at`` 时要求最近消息 @我
4. 最后一句是自己发的（``reply_if_last_is_me=false`` 时跳过）
5. 消息太旧（``max_age_minutes``）
6. 该会话每小时回复次数超限（``max_replies_per_hour``）
7. 敏感内容（命中关键词 → ``log_only`` 只记录）

    decide(chat_id, chat_name, is_group, messages, state, rules)
        → {"reply": bool, "reason": str, "log_only": bool}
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


def _mentions_me(msg: dict, self_name: str) -> bool:
    """文本里出现自己的名字就算（@salingo / 直接 salingo / @Salingo 都行）。

    大小写不敏感：微信 @ 出来的显示名常是首字母大写（``@Salingo``），而配置里
    多半写小写，精确比较会漏掉。另注意微信 @ 后跟的是 U+2005（四分之一空格），
    不影响「包含」判断。
    """
    text = str((msg or {}).get("text") or "").casefold()
    name = str(self_name or "").strip().casefold()
    return bool(name) and (name in text)


def _mentioned_recently(messages: list, self_name: str) -> bool:
    """最近这串「还没被我回复的」消息里，有没有人 @ 我 / 提到我。

    只看最后一条会漏：群里 @ 完经常有人插话，最后一条就不是 @ 了。
    所以从后往前扫，遇到我方消息就停（那之前的已经处理过）。
    """
    for m in reversed(messages or []):
        if (m or {}).get("side") == "me":
            break
        if _mentions_me(m, self_name):
            return True
    return False


def decide(chat_id: str, chat_name: str, is_group: bool,
           messages: list, state: dict = None, rules: dict = None) -> dict:
    """判断该不该回。

    Args:
        messages: 该会话最近的消息（时间升序，含 side/text/sender/timestamp）
        state: ``{"last_reply_ts": ..., "replies_last_hour": [...]}``（可选）
        rules: 规则 dict；省略时读 rules.json
    """
    rules = rules if rules is not None else load_rules()
    state = state or {}
    self_name = rules.get("self_name") or "salingo"

    def _no(reason: str, log_only: bool = False):
        return {"reply": False, "reason": reason, "log_only": log_only}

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

    # 白名单：私聊列 dm、群聊列 groups（chat_id 或显示名匹配）
    if is_group:
        groups = rules.get("groups") or []
        if not groups or not _in_list(chat_id, name, groups):
            return _no("群聊不在白名单")
        if rules.get("reply_when_mentioned", True) and                 _mentioned_recently(messages, self_name):
            pass                      # 提到我 → 必回
        else:
            prob = float(rules.get("group_reply_probability", 0) or 0)
            if prob <= 0 or random.random() >= prob:
                return _no(f"群聊概率未命中（{prob:.0%}）")
    else:
        dm = rules.get("dm") or []
        if not dm or not _in_list(chat_id, name, dm):
            return _no("私聊不在白名单")

    # 最后一句是不是自己
    if _is_self(last, self_name) and not rules.get("reply_if_last_is_me", False):
        return _no("最后一句是自己发的")

    # 太旧
    max_age = int(rules.get("max_age_minutes") or 10) * 60
    ts = int(last.get("timestamp") or 0)
    if ts and time.time() - ts > max_age:
        return _no(f"消息已超过 {max_age // 60} 分钟")

    # 频率限制
    limit = int(rules.get("max_replies_per_hour") or 0)
    if limit > 0:
        recent = [t for t in (state.get("replies_last_hour") or [])
                  if time.time() - int(t) < 3600]
        if len(recent) >= limit:
            return _no(f"该会话一小时已回 {len(recent)} 次（上限 {limit}）")

    # 敏感内容
    sens = rules.get("sensitive") or {}
    if sens.get("enabled", True) and sens.get("action", "log_only") == "log_only":
        # 同样要看整段未回复的消息：转账/红包常常夹在中间，只看最后一条会漏
        for m in reversed(messages or []):
            if (m or {}).get("side") == "me":
                break
            text = str((m or {}).get("text") or "")
            for kw in sens.get("keywords") or []:
                if kw and kw in text:
                    return _no(f"敏感内容命中「{kw}」（只记录不自动回）",
                               log_only=True)

    return {"reply": True, "reason": "通过全部规则", "log_only": False}
