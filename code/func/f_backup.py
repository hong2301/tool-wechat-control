# -*- coding: utf-8 -*-
"""功能函数：备份 / 解密（微信原始库 → 本地可解析的明文库）。

组合原子函数：``wx_data_dir``（定位）→ ``wx_key``（密钥）→ ``wx_decrypt``（解密）。

    backup(source, out_dir)  → 统一结果结构

``source`` 可以是 db_storage、账号根目录、xwechat_files 根，也可以省略
（自动用正在登录的账号）。输出目录默认 ``data/decrypted/<wxid>``。
"""

from __future__ import annotations

import os

from ..atom import wx_data_dir, wx_decrypt, wx_key
from ..common.logs import get_logger
from ..common.result import EC, fail, ok

log = get_logger(__name__)


def backup(source: str = None, wxid: str = None, out_dir: str = None,
           auto_extract_key: bool = True, force: bool = False,
           on_progress=None, on_log=None) -> dict:
    """把微信库解密成明文目录。

    Args:
        source: 微信数据目录（可省略，自动定位）
        wxid: 多账号时指定账号
        out_dir: 输出目录（默认 ``data/decrypted/<wxid>``）
        auto_extract_key: 缺密钥时是否自动从微信进程提取
        force: True 时忽略已有明文副本，重新解密（拿最新消息用）
        on_progress: ``callback(detail, pct)``
        on_log: 密钥提取日志

    Returns:
        data = ``{db_path, wxid, out_dir, stats}``
    """
    r = wx_data_dir.resolve(source, wxid=wxid)
    if not r["ok"]:
        return r
    info = r["data"]
    db_path = info["db_path"]
    log.info("备份/解密: %s", db_path)

    if info.get("decrypted"):
        return ok(f"该目录已是明文，无需解密: {db_path}",
                  {"db_path": db_path, "wxid": info.get("wxid"),
                   "out_dir": db_path, "reused": True, "stats": {}})

    key_r = wx_key.ensure(db_path, auto_extract=auto_extract_key, on_log=on_log)
    if not key_r["ok"] and key_r["code"] != EC.ERR_NO_KEYS:
        return key_r
    # 部分库没密钥也可以继续（能解多少解多少），失败明细在 stats 里

    target = out_dir or wx_decrypt.default_out_dir(db_path)
    dec = wx_decrypt.decrypt_tree(db_path, target, skip_existing=not force,
                                  on_progress=on_progress, on_log=on_log)
    dec_stats = dec.get("data") or {}
    reused = bool(dec_stats.get("skipped")) and not dec_stats.get("decrypted") \
        and not dec_stats.get("copied")
    data = {
        "db_path": db_path,
        "wxid": info.get("wxid"),
        "out_dir": target,
        "reused": reused,
        "stats": dec_stats,
        "key": key_r.get("data") or {},
    }
    if not dec["ok"]:
        dec["data"] = data
        return dec
    wx_data_dir.remember(db_path)
    log.info("解密输出: %s", target)
    return ok(f"解密完成 → {target}", data)
