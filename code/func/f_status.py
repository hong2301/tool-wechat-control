# -*- coding: utf-8 -*-
"""功能函数：微信状态总览。

组合原子函数：``wx_process``（启动）+ ``wx_login``（登录）+ 数据目录 + 密钥。

    status()  → 统一结果结构
"""

from __future__ import annotations

from ..atom import wx_data_dir, wx_decrypt, wx_key, wx_login, wx_process
from ..common import config
from ..common.engine import engine_info
from ..common.logs import get_logger
from ..common.result import EC, fail, ok

log = get_logger(__name__)


def status(verbose: bool = False) -> dict:
    """一站式状态：进程 / 登录 / 账号目录 / 引擎 / 密钥。"""
    proc = wx_process.info()
    running = proc["running"]

    login_data = {}
    logged_in = False
    if running:
        r = wx_login.check()
        login_data = r.get("data") or {}
        logged_in = bool(login_data.get("logged_in"))

    dirs = []
    if running:
        try:
            dirs = wx_data_dir.detect_all()
        except Exception:
            dirs = []

    data = {
        "running": running,
        "logged_in": logged_in,
        "pids": proc.get("pids") or [],
        "main_window": proc.get("main_window"),
        "active_db_dir": login_data.get("active_db_dir"),
        "wxid": login_data.get("wxid") or "",
        "locked_dirs": login_data.get("locked_dirs") or {},
        "probe_errors": login_data.get("probe_errors") or [],
        "data_dirs": dirs,
        "decrypted_dirs": _decrypted_dirs(),
        "engine": engine_info(),
        "keys": wx_key.status(),
        "config_dir": config.config_dir(),
        "output_root": config.output_root(),
    }
    if verbose:
        data["windows"] = proc.get("windows") or []

    if not running:
        log.warning("微信未运行")
        return fail(EC.ERR_WECHAT_NOT_RUNNING, "微信未运行", data)
    if not logged_in:
        log.warning("微信已打开但未登录")
        return fail(EC.ERR_WECHAT_NOT_LOGGED_IN,
                    "微信已打开但未登录（等待扫码）", data)
    who = data["wxid"] or "未知账号"
    log.info("状态: 已登录 账号=%s 数据目录 %d 个", who, len(dirs))
    return ok(f"微信已登录（账号: {who}），本机 {len(dirs)} 个账号数据目录", data)


def _decrypted_dirs() -> list:
    """本机已解密好的中间副本（在系统临时目录，不在 data/）。"""
    import os
    from ..common.paths import cache_dir
    root = cache_dir("decrypted")
    if not os.path.isdir(root):
        return []
    out = []
    for name in sorted(os.listdir(root)):
        p = os.path.join(root, name)
        if os.path.isdir(os.path.join(p, "message")):
            try:
                sample = next((f for f in os.listdir(os.path.join(p, "message"))
                               if f.endswith(".db")), None)
            except OSError:
                sample = None
            if sample:
                out.append({
                    "decrypted_dir": p,
                    "wxid": name,
                    "plain": not wx_decrypt.is_encrypted_db(
                        os.path.join(p, "message", sample)),
                })
    return out
