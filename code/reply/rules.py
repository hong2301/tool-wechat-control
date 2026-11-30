# -*- coding: utf-8 -*-
"""规则引擎：判断一条待回复会话「该不该自动回」。

规则全部来自 ``rules.json``（可改，不硬编码）。判断顺序（命中即返回）：

1. 开关关闭 / 会话在拉黑列表
2. 会话名命中 ``skip_keywords``（公众号 / 系统通知 / 文件传输助手…）
3. 群聊：``groups.enabled=false`` 一律跳过；``require_at`` 时要求最近消息 @我
4. 最后一句是自己发的（``reply_if_last_is_me=false`` 时跳过）
5. 消息太旧（``max_age_minutes``）
6. 该会话每小时回复次数超限（``max_replies_per_hour``）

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

    @ 和「提到名字」是两档概率：@ 必回，只提到走 mention_probability。
    """
    text = str((msg or {}).get("text") or "").casefold()
    name = str(self_name or "").strip().casefold()
    if not name:
        return False
    if ("@" + name) in text:          # 是 @，不算"只提到"
        return False
    return name in text


def _scan_tail(messages: list, pred, since_ts: int = 0) -> bool:
    """从后往前扫「还没处理过的」消息，命中 pred 就 True。

    两重边界：

    1. **``since_ts``：只扫比上次已处理消息更新的那些**。
       这是必须有的一层 —— 只看「我方消息」断点是不够的：我方回复落库要
       ~12 秒，这段时间里旧的 @ 会被反复扫到，表现成「同一群几十秒内连续回」。
    2. 遇到我方消息也停（正常情况下它比 since_ts 更早）。

    只看最后一条同样不行：@ 完经常有人插话，最后一条就不是 @ 了。
    """
    for m in reversed(messages or []):
        m = m or {}
        ts = int(m.get("timestamp") or 0)
        if since_ts and ts and ts <= since_ts:
            break                    # 这条及更早的都处理过了
        if m.get("side") == "me":
            break
        if pred(m):
            return True
    return False


def _at_recently(messages: list, self_name: str, since_ts: int = 0) -> bool:
    return _scan_tail(messages, lambda m: _at_me(m, self_name), since_ts)


def _mentioned_recently(messages: list, self_name: str, since_ts: int = 0) -> bool:
    return _scan_tail(messages, lambda m: _mentions_me(m, self_name), since_ts)


def decide(chat_id: str, chat_name: str, is_group: bool,
           messages: list, state: dict = None, rules: dict = None,
           since_ts: int = 0) -> dict:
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
        hit_mode = ""
        if rules.get("reply_when_mentioned", True) and \
                _at_recently(messages, self_name, since_ts):
            hit_mode = "@ 我，必回"
        elif _mentioned_recently(messages, self_name, since_ts):
            # 只提到名字（没 @）→ 走 mention_probability
            prob = float(rules.get("mention_probability", 0.3) or 0)
            if prob <= 0 or random.random() >= prob:
                return _no(f"提到名字概率未命中（{prob:.0%}）")
            hit_mode = f"提到名字命中（{prob:.0%}）"
        else:
            # 其他群消息 → 全局 group_reply_probability，可按群覆盖
            per_group = rules.get("group_probability") or {}
            raw = (per_group.get(name) or per_group.get(chat_id)
                   or rules.get("group_reply_probability", 0) or 0)
            prob = float(raw)
            if prob <= 0 or random.random() >= prob:
                return _no(f"群聊概率未命中（{prob:.0%}）")
            hit_mode = f"群聊概率命中（{prob:.0%}）"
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
    # 没有敏感词这一层：危险动作靠白名单 + 频率上限 + 模型自己的边界兜，
    # 用关键词判会把正常对话也拦掉（群里聊「密码」不该不回）。
    reason = "通过全部规则"
    if not is_group:
        reason = "通过（私聊白名单）"
    else:
        try:
            _hm = hit_mode            # noqa: F821  （群聊分支里赋值）
        except NameError:
            _hm = ""
        reason = f"通过（{_hm}）" if _hm else "通过（群聊）"
    return {"reply": True, "reason": reason, "log_only": False}
