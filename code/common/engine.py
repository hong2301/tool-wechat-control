# -*- coding: utf-8 -*-
"""解析引擎（``code/vendor/src``）的定位与注入。

本项目**不复刻**上游几千行的解密 / zstd / SQLCipher / 消息解码逻辑，而是复用
`code/vendor/src`（下称「引擎」，从上游 wechat-exp 抽出的 `engine/` + `backup/` +
`key_scan.py` + `chat_list.py`）。本模块只做一件事：
找到它、把它放进 ``sys.path``。

查找顺序见 :func:`common.paths.engine_candidates`：

1. 环境变量 ``WECHAT_EXP_SRC``
2. ``code/vendor/src``（默认，依赖跟着 code 走）
3. ``code/wechat-exp/src``（兼容：把完整上游放在 code 下时）
4. ``项目根/wechat-exp/src``（把完整上游 clone 回来时）

找不到就返回 ``ERR_NO_ENGINE`` 并说明怎么办，而不是抛 ImportError。
"""

from __future__ import annotations

import os
import sys
from typing import Optional

from .logs import get_logger
from .paths import engine_candidates

log = get_logger(__name__)

_SRC_CACHE: Optional[str] = None

# 解析链必须依赖的第三方包（缺了不会报错，而是**静默返回空内容**，最坑）
REQUIRED_DEPS = {
    "Crypto": "pycryptodome",      # SQLCipher 解密
    "zstandard": "zstandard",      # 微信 4.x 消息 zstd 解压
}


class EngineNotFound(RuntimeError):
    def __init__(self, tried: list[str]):
        self.tried = tried
        super().__init__(
            "找不到解析引擎（code/vendor/src）。已尝试：\n  "
            + "\n  ".join(tried)
            + "\n请把上游的 engine/backup/key_scan/chat_list 抽到 code/vendor/src，"
              "或设置环境变量 WECHAT_EXP_SRC。"
        )


def find_engine() -> Optional[str]:
    """返回引擎 src 目录（已校验含 engine/ 与 backup/），找不到返回 None。"""
    global _SRC_CACHE
    if _SRC_CACHE and os.path.isdir(_SRC_CACHE):
        return _SRC_CACHE
    cands = engine_candidates()
    log.debug("查找引擎，候选: %s", cands)
    for cand in cands:
        if os.path.isdir(os.path.join(cand, "engine")) and \
                os.path.isfile(os.path.join(cand, "engine", "__init__.py")):
            _SRC_CACHE = cand
            log.info("引擎: %s", cand)
            return cand
    log.error("找不到解析引擎，候选均无效: %s", cands)
    return None


def ensure_engine() -> str:
    """确保引擎可 import，返回 src 目录；失败抛 :class:`EngineNotFound`。"""
    src = find_engine()
    if not src:
        raise EngineNotFound(engine_candidates())
    if src not in sys.path:
        sys.path.insert(0, src)
    return src


def missing_deps() -> list[str]:
    """返回缺失的第三方包名（pip 名）。"""
    import importlib.util
    miss = []
    for mod, pip_name in REQUIRED_DEPS.items():
        if importlib.util.find_spec(mod) is None:
            miss.append(pip_name)
    if miss:
        log.warning("缺少依赖: %s（解密/解压会失败，或消息内容为空）", miss)
    return miss


def engine_info() -> dict:
    src = find_engine()
    return {
        "engine_src": src,
        "engine_found": bool(src),
        "candidates": engine_candidates(),
        "missing_deps": missing_deps(),
    }
