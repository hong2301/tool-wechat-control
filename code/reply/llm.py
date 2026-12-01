# -*- coding: utf-8 -*-
"""两个便宜的语义判断，用同一套火山方舟接口。

分工（用户 2026-12-01 定）：

1. ``should_send`` —— **这条回复该不该发出去**
   替代原来的「[不回复了] 关键词判定」。不再让模型输出占位标记，
   而是把草稿交给评判模型，**连着对方说了什么一起看**：
   同一句「好，我闭嘴」，对着「你给我闭嘴」该发，对着「晚安」就多余。

2. ``confirm_preset`` —— **小猫这句回复是不是在答应切档位**
   关键词命中只是「候选」，真正决定要不要改的是小猫自己怎么应的。
   它说「好，我闭嘴」→ 改；说「你想得美」→ 不改。

两个都是 yes/no，``max_tokens: 8`` + ``thinking: disabled``，0.4~2 秒。
模型挂了时默认值不同：
  should_send     → True（宁可发，别把话吞掉）
  confirm_preset  → False（判不出来就别改配置）
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Optional

from ..common.logs import get_logger

log = get_logger(__name__)

_warned_missing = False

_SEND_SYSTEM = (
    "你是一个微信聊天机器人的审稿人。会给你【对方说的】和【机器人准备回的】。\n\n"
    "判断这条回复该不该发出去。以下情况不该发：\n"
    "  - 只是无意义的收尾（「晚安」「哈哈」「嗯嗯」这种把话聊死的）\n"
    "  - 对方明显不需要回答（通知类、话题已经结束）\n"
    "  - 内容为空、只有标点、或者只是占位符（比如「[不回复了]」）\n"
    "  - 明显答非所问、或者会让人尴尬\n\n"
    "必须结合【对方说的】来判断。同一句「好，我闭嘴」：\n"
    "  对方说「你给我闭嘴」→ 该发（这是应答）\n"
    "  对方说「晚安」      → 不该发（多余）\n\n"
    "其它情况都该发。宁可发，也别把正常回复吞掉。\n"
    "只输出 yes（发）或 no（不发），不要解释。"
)

_PRESET_SYSTEM = (
    "用户在微信上让一个聊天机器人调整自己说话的频率，机器人回了一句话。\n\n"
    "判断这句回复是不是在答应或宣告它接下来要改变说话多少。\n"
    "  答应要安静、少说、闭嘴 → yes\n"
    "  拒绝、开玩笑、答非所问、不接这个话 → no\n"
    "只输出 yes 或 no，不要解释。"
)

# 明显是占位标记，直接不发，不劳烦模型
_PLACEHOLDERS = {"[不回复了]", "[SKIP]", "（不回复了）", "（SKIP）",
                 "不回复了", "SKIP"}


def _post(url: str, payload: dict, headers: dict, timeout: float) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _ask_yes_no(system: str, user: str, cfg: dict) -> Optional[bool]:
    """一次 yes/no 判定。没配 / 异常 / 答案看不懂 → None。"""
    global _warned_missing
    cfg = cfg or {}
    if not cfg.get("enabled", True):
        return None
    key = str(cfg.get("api_key") or "").strip()
    base = str(cfg.get("api_base") or "").strip().rstrip("/")
    model = str(cfg.get("model") or "").strip()
    if not (key and base and model):
        if not _warned_missing:
            _warned_missing = True
            log.warning("judge 模型已开启但缺 api_key/model，退化为不判断"
                        "（不再重复提示）")
        return None

    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": str(user or "")[:600]},
        ],
        "max_tokens": 8,
        "temperature": 0,
        # 火山方舟：关掉思考链，只要最终答案（1 秒内返回）
        "thinking": {"type": "disabled"},
    }
    t0 = time.time()
    try:
        data = _post(base + "/chat/completions", body,
                     {"Content-Type": "application/json",
                      "Authorization": "Bearer " + key},
                     float(cfg.get("timeout") or 6))
        ans = str((data.get("choices") or [{}])[0]
                  .get("message", {}).get("content") or "").strip().lower()
        word = ans.strip(" .。!！")
        if word.startswith("yes") or word == "y":
            log.debug("judge yes（%.2fs）", time.time() - t0)
            return True
        if word.startswith("no") or word == "n":
            log.debug("judge no（%.2fs）", time.time() - t0)
            return False
        log.debug("judge 答案看不懂（%.2fs）：%r", time.time() - t0, ans)
        return None
    except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
        log.warning("judge 调用失败（%.2fs）：%s: %s",
                    time.time() - t0, type(e).__name__, e)
        return None


def should_send(reply_text: str, chat_name: str, is_group: bool,
                cfg: dict, user_text: str = "") -> bool:
    """这条回复该不该发出去。

    必须带上【对方说的】（``user_text``）：单看回复本身判不准。
    模型挂了 → True（宁可发，别吞消息）。
    """
    text = str(reply_text or "").strip()
    if not text:
        return False
    if text in _PLACEHOLDERS:
        return False
    where = f"群聊「{chat_name}」" if is_group else f"私聊「{chat_name}」"
    user = (f"（{where}）\n"
            f"对方说的：{str(user_text or '')[:200]}\n"
            f"机器人准备回的：{text}")
    verdict = _ask_yes_no(_SEND_SYSTEM, user, cfg)
    if verdict is None:
        return True
    return verdict


def confirm_preset(reply_text: str, preset_label: str, user_text: str,
                   cfg: dict) -> bool:
    """小猫这句回复是不是在答应切到 ``preset_label`` 这一档。

    失败 / 判不出来 → False（不改配置，宁可不动）。
    """
    user = (f"用户说的：{str(user_text or '')[:200]}\n"
            f"机器人回的：{str(reply_text or '')[:300]}\n"
            f"（想切到「{preset_label}」这一档）")
    verdict = _ask_yes_no(_PRESET_SYSTEM, user, cfg)
    return bool(verdict)
