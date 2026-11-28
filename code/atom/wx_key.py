# -*- coding: utf-8 -*-
"""原子函数：数据库密钥（检查 / 解析 / 从微信进程提取）。

密钥按 **salt**（每个加密库 page1 的前 16 字节）存，salt 是文件级唯一标识：
不同账号都有 ``message/message_0.db``，只有 salt 能区分它们。相对路径表
（``db_keys``）作为兜底。

存储位置：``~/.wechat_controller/keys.json``（见 :mod:`common.config`）。

    status()            → 密钥库概况
    resolve_for(path)   → 某个库的 32 字节密钥 / None
    has_coverage(dir)   → 该目录下所有库是否都有密钥
    extract(db_dir)     → 调引擎从微信进程内存提取，并合并进个人配置
    ensure(db_dir)      → 有密钥就返回，没有就尝试提取
"""

from __future__ import annotations

import os
from typing import Optional

from ..common import config
from ..common.engine import ensure_engine, missing_deps
from ..common.logs import get_logger, mask_key, mask_salt
from ..common.result import EC, fail, ok

log = get_logger(__name__)

PAGE_SZ = 4096
SALT_SZ = 16


def status() -> dict:
    info = config.key_summary()
    info["has_keys"] = bool(info["db_keys"] or info["salt_keys"])
    info["missing_deps"] = missing_deps()
    return info


def _salts_of(db_dir: str) -> dict:
    """``{相对路径: salt_hex}``，只读每个库的第一页。"""
    out = {}
    for root, _dirs, files in os.walk(db_dir):
        for name in sorted(files):
            if not name.endswith(".db"):
                continue
            p = os.path.join(root, name)
            rel = os.path.relpath(p, db_dir)
            try:
                with open(p, "rb") as f:
                    page1 = f.read(SALT_SZ)
            except OSError:
                continue
            if len(page1) >= SALT_SZ:
                out[rel] = page1.hex()
    return out


def has_coverage(db_dir: str) -> bool:
    """该 db_storage 下所有 .db 的 salt 是否都已有密钥。"""
    salts = _salts_of(db_dir)
    if not salts:
        return False
    known = config.get_db_keys_by_salt()
    missing = [rel for rel, s in salts.items() if s not in known]
    if missing:
        log.info("密钥缺口 %d/%d 个库: %s", len(missing), len(salts), missing[:5])
    return not missing


def resolve_for(src_path: str) -> Optional[bytes]:
    """解析单个库文件的密钥；解析不到返回 None（不抛异常）。"""
    ensure_engine()
    from backup.decryptor import resolve_key_for
    keys = config.get_db_keys()
    salts = config.get_db_keys_by_salt()
    try:
        key = resolve_key_for(src_path, keys=keys, salt_keys=salts)
    except Exception as e:
        log.warning("密钥解析异常 %s: %s", os.path.basename(src_path), e)
        return None
    if key is None:
        log.debug("没有匹配密钥: %s", src_path)
    else:
        log.debug("密钥命中 %s (key=%s)", os.path.basename(src_path), mask_key(key.hex()))
    return key


def extract(db_dir: str, on_log=None) -> dict:
    """从微信进程内存提取密钥（微信必须正在运行且已登录）。

    成功后把结果**合并**进个人配置（只增不改），并返回新增条数。
    """
    if not db_dir or not os.path.isdir(db_dir):
        return fail(EC.ERR_NO_DB_DIR, f"数据目录不存在: {db_dir}")
    deps = missing_deps()
    if deps:
        return fail(EC.ERR_NO_DEPS,
                    f"缺少依赖 {', '.join(deps)}，无法提取/解密。"
                    f"请先 pip install {' '.join(deps)}")

    from . import wx_process
    if not wx_process.is_running():
        return fail(EC.ERR_WECHAT_NOT_RUNNING,
                    "微信未运行，无法从进程内存提取密钥。请先启动并登录微信。")

    ensure_engine()
    import key_scan

    log.info("开始从微信进程提取密钥: %s (已有 %d salt)", db_dir,
             len(config.get_db_keys_by_salt()))
    emit = on_log or (lambda m: None)
    try:
        key_map = key_scan.run_key_scan(db_dir, None,
                                        print_fn=emit,
                                        progress_fn=lambda pct, msg: emit(f"[{pct:3d}%] {msg}"))
    except Exception as e:
        return fail(EC.ERR_NO_KEYS, f"密钥提取失败: {e}")

    # 引擎把结果写进了它自己的配置文件；读回来合并到个人配置
    from engine.config_file import get_db_keys, get_db_keys_by_salt
    engine_keys = get_db_keys() or {}
    engine_salts = get_db_keys_by_salt() or {}
    before = config.key_summary()
    config.save_db_keys(engine_keys, engine_salts, db_dir=db_dir)
    after = config.key_summary()
    gained = (after["db_keys"] - before["db_keys"]) + (after["salt_keys"] - before["salt_keys"])

    data = {
        "extracted_salts": len(key_map or {}),
        "gained": gained,
        "keys_path": after["keys_path"],
        "has_coverage": has_coverage(db_dir),
    }
    if not key_map:
        return fail(EC.ERR_NO_KEYS, "未从微信进程提取到任何密钥", data)
    log.info("密钥提取完成: %d 个 salt，新增 %d 条", len(key_map), gained)
    return ok(f"提取到 {len(key_map)} 个密钥（新增 {gained} 条），已存入个人配置", data)


def ensure(db_dir: str, auto_extract: bool = True, on_log=None) -> dict:
    """确保该目录下的库能拿到密钥；没有就尝试提取。"""
    if has_coverage(db_dir):
        return ok("该目录下所有数据库都有密钥", {"has_coverage": True, "extracted": False})
    if not auto_extract:
        return fail(EC.ERR_NO_KEYS,
                    "缺少密钥（已关闭自动提取）。先运行 key extract，或确保微信已登录。")
    r = extract(db_dir, on_log=on_log)
    if r["ok"]:
        return r
    # 提取失败：如果只是部分缺失，也许已有的够用，交给调用方判断
    return r


def check() -> dict:
    """检查本地密钥库状态（不触发提取）。"""
    s = status()
    if s["has_keys"]:
        return ok(f"本地有 {s['db_keys']} 条路径密钥 / {s['salt_keys']} 条 salt 密钥", s)
    return fail(EC.ERR_NO_KEYS,
                "本地没有密钥。请确保微信已登录后运行 `python -m code.cli key extract`，"
                "解析时会自动尝试提取", s)
