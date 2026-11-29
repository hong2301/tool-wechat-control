# -*- coding: utf-8 -*-
"""原子函数：数据库解密。

微信 4.x 的库是 SQLCipher 4 加密的（AES-256-CBC + HMAC，页大小 4096）。
解密统一走引擎的 ``engine.decrypt.decrypt_database``，本模块只管：

- 判断一个文件是否**已经**是明文 SQLite（已解密目录可直接解析，不重复解密）
- 单个库解密
- 整棵目录解密（保持 ``message/ contact/ session/ ...`` 相对结构）

    is_encrypted_db(p)      → bool
    decrypt_db(src, dst)    → 统一结果
    decrypt_tree(db_dir, out_dir) → 统一结果（data 里有每个库的状态）
    ensure_decrypted(db_dir, out_dir=None) → 已有明文就复用，否则解密
"""

from __future__ import annotations

import os
import shutil
from ..common import config
from ..common.engine import ensure_engine, missing_deps
from ..common.logs import get_logger
from ..common.paths import ensure_cache_dir
from ..common.result import EC, fail, ok
from . import wx_data_dir, wx_key

log = get_logger(__name__)

_SQLITE_HEADER = b"SQLite format 3\x00"
PAGE_SZ = 4096


def is_encrypted_db(path: str) -> bool:
    """非明文 SQLite 即视为加密库（微信库没有第三方格式）。"""
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return False
    if not head:
        return False
    return head != _SQLITE_HEADER


def _iter_db_files(db_storage: str):
    for root, _dirs, files in os.walk(db_storage):
        for name in sorted(files):
            if not name.endswith(".db"):
                continue
            yield os.path.join(root, name)


def decrypt_db(src_path: str, dst_path: str, key: bytes = None,
               on_log=None) -> dict:
    """解密单个库。``key`` 为空时按 salt / 相对路径自动解析。"""
    if not os.path.isfile(src_path):
        return fail(EC.ERR_NO_DB_DIR, f"源文件不存在: {src_path}")
    if not is_encrypted_db(src_path):
        os.makedirs(os.path.dirname(os.path.abspath(dst_path)), exist_ok=True)
        shutil.copy2(src_path, dst_path)
        return ok(f"已是明文，直接复制: {os.path.basename(src_path)}", {"dst": dst_path})

    deps = missing_deps()
    if deps:
        return fail(EC.ERR_NO_DEPS, f"缺少依赖: {', '.join(deps)}")

    if key is None:
        key = wx_key.resolve_for(src_path)
    if key is None:
        return fail(EC.ERR_NO_KEYS,
                    f"没有匹配 {os.path.basename(src_path)} 的密钥（salt 不匹配）")

    ensure_engine()
    from engine.decrypt import decrypt_database
    os.makedirs(os.path.dirname(os.path.abspath(dst_path)), exist_ok=True)
    emit = on_log or (lambda m: None)
    import time
    t0 = time.time()
    size_mb = round(os.path.getsize(src_path) / 1024 / 1024, 1)
    log.info("解密 %s (%.1fMB) -> %s", os.path.basename(src_path), size_mb, dst_path)
    try:
        good = decrypt_database(src_path, dst_path, key, print_fn=emit)
    except Exception as e:
        log.exception("解密异常 %s", src_path)
        return fail(EC.ERR_DECRYPT, f"解密异常 {os.path.basename(src_path)}: {e}")
    if not good or not os.path.isfile(dst_path):
        log.error("解密失败 %s", src_path)
        return fail(EC.ERR_DECRYPT, f"解密失败: {os.path.basename(src_path)}")
    if is_encrypted_db(dst_path):
        log.error("解密产物仍是加密的: %s", dst_path)
        return fail(EC.ERR_DECRYPT, f"解密产物仍是加密的: {dst_path}")
    log.info("解密完成 %s 耗时 %.1fs", os.path.basename(src_path), time.time() - t0)
    return ok(f"解密成功: {os.path.basename(src_path)}", {"dst": dst_path})


def decrypt_tree(db_storage: str, out_dir: str, skip_existing: bool = True,
                 on_progress=None, on_log=None) -> dict:
    """把整个 db_storage 解密到 out_dir（保持相对目录结构）。

    返回 ``data = {out_dir, decrypted, copied, skipped, failed: [...]}``。
    """
    if not os.path.isdir(db_storage):
        return fail(EC.ERR_NO_DB_DIR, f"数据目录不存在: {db_storage}")
    deps = missing_deps()
    if deps:
        return fail(EC.ERR_NO_DEPS, f"缺少依赖: {', '.join(deps)}")

    # 缺密钥就先补一次（整棵树只补一次，不是每个库都补）。
    # 场景：微信重建了库 → salt 变了 → keys.json 里没有 → 相关库全部解密失败。
    # 这是 monitor/解密链路唯一的自救机会；提取失败也继续，能解几个算几个。
    try:
        kr = wx_key.ensure(db_storage, auto_extract=True)
        if kr.get("data", {}).get("extracted"):
            log.info("解密前自动补取了密钥: %s", kr.get("message"))
    except Exception as e:
        log.warning("解密前补密钥失败（继续尝试解密）: %s", e)

    files = list(_iter_db_files(db_storage))
    if not files:
        return fail(EC.ERR_NO_WECHAT_DATA, f"目录下没有 .db 文件: {db_storage}")
    log.info("开始解密整棵目录: %s (%d 个库) -> %s", db_storage, len(files), out_dir)

    stats = {"out_dir": out_dir, "decrypted": 0, "copied": 0,
             "skipped": 0, "failed": []}
    total = len(files)
    for i, src in enumerate(files, 1):
        rel = os.path.relpath(src, db_storage)
        dst = os.path.join(out_dir, rel)
        if on_progress:
            on_progress(f"{rel}", i / total)
        if skip_existing and os.path.isfile(dst) and not is_encrypted_db(dst):
            # 源比目标新才重解（监听场景：微信每 ~10s checkpoint 一次，
            # 只重解变化的那几个库，避免每次全量 20 个库重解）
            try:
                if os.path.getmtime(src) <= os.path.getmtime(dst) + 0.5:
                    stats["skipped"] += 1
                    continue
            except OSError:
                pass
        if not is_encrypted_db(src):
            r = decrypt_db(src, dst)
            stats["copied" if r["ok"] else "failed"] += 1 if r["ok"] else 0
            if not r["ok"]:
                stats["failed"].append({"file": rel, "reason": r["message"]})
            continue
        key = wx_key.resolve_for(src)
        if key is None:
            stats["failed"].append({"file": rel, "reason": "无匹配密钥（salt 不在密钥表里）"})
            continue
        r = decrypt_db(src, dst, key=key, on_log=on_log)
        if r["ok"]:
            stats["decrypted"] += 1
        else:
            stats["failed"].append({"file": rel, "reason": r["message"]})

    data = stats
    log.info("解密统计: 解密=%d 复制=%d 跳过=%d 失败=%d",
             stats["decrypted"], stats["copied"], stats["skipped"], len(stats["failed"]))
    for f in stats["failed"][:10]:
        log.warning("解密失败: %s (%s)", f["file"], f["reason"])
    if stats["failed"]:
        # 只要 message/*.db 与 contact/contact.db 都成了，就算成功但带警告
        critical = [f for f in stats["failed"]
                    if f["file"].startswith(("message\\message_", "message/message_",
                                             "contact\\contact.db", "contact/contact.db"))]
        if critical and not stats["decrypted"] and not stats["copied"]:
            return fail(EC.ERR_DECRYPT,
                        f"关键库解密失败: {critical[0]['reason']}", data)
        return ok(f"解密完成（{stats['decrypted']} 个解密 / {stats['copied']} 个复制 / "
                  f"{len(stats['failed'])} 个失败）", data)
    return ok(f"解密完成（{stats['decrypted']} 个解密 / {stats['copied']} 个复制 / "
              f"{stats['skipped']} 个已存在跳过）", data)


def _max_mtime(root: str) -> float:
    """目录下 `.db` 文件的最新修改时间（不含 -wal/-shm）。"""
    newest = 0.0
    if not os.path.isdir(root):
        return 0.0
    for base, _dirs, files in os.walk(root):
        for name in files:
            if not name.endswith(".db"):
                continue
            try:
                newest = max(newest, os.path.getmtime(os.path.join(base, name)))
            except OSError:
                pass
    return newest


def needs_refresh(db_storage: str, out_dir: str) -> bool:
    """消息库是否比已解密的副本新（= 需要重新解密）。

    只看 ``message/*.db``：微信把新消息先写 WAL，checkpoint 后才落到主库；
    主库 mtime 变了才说明有新消息可读。不刷新就会一直读到旧副本，表现为
    「刚发的消息解析不到」。这里只做 stat 比较，很便宜。
    """
    src = _max_mtime(os.path.join(db_storage, "message"))
    dst = _max_mtime(os.path.join(out_dir, "message"))
    if not dst:
        return True
    return src > dst + 0.5


def default_out_dir(db_storage: str) -> str:
    """默认解密输出目录：``%TEMP%/wechat_ctrl/decrypted/<wxid>``。

    聊天记录的真源是微信自己的数据目录；这里只是"能被 sqlite 读"的中间产物，
    所以放系统临时目录，不占项目 ``data/``。
    """
    wxid = os.path.basename(os.path.dirname(os.path.abspath(db_storage))) or "wechat"
    return ensure_cache_dir("decrypted", wxid)


def ensure_decrypted(db_storage: str, out_dir: str = None, force: bool = False,
                     on_progress=None, on_log=None) -> dict:
    """确保有可解析的明文目录：已有且完整就复用，否则解密。

    Args:
        force: True 时**无条件重新解密**（用于拿到最新消息——微信会先写 WAL，
               不强制刷新就会一直读到缓存的旧副本）。
    """
    info = wx_data_dir.classify(db_storage)
    if "error" in info:
        return fail(EC.ERR_NO_WECHAT_DATA, info["error"])

    if info.get("decrypted"):
        log.info("目录已是明文: %s", info["db_path"])
        return ok(f"目录已是明文，无需解密: {info['db_path']}",
                  {"out_dir": info["db_path"], "reused": True})

    out = out_dir or default_out_dir(info["db_path"])
    if not force and os.path.isdir(out) and needs_refresh(info["db_path"], out):
        log.info("源库比缓存新，自动重新解密（只重解变化的库）: %s", out)
    r = decrypt_tree(info["db_path"], out, skip_existing=not force,
                     on_progress=on_progress, on_log=on_log)
    if not r["ok"]:
        return r
    r["data"]["out_dir"] = out
    r["data"]["reused"] = False
    r["data"]["wxid"] = info.get("wxid")
    # 记下用过的数据目录（会出现在 config.json 的 db_dirs 里，下次自动定位）。
    # 用 wx_data_dir.remember 而不是直接 save_db_keys：那里已经做了
    # 「不在列表才写」的判断，语义也更明确。
    wx_data_dir.remember(info["db_path"])
    return r
