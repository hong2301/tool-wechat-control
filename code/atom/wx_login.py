# -*- coding: utf-8 -*-
"""原子函数：检查微信是否登录。

判定依据（按可靠性排序）
------------------------
1. **数据目录被占用**：微信登录后才会独占 ``db_storage`` 里的数据库文件。
   上游用 T0 句柄归属（``engine.services.active_dir.dirs_in_use_by_wechat``）
   精确找出「微信进程真正打开着的 db_storage」。
   有 → 已登录（并给出是哪个账号目录）；没有 → 打开了但没登录（等扫码）。
2. **窗口启发式兜底**：句柄探测失败（权限/系统差异）时，
   有登录窗（标题含 登录/二维码/扫一扫）→ 未登录；有主窗口 → 已登录。

⚠️ 「主窗口存在」不是登录证据：微信打开但停在扫码页时主窗口同样存在。

    is_logged_in()    → bool
    active_db_dir()   → str | None（正在使用的 db_storage）
    locked_dirs()     → {db_storage: [pid, ...]}
    check()           → 统一结果结构
"""

from __future__ import annotations

import os
from typing import Optional

from ..common.engine import ensure_engine
from ..common.logs import get_logger
from ..common.result import EC, fail, ok
from . import wx_process

log = get_logger(__name__)

_LOGIN_KEYWORDS = ("登录", "login", "扫一扫", "二维码")
_MAIN_KEYWORDS = ("微信", "wechat")


def locked_dirs(errors: list = None) -> dict:
    """被微信进程锁定的数据目录 ``{db_storage: [pid, ...]}``。"""
    errors = errors if errors is not None else []
    ensure_engine()
    from engine.services.active_dir import dirs_in_use_by_wechat
    locked = dirs_in_use_by_wechat(errors=errors, timeout_s=1.5)
    log.debug("锁定目录: %s errors=%s", list(locked) or "无", errors or "无")
    return locked


def active_db_dir() -> Optional[str]:
    """当前登录账号正在使用的 db_storage；取不到返回 None。"""
    locked = locked_dirs()
    if not locked:
        return None
    return sorted(locked.keys())[0]


def _window_hints() -> dict:
    ps = wx_process.pids()
    if not ps:
        return {"has_login_window": False, "has_main_window": False}
    ws = wx_process.windows(only_visible=True, pid_filter=ps)
    titles = [w["title"].strip().lower() for w in ws]
    return {
        "has_login_window": any(any(k in t for k in _LOGIN_KEYWORDS) for t in titles),
        "has_main_window": any(any(k in t for k in _MAIN_KEYWORDS) for t in titles),
    }


def is_logged_in() -> bool:
    """微信是否已真正登录。"""
    if not wx_process.is_running():
        return False
    errors: list = []
    try:
        locked = locked_dirs(errors)
    except Exception as e:  # 引擎缺失 / 句柄探测崩
        errors.append(f"probe: {e}")
        locked = {}
    probe_failed = any(str(e).startswith("t0:") for e in errors) or \
        any(str(e).startswith("probe:") for e in errors)
    if not probe_failed:
        return bool(locked)
    hints = _window_hints()
    if hints["has_login_window"]:
        return False
    return hints["has_main_window"]


def wxid_of(db_path: str) -> str:
    """从 ``.../xwechat_files/<wxid>/db_storage`` 推导账号目录名。"""
    if not db_path:
        return ""
    p = os.path.abspath(db_path)
    if os.path.basename(p).lower() == "db_storage":
        return os.path.basename(os.path.dirname(p))
    return ""


def check() -> dict:
    """检查微信登录状态，返回统一结果结构。"""
    running = wx_process.is_running()
    if not running:
        return fail(EC.ERR_WECHAT_NOT_RUNNING, "微信未运行，无法判断登录状态",
                    {"running": False, "logged_in": False})

    errors: list = []
    locked = {}
    try:
        locked = locked_dirs(errors)
    except Exception as e:
        errors.append(f"probe: {e}")

    logged_in = is_logged_in()
    active = sorted(locked.keys())[0] if locked else None
    data = {
        "running": True,
        "logged_in": logged_in,
        "active_db_dir": active,
        "wxid": wxid_of(active) if active else "",
        "locked_dirs": locked,
        "probe_errors": errors,
    }
    if logged_in:
        who = data["wxid"] or "未知账号"
        log.info("已登录 账号=%s 目录=%s", who, active)
        return ok(f"微信已登录（账号: {who}）", data)
    log.warning("微信已打开但未登录 (errors=%s)", errors or "无")
    return fail(EC.ERR_WECHAT_NOT_LOGGED_IN,
                "微信已打开但未登录（等待扫码 / 登录窗仍在前台）", data)
