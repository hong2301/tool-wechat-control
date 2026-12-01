# -*- coding: utf-8 -*-
"""三档预设的唯一出处（Python 侧）。

面板的「禁言 / 安静点 / 热闹起来」按钮和「聊天里发指令改档位」都从这里取，
避免两处各写一份常量后漂移。

面板通过 ``GET /api/config`` 的 ``presets`` 字段拿到这份表，前端不再硬编码。
"""

from __future__ import annotations

# 档位键名 → 中文名（日志/确认话术用）
PRESET_LABEL = {
    "mute": "禁言",
    "quiet": "安静点",
    "lively": "热闹起来",
}

# 群聊：@ 恒为 1（不管什么档，@ 我一定回）
# 私聊：没有 @；提及（名字出现）恒为 1，语义等同群里的 @
#
# 禁言的冷却是 1 秒，**不是 99999**：
#   禁言靠 other=0 / mention=0 把「随便聊」挡住就够了，
#   冷却一旦拉满会把 @ 和「叫名字」也一起封死（实测 22:16 设禁言后
#   27 小时内谁 @ 都不回）。冷却和禁言是两件事，不要互相顶。
PRESETS = {
    "dm": {
        "mute":   {"mention": 1, "other": 0,   "cooldown_seconds": 1},
        "quiet":  {"mention": 1, "other": 0.1, "cooldown_seconds": 10},
        "lively": {"mention": 1, "other": 1,   "cooldown_seconds": 1},
    },
    "group": {
        "mute":   {"at": 1, "mention": 0,   "other": 0,   "cooldown_seconds": 1},
        "quiet":  {"at": 1, "mention": 0.3, "other": 0.1, "cooldown_seconds": 10},
        "lively": {"at": 1, "mention": 1,   "other": 1,   "cooldown_seconds": 1},
    },
}


def values_for(kind: str, preset: str) -> dict:
    """取某档位要写进 ``reply_overrides`` 的值。"""
    return dict(PRESETS[kind][preset])


def as_panel_payload() -> dict:
    """给面板用的格式：[{key, label, values}, ...]（两种类型都带）。"""
    out = {}
    for kind, table in PRESETS.items():
        out[kind] = [
            {"key": k, "label": PRESET_LABEL[k], "values": dict(v)}
            for k, v in table.items()
        ]
    return out
