# -*- coding: utf-8 -*-
"""日志系统。

日志落在项目根的 ``log/`` 下（轮转，默认单个 5MB × 5 份）::

    log/
    ├── wechat_ctrl.log          # 当前日志
    ├── wechat_ctrl.log.1 ...    # 轮转历史
    └── runs.jsonl               # 每次运行的摘要（一行一条，方便统计）

用法
----
::

    from code.common.logs import get_logger
    log = get_logger(__name__)
    log.info("解析会话 %s", chat_id)

CLI 会自动初始化（见 ``code/cli.py``）；库调用时第一次 ``get_logger`` 也会
懒初始化，不需要手动 setup。

级别
----
默认 INFO，可用环境变量 ``WECHAT_CTRL_LOG_LEVEL``（DEBUG/INFO/WARNING/ERROR）
或 CLI 的 ``--log-level`` 调整。``-v/--verbose`` 额外把日志打到控制台。

安全
----
**密钥永远不进日志**：需要记录时只写数量 / salt 前 8 位（见 :func:`mask_key`）。
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from typing import Optional

from .paths import PROJECT_ROOT, ensure_dir

LOG_DIR = os.path.join(PROJECT_ROOT, "log")
LOG_FILE = "wechat_ctrl.log"
RUNS_FILE = "runs.jsonl"

_MAX_BYTES = 5 * 1024 * 1024
_BACKUPS = 5
_FORMAT = "%(asctime)s [%(levelname)-5s] %(name)s %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"

_configured = False
_root: Optional[logging.Logger] = None


def log_dir() -> str:
    return ensure_dir(LOG_DIR)


def _resolve_level(level=None) -> int:
    if isinstance(level, int):
        return level
    name = (level or os.environ.get("WECHAT_CTRL_LOG_LEVEL") or "INFO").upper()
    return getattr(logging, name, logging.INFO)


def setup(level=None, console: bool = False) -> logging.Logger:
    """初始化日志（幂等）。返回根 logger。"""
    global _configured, _root
    if _configured:
        root = _root
        if console and not any(isinstance(h, logging.StreamHandler)
                               and not isinstance(h, RotatingFileHandler)
                               for h in root.handlers):
            _add_console(root, _resolve_level(level))
        if level:
            root.setLevel(_resolve_level(level))
        return root

    root = logging.getLogger("wxctrl")
    root.setLevel(_resolve_level(level))
    root.propagate = False

    file_handler = RotatingFileHandler(
        os.path.join(log_dir(), LOG_FILE),
        maxBytes=_MAX_BYTES, backupCount=_BACKUPS, encoding="utf-8")
    file_handler.setFormatter(logging.Formatter(_FORMAT, datefmt=_DATEFMT))
    root.addHandler(file_handler)

    if console:
        _add_console(root, _resolve_level(level))

    _configured = True
    _root = root
    root.info("=" * 60)
    root.info("启动 wxctrl（python %s）", sys.version.split()[0])
    return root


def _add_console(root: logging.Logger, level: int) -> None:
    h = logging.StreamHandler(stream=sys.stderr)
    h.setLevel(level)
    h.setFormatter(logging.Formatter(_FORMAT, datefmt=_DATEFMT))
    root.addHandler(h)


def get_logger(name: str) -> logging.Logger:
    """取模块 logger（自动完成初始化）。"""
    if not _configured:
        setup()
    short = name[len("code."):] if name.startswith("code.") else name
    return logging.getLogger("wxctrl." + short)


# ---------------------------------------------------------------------------
# 运行摘要（runs.jsonl）
# ---------------------------------------------------------------------------
def record_run(command: str, params: dict, result: dict, elapsed_s: float) -> None:
    """把一次运行的结果记成一行 JSON（失败不影响主流程）。"""
    try:
        row = {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "command": command,
            "params": _sanitize(params),
            "ok": bool((result or {}).get("ok")),
            "code": (result or {}).get("code"),
            "message": (result or {}).get("message"),
            "elapsed_s": round(elapsed_s, 2),
        }
        with open(os.path.join(log_dir(), RUNS_FILE), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


_SENSITIVE_KEYS = {"key", "keys", "enc_key", "db_keys", "db_keys_by_salt",
                   "password", "token", "secret"}


def _sanitize(obj, depth: int = 0):
    """递归去掉敏感字段、截断长文本。"""
    if depth > 4:
        return "..."
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if str(k).lower() in _SENSITIVE_KEYS:
                out[k] = f"<hidden:{len(v) if hasattr(v, '__len__') else '?'}>"
            else:
                out[k] = _sanitize(v, depth + 1)
        return out
    if isinstance(obj, (list, tuple)):
        return [_sanitize(v, depth + 1) for v in obj[:20]]
    if isinstance(obj, str) and len(obj) > 200:
        return obj[:200] + "…"
    return obj


def mask_key(key) -> str:
    """密钥脱敏：只留前 8 位。"""
    s = str(key or "")
    return f"{s[:8]}…" if len(s) > 8 else "<empty>"


def mask_salt(salt) -> str:
    return mask_key(salt)
