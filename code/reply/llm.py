# -*- coding: utf-8 -*-
"""两个便宜的语义判断，用同一套火山方舟接口。

1. ``should_send`` —— **这条回复该不该发出去**
   看猫自己准备回的那句话 + 它看到的对话，判断它「是否愿意回复」。
   模型挂了 → True（宁可发，别把话吞掉）。

2. ``decide_preset`` —— **该切到哪一档**
   注意：这**不是** yes/no 确认。关键词只决定「要不要跑这一步」，
   档位是模型从【对话 + 猫自己的回复】里判出来的：
   它答应了「好，我闭嘴」→ mute；它说「你想得美」→ none。

两个都是小请求（``max_tokens: 8`` + ``thinking: disabled``），0.4~2 秒。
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
    "你是一个微信聊天机器人的审稿人。会给你【最近的对话】和【机器人准备回的一句】。\n\n"
    "判断这一句**该不该发出去**。\n\n"
    "**不该发**（只有这两种情况）：\n"
    "  1. 它自己明确表示「不需要回复 / 不发送了」（比如回复就是 [不回复了]，"
    "或说「你们聊，我不插嘴」）\n"
    "  2. 看**整段对话的语境**，话题已经结束 —— 继续回只会变成无意义的复读循环。"
    "典型：双方已经互道过「晚安 / 再见 / 拜拜」，或者同一个短词已经"
    "来回说了好几遍（「哈哈」「好的」「嗯嗯」），再说一遍就是重复。\n\n"
    "**该发**（其它情况都算）：\n"
    "  - 正常回应（「好」「行」「好，我闭嘴」「来了来了」「哈哈」）\n"
    "  - 回答问题、接话、开玩笑、发表看法\n\n"
    "宁可发，也别把正常回复吞掉。\n"
    "只输出 yes（发）或 no（不发），不要解释。"
)

_PRESET_SYSTEM = (
    "下面是微信里的一段对话，以及一个聊天机器人（它自称猫）准备发的回复。\n\n"
    "分两步判：\n"
    "  第一步：用户在要求它调整说话的多少吗？\n"
    "    出来聊天 / 热闹点 / 多说话   -> 要多说 (lively)\n"
    "    少说点 / 安静点             -> 要少说 (quiet)\n"
    "    闭嘴 / 禁言 / 别说话        -> 要沉默 (mute)\n"
    "    没说这类事                   -> none\n"
    "  第二步：如果提了要求，它自己有没有配合？\n"
    "    配合（好 / 来了 / 行 / 我闭嘴）-> 用第一步的档位\n"
    "    拒绝（怼回去、开玩笑、打岔、答非所问）-> none\n\n"
    "例：用户「出来聊天热闹点」，它回「来了来了，这就来」 -> lively\n"
    "例：用户「安静点」，它回「行吧我少说点」 -> quiet\n"
    "例：用户「闭嘴」，它回「你想得美」 -> none\n"
    "例：用户「今天吃什么」，它回「不知道」 -> none\n\n"
    "只输出四个词之一：mute / quiet / lively / none，不要解释。"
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


def _call(system: str, user: str, cfg: dict, max_tokens: int = 8):
    """发一次小请求，返回模型原始回答（小写、去空白）。失败返回 None。"""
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
            {"role": "user", "content": str(user or "")[:1200]},
        ],
        "max_tokens": max_tokens,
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
        log.debug("judge 回答 %.2fs：%r", time.time() - t0, ans)
        return ans
    except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
        log.warning("judge 调用失败（%.2fs）：%s: %s",
                    time.time() - t0, type(e).__name__, e)
        return None


def should_send(reply_text: str, chat_name: str, is_group: bool,
                cfg: dict, context_text: str = "") -> bool:
    """这条回复该不该发出去。模型挂了 → True（宁可发，别吞消息）。"""
    text = str(reply_text or "").strip()
    if not text:
        return False
    if text in _PLACEHOLDERS:
        return False
    where = f"群聊「{chat_name}」" if is_group else f"私聊「{chat_name}」"
    user = (f"（{where}）\n"
            f"最近的对话：\n{str(context_text or '')[:800]}\n\n"
            f"机器人准备回的：{text}")
    ans = _call(_SEND_SYSTEM, user, cfg)
    if ans is None:
        return True
    word = ans.strip(" .。!！")
    if word.startswith("yes") or word == "y":
        return True
    if word.startswith("no") or word == "n":
        return False
    return True          # 看不懂就当愿意发


def decide_preset(conversation: str, cat_reply: str,
                  cfg: dict) -> Optional[str]:
    """根据【对话 + 猫自己的回复】判断该切哪一档。

    关键词只决定「要不要跑这一步」；档位是模型判出来的。
    失败 / 判不出 → None（不调整）。
    """
    user = (f"对话：\n{str(conversation or '')[:900]}\n\n"
            f"机器人准备回的：\n{str(cat_reply or '')[:300]}")
    ans = _call(_PRESET_SYSTEM, user, cfg)
    if not ans:
        return None
    for p in ("mute", "quiet", "lively"):
        if p in ans:
            return p
    return None
