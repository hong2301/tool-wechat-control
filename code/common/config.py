# -*- coding: utf-8 -*-
"""配置存取（放个人目录，跟机器走）。

文件
----
``config.json``  一般配置
``keys.json``    数据库密钥：``db_keys``（相对路径 → hex）、``db_keys_by_salt``
                 （salt → hex）、``db_dirs``（用过的 db_storage）
``points.json``  微信窗口点位（本机分辨率相关，留给以后的自动化回复）

密钥文件是**敏感**的：不进 git、不贴输出、不外传。

兼容
----
首次使用时如果本机已有老版本 ``code/vendor/.wechat_exp_config.json``，
会把它里面的密钥并进来（只读老文件，不删不改）。
"""

from __future__ import annotations

import json
import os
import time
from typing import Optional

from .paths import (
    config_dir, ensure_config_dir, legacy_config_files, data_dir,
)

DEFAULT_CONFIG = {
    # 输出根目录；null = <项目>/data
    "output_dir": None,
    # 默认导出格式：json / jsonl / csv / xlsx
    "default_format": "json",
    # 解析时解析 XML 富媒体（图片/文件/链接/引用）
    "parse_xml": True,
    # 解析时把媒体文件路径转绝对路径
    "resolve_media": True,
    # 非空时所有 CLI 输出都用这个账号的 wxid
    "default_wxid": None,
}

_CONFIG_FILE = "config.json"
_KEYS_FILE = "keys.json"
_POINTS_FILE = "points.json"


# ---------------------------------------------------------------------------
# 通用 JSON 读写
# ---------------------------------------------------------------------------
def _load_json(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save_json(path: str, obj) -> None:
    ensure_config_dir()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def config_path() -> str:
    return os.path.join(config_dir(), _CONFIG_FILE)


def keys_path() -> str:
    return os.path.join(config_dir(), _KEYS_FILE)


def points_path() -> str:
    return os.path.join(config_dir(), _POINTS_FILE)


# ---------------------------------------------------------------------------
# 一般配置
# ---------------------------------------------------------------------------
def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(_load_json(config_path(), {}) or {})
    return cfg


def update_config(**kwargs) -> dict:
    cfg = load_config()
    cfg.update({k: v for k, v in kwargs.items() if v is not None or k in DEFAULT_CONFIG})
    _save_json(config_path(), cfg)
    return cfg


def output_root() -> str:
    """导出/备份的默认根目录（项目 data/，可被配置覆盖）。"""
    cfg = load_config()
    root = cfg.get("output_dir") or data_dir()
    os.makedirs(root, exist_ok=True)
    return root


# ---------------------------------------------------------------------------
# 密钥
# ---------------------------------------------------------------------------
def _empty_key_store() -> dict:
    return {"db_keys": {}, "db_keys_by_salt": {}, "db_dirs": [], "updated_at": None}


def load_key_store() -> dict:
    """读密钥库；本机没有时从老配置迁移（只读老文件）。"""
    p = keys_path()
    if os.path.isfile(p):
        store = _empty_key_store()
        data = _load_json(p, {}) or {}
        store["db_keys"] = dict(data.get("db_keys") or {})
        store["db_keys_by_salt"] = dict(data.get("db_keys_by_salt") or {})
        store["db_dirs"] = list(data.get("db_dirs") or data.get("_db_dirs") or [])
        store["updated_at"] = data.get("updated_at")
        return store
    return import_legacy_keys()


def import_legacy_keys() -> dict:
    """从老配置里把密钥并到个人目录，返回迁移后的 store。"""
    store = _empty_key_store()
    imported = 0
    for path in legacy_config_files():
        data = _load_json(path, None)
        if not isinstance(data, dict):
            continue
        for k, v in (data.get("db_keys") or {}).items():
            if isinstance(v, dict):
                v = v.get("enc_key")
            if isinstance(v, str) and len(v) == 64 and k not in store["db_keys"]:
                store["db_keys"][str(k)] = v
                imported += 1
        for k, v in (data.get("db_keys_by_salt") or {}).items():
            if isinstance(v, str) and len(v) == 64 and k not in store["db_keys_by_salt"]:
                store["db_keys_by_salt"][str(k)] = v
                imported += 1
        for d in (data.get("_db_dirs") or []) + ([data["_db_dir"]] if data.get("_db_dir") else []):
            if d and d not in store["db_dirs"]:
                store["db_dirs"].append(d)
    if imported:
        store["updated_at"] = _now()
        _save_json(keys_path(), store)
    return store


def save_key_store(store: dict) -> None:
    store = dict(store or {})
    store["updated_at"] = _now()
    _save_json(keys_path(), store)


def get_db_keys() -> dict:
    """``{相对路径: hex}``（相对 db_storage，双反斜杠）。"""
    return load_key_store()["db_keys"]


def get_db_keys_by_salt() -> dict:
    """``{salt_hex: hex}`` —— 多账号同名库靠它区分。"""
    return load_key_store()["db_keys_by_salt"]


def save_db_keys(db_keys: dict, salt_keys: dict = None, db_dir: str = None) -> dict:
    """合并写入（只增不改），返回新的 store。"""
    store = load_key_store()
    for k, v in (db_keys or {}).items():
        if isinstance(v, str) and len(v) == 64:
            store["db_keys"][str(k)] = v
    for k, v in (salt_keys or {}).items():
        if k and isinstance(v, str) and len(v) == 64:
            store["db_keys_by_salt"][str(k)] = v
    if db_dir and db_dir not in store["db_dirs"]:
        store["db_dirs"].append(str(db_dir))
    save_key_store(store)
    return store


def has_keys() -> bool:
    store = load_key_store()
    return bool(store["db_keys"] or store["db_keys_by_salt"])


def key_summary() -> dict:
    store = load_key_store()
    return {
        "keys_path": keys_path(),
        "db_keys": len(store["db_keys"]),
        "salt_keys": len(store["db_keys_by_salt"]),
        "db_dirs": store["db_dirs"],
        "updated_at": store["updated_at"],
    }


# ---------------------------------------------------------------------------
# 点位（本机专属，留给以后的自动化回复）
# ---------------------------------------------------------------------------
def load_points() -> dict:
    return _load_json(points_path(), {}) or {}


def save_points(points: dict) -> None:
    _save_json(points_path(), points)


def get_point(name: str) -> Optional[dict]:
    p = load_points().get(name)
    if isinstance(p, dict) and "x" in p and "y" in p:
        return p
    return None


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")
