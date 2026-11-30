# -*- coding: utf-8 -*-
"""聊天里的「控制指令」：用一句话改某个会话的回复频率档位。

为什么要这个模块：把频率控制从模型手里拿走。之前是让 AI 自己判断「用户让我
安静点」然后调工具，但它会**演一场**——嘴上说「好，我安静」，实际没调工具，
``reply_overrides`` 一点没变。字符串匹配不会骗人。

三条硬规则（用户定的）：

1. **群聊必须 @ 我 或 提到我名字**才算指令
   （群里有人说「大家安静一下」不该把这个群禁言）
2. **任何人在这个会话里说都生效**（不需要是主人）
3. **只改频率，不截断消息**：这条消息仍正常走回复，新频率下次生效

另外三个必要的防护：

* **时效**：超过 ``max_age_minutes`` 的老消息不算。微信重启后补进来的历史
  消息会把配置改乱。
* **长词优先**：``安静点`` 和 ``安静`` 会撞，必须按长度降序匹配，否则
  「安静点」总是被「安静」抢先命中到禁言档。
* **长度约束**：命中控制词之后，句子里**剩余的字数**要很少。
  纯子串匹配会把「安静的书店不错」判成禁言指令。

这个模块只负责「解析」，改配置和发确认由 ``service.py`` 做（它才拿得到
chat_id / last_ts 这些状态）。
"""

from __future__ import annotations

import time
from typing import Optional

from . import llm as llm_mod
from . import presets as presets_mod

# 默认词表：**按长度降序**排列，长词先匹配。
# 用户可以整段覆盖（配置里的 preset_control.keywords）。
DEFAULT_KEYWORDS = {
    "mute": ["禁言", "闭嘴", "别说话", "安静"],
    "quiet": ["安静点", "安静一点", "不要那么吵", "少说点", "小声点"],
    "lively": ["热闹起来", "热闹点", "出来聊天", "多说点", "活跃点"],
}

# 匹配前剔掉的噪声字符（标点、空白、引号、括号）。不影响「多几个字」的判断。
_NOISE = set(
    " \t\r\n"
    ",，.。!！?？;；:：、~～"
    "\"'“”‘’"
    "()（）[]【】<>《》"
    "-—_/\\|"
)

# 剔掉 @我、我的名字、标点之后，控制词之外还允许剩几个字。
#
# 定成 1 是实测出来的（不是拍脑袋）：
#   「安静」/「安静点」/「闭嘴」   多 0 → 过
#   「安静点吧」/「你安静点」      多 1 → 过
#   「我喜欢安静点」              多 3 → 挡（在说自己的喜好）
#   「他太吵了安静点」             多 4 → 挡（在说别人）
#   「安静的书店不错」             多 6 → 挡
#
# 放宽到 4 的收益只是多过几句，代价是放进「我喜欢安静点」这类误触发。
# 有 LLM 层兜的时候可以调大（配置 max_extra_chars），默认不开 LLM 就要保守。
DEFAULT_MAX_EXTRA = 1


def _ordered_keywords(keywords: dict) -> list:
    """把 ``{档位: [词]}`` 摊平成 ``[(词, 档位)]``，长词优先。"""
    pairs = []
    for preset, words in (keywords or {}).items():
        for w in (words or []):
            w = str(w or "").strip()
            if w:
                pairs.append((w, preset))
    # 长度降序；同长度时按档位名排序，保证结果稳定
    pairs.sort(key=lambda p: (-len(p[0]), p[0]))
    return pairs


def _normalize(text: str, self_name: str = "") -> str:
    """casefold + 去掉 @我/我的名字 + 去掉标点空白。"""
    body = str(text or "").casefold()
    name = str(self_name or "").strip().casefold()
    if name:
        body = body.replace("@" + name, " ").replace(name, " ")
    return "".join(ch for ch in body if ch not in _NOISE)


def match_detail(text: str, keywords: dict = None, self_name: str = "",
                 max_extra: int = DEFAULT_MAX_EXTRA):
    """匹配并给出细节：``(档位, 命中的词, 多余字数)``，没命中返回 ``(None, None, 0)``。

    「多余字数」= 句子里除控制词之外还剩几个字，用来决定要不要再问模型：
    0 表示整句就是这个词本身（「安静」「安静点」），语义不会歧义，不用问。
    """
    body = _normalize(text, self_name)
    if not body:
        return None, None, 0
    for word, preset in _ordered_keywords(keywords or DEFAULT_KEYWORDS):
        w = _normalize(word)
        if not w or w not in body:
            continue
        extra = len(body) - len(w)
        if extra <= max_extra:
            return preset, word, extra
    return None, None, 0


def match_preset(text: str, keywords: dict = None, self_name: str = "",
                 max_extra: int = DEFAULT_MAX_EXTRA) -> Optional[str]:
    """从一句话里认出档位，认不出返回 None（只看关键词，不调模型）。"""
    preset, _, _ = match_detail(text, keywords, self_name, max_extra)
    return preset


def _msg_text(msg: dict) -> str:
    return str((msg or {}).get("text") or "")


def _sender(msg: dict) -> str:
    return str((msg or {}).get("sender") or "").strip()


def _is_self(msg: dict) -> bool:
    side = str((msg or {}).get("side") or "")
    return side in ("self", "me", "mine")


def detect(messages: list, chat_name: str, is_group: bool,
           self_name: str, cfg: dict = None,
           at_me: bool = False, mentioned: bool = False) -> Optional[dict]:
    """判断最后一条消息是不是控制指令。

    Args:
        messages: 该会话最近的消息（时间升序）
        is_group: 是否群聊
        self_name: 我的微信名（群聊里判断有没有 @/提到我）
        cfg: ``preset_control`` 配置段
        at_me: 调用方已经算好的「最后一条是不是 @ 我」
        mentioned: 调用方已经算好的「最后一条是不是提到我名字」

    Returns:
        ``{"preset": "mute", "text": 原文, "sender": 发送者,
           "values": {...}}``；不是指令返回 None
    """
    cfg = cfg or {}
    if not cfg.get("enabled", True):
        return None
    if not messages:
        return None

    last = messages[-1]
    if _is_self(last):
        return None

    # 时效：老消息不改配置（微信补历史时会带出来）
    age_limit = int(cfg.get("max_age_minutes") or 5) * 60
    ts = int(last.get("timestamp") or 0)
    if ts and time.time() - ts > age_limit:
        return None

    # 群聊必须 @ 我 或 提到我名字
    if is_group and not (at_me or mentioned):
        return None

    text = _msg_text(last)
    preset, _word, extra = match_detail(
        text, cfg.get("keywords"), self_name=self_name,
        max_extra=int(cfg.get("max_extra_chars", DEFAULT_MAX_EXTRA)))
    if not preset:
        return None

    # 整句就是控制词本身（extra=0，如「安静」「闭嘴」）→ 语义不可能歧义，不用问模型。
    # 只有「多余几个字」的情况（「安静点吧」「我喜欢安静点」）才让便宜模型判一下。
    llm_cfg = cfg.get("llm") or {}
    if extra > 0 and llm_cfg.get("enabled", False):
        verdict = llm_mod.classify(text, llm_cfg)
        if verdict is False:
            # 模型说这不是在命令我 → 不调频率（档位仍由词表决定）
            return None

    kind = "group" if is_group else "dm"
    return {
        "preset": preset,
        "label": presets_mod.PRESET_LABEL.get(preset, preset),
        "text": _msg_text(last),
        "sender": _sender(last),
        "values": presets_mod.values_for(kind, preset),
        "kind": kind,
    }
