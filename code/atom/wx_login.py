# -*- coding: utf-8 -*-
"""原子函数：检查微信是否登录。

判定依据（**只看数据库锁，不看窗口**）
--------------------------------------
1. **句柄归属**（``OpenProcess`` + 句柄扫描）：最精确，能定位到具体账号目录。
   需要与被探测进程权限相当——微信以管理员启动时，普通权限进程会拿到
   错误码 5（Access Denied），这条就失效。
2. **独占打开探测**（``CreateFileW`` + ``share_mode=0``）：不需要任何进程权限，
   只要文件系统允许读写就能用。微信登录后会把 ``db_storage`` 里的库
   以共享方式打开，此时独占打开会拿到 ``ERROR_SHARING_VIOLATION``。
   锁在 → 已登录。

⚠️ **不看窗口**：微信可以跑在隐藏桌面上，``EnumWindows`` 只能枚举当前桌面，
   根本看不到它；而且「主窗口存在」也不是登录证据（停在扫码页时主窗口同样在）。

    is_logged_in()    → bool
    active_db_dir()   → str | None（正在使用的 db_storage）
    locked_dirs()     → {db_storage: [pid, ...]}        （句柄归属）
    locked_dirs_by_open(cands) → {db_storage: ["*"]}    （独占打开）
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


# ---------------------------------------------------------------------------
# ① 句柄归属（能定位账号目录，但需要权限）
# ---------------------------------------------------------------------------
def locked_dirs(errors: list = None) -> dict:
    """被微信进程锁定的数据目录 ``{db_storage: [pid, ...]}``。"""
    errors = errors if errors is not None else []
    ensure_engine()
    from engine.services.active_dir import dirs_in_use_by_wechat
    locked = dirs_in_use_by_wechat(errors=errors, timeout_s=1.5)
    log.debug("锁定目录: %s errors=%s", list(locked) or "无", errors or "无")
    return locked


# ---------------------------------------------------------------------------
# ② 独占打开探测（不需要权限）
# ---------------------------------------------------------------------------
_ERROR_SHARING_VIOLATION = 32
_GENERIC_READ_WRITE = 0x80000000 | 0x40000000
_OPEN_EXISTING = 3
_FILE_ATTRIBUTE_NORMAL = 0x80

_k32 = None


def _kernel32():
    """懒加载 kernel32（非 Windows 平台返回 None）。"""
    global _k32
    if _k32 is None:
        import ctypes
        import ctypes.wintypes as wt
        try:
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateFileW.restype = ctypes.c_void_p
            k.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID,
                                      wt.DWORD, wt.DWORD, wt.HANDLE]
            _k32 = k
        except (AttributeError, OSError):
            _k32 = False
    return _k32 or None


def _try_exclusive_open(path: str):
    """以「独占」方式打开（share_mode=0）。

    返回 ``(能否打开, 错误码)``。错误码 32 = ERROR_SHARING_VIOLATION = 被锁。
    探测本身失败（非 Windows / 异常）一律当作「能打开」，避免误判成已登录。
    """
    k = _kernel32()
    if k is None:
        return True, 0
    import ctypes
    try:
        h = k.CreateFileW(path, _GENERIC_READ_WRITE, 0, None,
                          _OPEN_EXISTING, _FILE_ATTRIBUTE_NORMAL, None)
        invalid = ctypes.c_void_p(-1).value
        if h and h != invalid:
            k.CloseHandle(ctypes.c_void_p(h))
            return True, 0
        return False, ctypes.get_last_error()
    except Exception:
        return True, 0


# 优先探这几个：微信登录后一定会打开
_PROBE_LAYOUTS = (
    ("session", "session.db"),
    ("message", "message_0.db"),
    ("contact", "contact.db"),
)


def locked_by_open(db_dir: str) -> bool:
    """该 ``db_storage`` 是不是被微信锁着（用独占打开判断）。"""
    for sub, name in _PROBE_LAYOUTS:
        p = os.path.join(db_dir, sub, name)
        if not os.path.isfile(p):
            continue
        ok_, err = _try_exclusive_open(p)
        if not ok_ and err == _ERROR_SHARING_VIOLATION:
            return True
    return False


def locked_dirs_by_open(candidates: list = None) -> dict:
    """对所有候选 ``db_storage`` 做独占打开探测，返回 ``{db_storage: ["*"]}``。

    不需要 OpenProcess 权限——微信以管理员启动、普通权限进程读不到句柄时，
    靠这条判断「到底登录没有」以及「是哪个账号目录」。
    """
    if candidates is None:
        from . import wx_data_dir
        try:
            candidates = [d["db_path"] for d in wx_data_dir.detect_all()]
        except Exception:
            log.exception("枚举数据目录失败")
            return {}
    out = {}
    for d in candidates:
        if not d or not os.path.isdir(d):
            continue
        try:
            if locked_by_open(d):
                out[d] = ["*"]
        except Exception:
            log.debug("探测 %s 失败", d, exc_info=True)
    return out


# ---------------------------------------------------------------------------
# 结论
# ---------------------------------------------------------------------------
def is_logged_in() -> bool:
    """微信是否已真正登录（只看数据库锁）。"""
    if not wx_process.is_running():
        return False
    # ① 句柄归属（最精确，能定位账号）
    try:
        if locked_dirs():
            return True
    except Exception:
        log.debug("句柄探测失败，降级到独占打开", exc_info=True)
    # ② 独占打开（不需要权限；微信管理员启动时靠这条）
    try:
        if locked_dirs_by_open():
            return True
    except Exception:
        log.exception("独占打开探测失败")
    return False


def active_db_dir() -> Optional[str]:
    """当前登录账号正在使用的 db_storage；取不到返回 None。

    句柄探测失败时用独占打开兜底，保证 ``wx_data_dir.resolve()`` 也能定位。
    """
    try:
        locked = locked_dirs()
    except Exception:
        locked = {}
    if locked:
        return sorted(locked.keys())[0]
    try:
        by_open = locked_dirs_by_open()
    except Exception:
        log.exception("独占打开探测失败")
        return None
    return sorted(by_open.keys())[0] if by_open else None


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
        return fail(EC.ERR_WECHAT_NOT_RUNNING, "微信未运行",
                    {"running": False, "logged_in": False})

    errors: list = []
    locked = {}
    try:
        locked = locked_dirs(errors)
    except Exception as e:
        errors.append(f"probe: {e}")

    logged_in = is_logged_in()
    active = sorted(locked.keys())[0] if locked else None
    if not active and logged_in:
        # 句柄探测不可用 → 用独占打开找到是哪个目录被锁
        try:
            by_open = locked_dirs_by_open()
            active = sorted(by_open.keys())[0] if by_open else None
        except Exception:
            log.exception("独占打开探测失败")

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
    log.warning("微信未登录 (errors=%s)", errors or "无")
    return fail(EC.ERR_WECHAT_NOT_LOGGED_IN, "微信未登录", data)
