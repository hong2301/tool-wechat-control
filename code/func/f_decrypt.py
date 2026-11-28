# -*- coding: utf-8 -*-
"""功能函数：只解密（不自动提取密钥）。

和 :func:`func.f_backup.backup` 的区别：不会去扫微信进程内存。
密钥必须已经在个人配置里（``~/.wechat_controller/keys.json``），
适合「只想把库解成明文、不希望碰微信进程」的场景。
"""

from __future__ import annotations

from ..common.logs import get_logger
from .f_backup import backup

log = get_logger(__name__)


def decrypt_only(source: str = None, out_dir: str = None, force: bool = False,
                 on_progress=None, on_log=None) -> dict:
    """把微信库解密成明文目录（不自动提取密钥）。

    Args:
        source: 数据目录（省略=自动定位正在登录的账号）
        out_dir: 输出目录（默认 ``%TEMP%/wechat_ctrl/decrypted/<wxid>``）
        force: True 时重新解密（默认复用已有明文副本）
        on_progress: ``callback(detail, pct)``
        on_log: 解密日志回调

    Returns:
        data = ``{db_path, wxid, out_dir, reused, stats, key}``
    """
    log.info("只解密（不提取密钥）: %s", source or "自动定位")
    return backup(source, out_dir=out_dir, auto_extract_key=False, force=force,
                  on_progress=on_progress, on_log=on_log)
