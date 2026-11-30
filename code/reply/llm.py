# -*- coding: utf-8 -*-
"""一个很便宜的「判官」：关键词命中之后，再让小模型确认一次。

为什么需要两层：

* 关键词层（``preset_control.match_preset``）快、免费、离线，但只懂字面。
  「安静点」和「安静点的地方不错」在它眼里是同一类。
* 小模型层（这里）能看懂语义，但每次要 0.5~2 秒、要联网。

所以顺序是**先用关键词筛掉绝大多数普通消息，只把命中的那几条丢给模型**。
平时聊天零开销，只有真出现「安静/闭嘴/热闹」这类词才花一次调用。

**模型只回答 yes/no，不管档位**——档位由关键词词表决定（那是用户的意志，
写在配置里可控）。模型的作用是过滤「命中关键词但其实在说别的事」。

模型挂了 / 超时 / 没配 key → 退回关键词结果（功能不因此失效）。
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

_SYSTEM = (
    "用户在跟一个微信聊天机器人说话。判断这句话是不是在命令机器人"
    "调整它自己说话的频率（别说话 / 少说点 / 热闹点）。\n\n"
    "必须同时满足才算 yes：\n"
    "  1. 是在要求这个机器人改变说话的多少——命令、请求、委婉的祈使都算\n"
    "     （「你安静点」「闭嘴」「热闹起来」「你能安静点吗」「要不你少说点」→ yes）\n"
    "  2. 不是描述环境、不是陈述自己的喜好、不是在说别的人或事\n"
    "     （「安静点的地方不错」「我喜欢安静点」「他太吵了」→ no）\n\n"
    "只输出 yes 或 no，不要解释。"
)


def _post(url: str, payload: dict, headers: dict, timeout: float) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def classify(text: str, cfg: dict) -> Optional[bool]:
    """让小模型判断这句话是不是在命令机器人调频率。

    Returns:
        ``True``  —— 是（档位由**关键词**决定，词表是用户的意志）
        ``False`` —— 明确不是（「安静点的地方不错」「我喜欢安静」）
        ``None``  —— 没配 / 调用失败 / 答案看不懂 → 调用方退回关键词结果
    """
    cfg = cfg or {}
    if not cfg.get("enabled", True):
        return None
    key = str(cfg.get("api_key") or "").strip()
    base = str(cfg.get("api_base") or "").strip().rstrip("/")
    model = str(cfg.get("model") or "").strip()
    if not (key and base and model):
        global _warned_missing
        if not _warned_missing:
            _warned_missing = True
            log.warning("preset_control.llm 已开启但缺 api_key/model，"
                        "退化为纯关键词判断（不再重复提示）")
        return None

    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": str(text or "")[:200]},
        ],
        "max_tokens": int(cfg.get("max_tokens") or 8),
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
        cost = time.time() - t0
        word = ans.strip(" .。!！")
        if word.startswith("yes") or word == "y":
            log.debug("档位模型判 yes（%.2fs）：%r", cost, text)
            return True
        if word.startswith("no") or word == "n":
            log.debug("档位模型判 no（%.2fs）：%r", cost, text)
            return False
        log.debug("档位模型答案看不懂（%.2fs）：%r → %r", cost, text, ans)
        return None
    except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
        log.warning("档位模型调用失败（%.2fs）：%s: %s",
                    time.time() - t0, type(e).__name__, e)
        return None
