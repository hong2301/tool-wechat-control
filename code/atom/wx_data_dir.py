# -*- coding: utf-8 -*-
"""原子函数：定位微信数据目录。

本机可能同时存在多个微信账号目录（``D:\\xwechat_files\\<账号>\\db_storage``）。
本模块负责把调用方给的任意一种路径**规范化成 db_storage**：

============================ ==================================================
传入                           结果
============================ ==================================================
``.../db_storage``            原样
``.../<账号>``（xwechat_files 下）  其 ``db_storage``
``.../xwechat_files``         唯一的账号目录；多个账号时返回歧义错误
``.../message/message_0.db``  向上找到 db_storage
已解密目录（含 message/）      标记为 ``decrypted=True``
============================ ==================================================

    detect_all()   → [{wxid, db_path, db_count, size_mb}, ...]
    classify(p)    → 规范化后的描述（不抛异常，不合法时返回 None + 原因）
    resolve(p, wxid) → 统一结果结构
"""

from __future__ import annotations

import os
from typing import List

from ..common import config
from ..common.engine import ensure_engine
from ..common.logs import get_logger
from ..common.result import EC, fail, ok

log = get_logger(__name__)

_SQLITE_HEADER = b"SQLite format 3\x00"


def is_sqlite(path: str) -> bool:
    """文件是否是**明文** SQLite（未加密）。"""
    try:
        with open(path, "rb") as f:
            return f.read(16) == _SQLITE_HEADER
    except OSError:
        return False


def _message_dbs(db_storage: str) -> List[str]:
    msg_dir = os.path.join(db_storage, "message")
    if not os.path.isdir(msg_dir):
        return []
    try:
        return sorted(f for f in os.listdir(msg_dir) if f.endswith(".db"))
    except OSError:
        return []


def _account_dirs(root: str) -> List[str]:
    """``xwechat_files`` 根下所有账号目录（含 db_storage 的）。"""
    out = []
    try:
        for name in os.listdir(root):
            sub = os.path.join(root, name, "db_storage")
            if os.path.isdir(os.path.join(sub, "message")):
                out.append(os.path.join(root, name))
    except OSError:
        pass
    return out


def classify(path: str) -> dict:
    """把路径规范化成 ``{db_path, wxid, db_count, decrypted, kind}``。

    不合法时返回 ``{"error": "..."}``。
    """
    if not path:
        return {"error": "空路径"}
    p = os.path.abspath(path)
    if not os.path.exists(p):
        return {"error": f"路径不存在: {p}"}

    kind = "db_storage"
    if os.path.isfile(p):
        if not p.lower().endswith(".db"):
            return {"error": f"不是 .db 文件: {p}"}
        # 从文件往上找 message/ 的父目录 = db_storage
        parent = os.path.dirname(p)
        if os.path.basename(parent).lower() == "message":
            p = os.path.dirname(parent)
            kind = "db_storage"
        else:
            return {"error": f"无法从这个文件推导数据目录: {p}",
                    "file": p, "kind": "single_db"}

    # 账号根目录
    if os.path.isdir(os.path.join(p, "db_storage")):
        p = os.path.join(p, "db_storage")
        kind = "account"

    # xwechat_files 根
    if not os.path.isdir(os.path.join(p, "message")):
        accounts = _account_dirs(p)
        if len(accounts) == 1:
            p = os.path.join(accounts[0], "db_storage")
            kind = "xwechat_root"
        elif len(accounts) > 1:
            return {"error": f"该目录下有 {len(accounts)} 个微信账号，请用 wxid 指定",
                    "kind": "xwechat_root", "accounts": [os.path.basename(a) for a in accounts]}

    dbs = _message_dbs(p)
    if not dbs:
        return {"error": f"目录下没有 message/*.db: {p}"}

    sample = os.path.join(p, "message", dbs[0])
    return {
        "db_path": p,
        "wxid": os.path.basename(os.path.dirname(p)),
        "db_count": len(dbs),
        "decrypted": is_sqlite(sample),
        "kind": kind,
    }


def detect_all(fresh: bool = False) -> List[dict]:
    """枚举本机所有微信账号数据目录（按 wxid 去重）。"""
    ensure_engine()
    from engine.utils import find_all_wechat_data_dirs
    dirs = find_all_wechat_data_dirs()
    by_wxid = {}
    for d in dirs:
        key = d.get("wxid") or d.get("db_path")
        if key not in by_wxid or d.get("db_count", 0) > by_wxid[key].get("db_count", 0):
            by_wxid[key] = d
    out = list(by_wxid.values())
    log.info("扫描到 %d 个账号数据目录: %s", len(out),
             [(d.get("wxid"), d.get("db_count")) for d in out])
    return out


def _configured_dirs() -> List[str]:
    store = config.load_key_store()
    return list(store.get("db_dirs") or [])


def resolve(path: str = None, wxid: str = None) -> dict:
    """智能定位数据目录：显式路径 > 正在登录的账号 > 配置里用过的目录 > 本机扫描。"""
    log.debug("定位数据目录 path=%s wxid=%s", path, wxid)
    if path:
        info = classify(path)
        if "error" in info:
            code = EC.ERR_NO_DB_DIR if "不存在" in info["error"] else EC.ERR_NO_WECHAT_DATA
            log.error("路径无效: %s", info["error"])
            return fail(code, info["error"], info)
        log.info("数据目录(显式): %s wxid=%s 明文=%s", info["db_path"], info["wxid"],
                 info.get("decrypted"))
        return ok(f"数据目录: {info['db_path']}", info)

    # 1) 微信正在使用（= 已登录账号）
    try:
        from . import wx_login
        active = wx_login.active_db_dir()
    except Exception:
        active = None
    if active and os.path.isdir(os.path.join(active, "message")):
        info = classify(active)
        if "error" not in info and (not wxid or info["wxid"] == wxid):
            info["source"] = "active"
            log.info("数据目录(登录中): %s", info["db_path"])
            return ok(f"使用正在登录的账号: {info['wxid']}", info)

    # 2) 配置里记录过的目录
    for d in _configured_dirs():
        if wxid and os.path.basename(os.path.dirname(d)) != wxid:
            continue
        info = classify(d)
        if "error" not in info:
            info["source"] = "config"
            log.info("数据目录(配置): %s", info["db_path"])
            return ok(f"使用配置记录的目录: {info['db_path']}", info)

    # 3) 扫描本机
    try:
        dirs = detect_all()
    except Exception as e:
        return fail(EC.ERR_NO_WECHAT_DATA, f"扫描微信数据目录失败: {e}")
    if wxid:
        dirs = [d for d in dirs if d.get("wxid") == wxid]
    if not dirs:
        return fail(EC.ERR_NO_WECHAT_DATA,
                    "未找到微信数据目录。请用 path 显式指定（如 "
                    "D:\\xwechat_files\\wxid_xxx\\db_storage）")
    if len(dirs) > 1:
        return fail(EC.ERR_AMBIGUOUS_ACCOUNT,
                    f"检测到 {len(dirs)} 个微信账号，请用 wxid 指定: "
                    f"{[d.get('wxid') for d in dirs]}",
                    {"accounts": dirs})
    d = dict(dirs[0])
    d.setdefault("decrypted", False)
    d["source"] = "scan"
    log.info("数据目录(扫描): %s", d["db_path"])
    return ok(f"数据目录: {d['db_path']}", d)


def remember(db_path: str) -> None:
    """把用过的数据目录记进个人配置（下次自动定位）。"""
    if not db_path:
        return
    store = config.load_key_store()
    if db_path not in store["db_dirs"]:
        config.save_db_keys({}, {}, db_dir=db_path)


def check(path: str) -> dict:
    """校验调用方给的路径（不自动探测），返回统一结果。"""
    info = classify(path)
    if "error" in info:
        code = EC.ERR_NO_DB_DIR if "不存在" in info["error"] else EC.ERR_NO_WECHAT_DATA
        return fail(code, info["error"], info)
    return ok(f"数据目录有效（{info['db_count']} 个消息库）", info)
