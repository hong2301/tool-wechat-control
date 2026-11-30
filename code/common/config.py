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
    # 微信窗口初始化停在哪：right（默认）/ left（主屏左右半屏）
    "window_side": "right",
}

_CONFIG_FILE = "config.json"
_KEYS_FILE = "keys.json"
_POINTS_FILE = "points.json"
_REPLY_FILE = "reply.json"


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


def reply_config_path() -> str:
    return os.path.join(config_dir(), _REPLY_FILE)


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
    """导出/备份的默认根目录。

    优先用配置里的 ``output_dir``（支持 ``~`` 和 ``%VAR%``），否则用 exe 同目录的 ``data/``。
    **建议显式配一个**（比如 ``~/.wechat_controller/exports``），否则导出的文件会落在
    exe 所在目录 —— 技能目录 / Program Files 里出现 data/exports 就是这个原因。
    """
    cfg = load_config()
    raw = cfg.get("output_dir") or data_dir()
    root = os.path.expandvars(os.path.expanduser(str(raw)))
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
    """合并写入（只增不改）；**内容没变化就不写盘**。

    原来无条件 save，导致 keys.json 的 mtime 每轮都变、内容不变 ——
    排查时容易误以为「提取跑过了」。
    """
    store = load_key_store()
    changed = False
    for k, v in (db_keys or {}).items():
        if isinstance(v, str) and len(v) == 64:
            if store["db_keys"].get(str(k)) != v:
                store["db_keys"][str(k)] = v
                changed = True
    for k, v in (salt_keys or {}).items():
        if k and isinstance(v, str) and len(v) == 64:
            if store["db_keys_by_salt"].get(str(k)) != v:
                store["db_keys_by_salt"][str(k)] = v
                changed = True
    if db_dir and db_dir not in store["db_dirs"]:
        store["db_dirs"].append(str(db_dir))
        changed = True
    if changed:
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


# ---------------------------------------------------------------------------
# 回复模块配置（个人目录 reply.json）
# ---------------------------------------------------------------------------
REPLY_DEFAULTS = {
    "enabled": True,
    "self_name": "salingo",
    # 要连的 AI peer：@salingo = 按名字匹配（跨机通用）；
    # 也可写完整地址（<pc>:<cwd>@<name>）
    "peer": "@salingo",
    # 白名单：私聊必回 / 群聊提到必回、否则按概率
    "dm": [],
    "groups": [],
    # 两档参数：reply_defaults 按类型给默认，reply_overrides 每会话单独覆盖。
    # 三档概率 1.0 = 必回；覆盖只写要改的 key，其余继承 defaults（深合并一层）。
    "reply_defaults": {
        # 私聊没有 @；mention = 名字出现（等同群里的 @），默认必回
        "dm": {"at": 1.0, "mention": 1.0, "other": 1.0, "cooldown_seconds": 0},
        "group": {"at": 1.0, "mention": 0.3, "other": 0.1,
                  "cooldown_seconds": 10},
    },
    "reply_overrides": {},
    "max_age_minutes": 10,
    "skip_keywords": [
        "公众号", "服务号", "订阅号", "系统通知", "微信团队", "文件传输助手",
        "微信支付", "腾讯", "通知",
    ],
    "skip_chat_ids": [],
    # 回复控制台（随回复模块启动的网页；host=0.0.0.0 让局域网设备能开）
    "panel": {"enabled": True, "host": "0.0.0.0", "port": 8767, "links": []},
    "reply_if_last_is_me": False,
    # 问 AI 的最长等待（秒）。到点就放弃这一轮，避免整条循环卡死。
    # AI 有时思考很久，90 秒是折中值。
    "reply_timeout_seconds": 90,
    # agent_send 失败时用微信发这句兜底（B1），发完退出。
    # 留空字符串 = 不发，只退出。
    "fallback_ack": "（我这会儿有点卡，稍等一下）",
    # 聊天里的控制指令：命中关键词就直接改 reply_overrides，不经过 AI。
    # 群聊必须 @ 我 或 提到我名字；只有 owners 里说的才算。
    "preset_control": {
        "enabled": True,
        "max_age_minutes": 5,
        # 剔掉 @名/名字/标点后，控制词之外还允许剩几个字。
        # 1 = 「安静点吧」「你安静点」过得去，「我喜欢安静点」挡住。
        # 开了 llm 之后可以调大（语义由模型把关）。
        "max_extra_chars": 1,
        "keywords": {
            "mute": ["禁言", "闭嘴", "别说话", "安静"],
            "quiet": ["安静点", "安静一点", "不要那么吵", "少说点", "小声点"],
            "lively": ["热闹起来", "热闹点", "出来聊天", "多说点", "活跃点"],
        },
        # 关键词命中后再让小模型看一眼语义（关键词只懂字面：
        # 「安静点」和「安静的书店不错」在它眼里一样）。
        # 没配 api_key 就自动只用关键词。
        "llm": {
            "enabled": False,
            "api_base": "https://ark.cn-beijing.volces.com/api/v3",
            "model": "",
            "api_key": "",
            "timeout": 6,
            "max_tokens": 8,
        },
    },
}


def load_reply_config() -> dict:
    """读回复配置；首次从项目里的 reply/rules.json 迁移一份到个人目录。"""
    cfg = dict(REPLY_DEFAULTS)
    p = reply_config_path()
    if os.path.isfile(p):
        data = _load_json(p, {}) or {}
        cfg.update(data)
        return cfg

    # 首次：把项目里的 reply/rules.json 迁移过来（旧结构 whitelist.* 展平）
    legacy = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "reply", "rules.json")
    data = _load_json(legacy, None)
    if isinstance(data, dict):
        wl = data.get("whitelist") or {}
        if isinstance(wl, dict):
            if wl.get("dm"):
                cfg["dm"] = list(wl["dm"])
            if wl.get("groups"):
                cfg["groups"] = list(wl["groups"])
            if "group_reply_probability" in wl:
                # 旧结构：群聊概率 → 新结构的 reply_defaults.group.other
                dg = cfg["reply_defaults"]["group"]
                dg["other"] = wl["group_reply_probability"]
        for k in ("enabled", "self_name", "max_age_minutes", "skip_keywords",
                  "skip_chat_ids", "reply_if_last_is_me", "peer",
                  "reply_timeout_seconds", "fallback_ack",
                  "reply_defaults", "reply_overrides", "panel"):
            if k in data:
                cfg[k] = data[k]
    _save_json(p, cfg)
    return cfg


def save_reply_config(cfg: dict) -> dict:
    merged = load_reply_config()
    merged.update(cfg or {})
    _save_json(reply_config_path(), merged)
    return merged


def update_reply_config(**kwargs) -> dict:
    return save_reply_config(kwargs)


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")
