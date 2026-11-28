# -*- coding: utf-8 -*-
"""路径约定。

三个目录，职责互不重叠：

    code/   代码（原子函数 + 功能函数 + 公共层）
    doc/    文档
    data/   运行产出（解密库、导出文件）——可随时清空

**配置不放在项目里**：密钥、点位等跟「这台电脑」绑定的东西放个人目录
（默认 ``~/.wechat_controller``，可用环境变量 ``WECHAT_CTRL_HOME`` 改）。
这样项目目录可以整份复制/同步，不会把别的机器的点位和密钥带过去。

    ~/.wechat_controller/
    ├── config.json    # 一般配置（默认输出目录、导出格式……）
    ├── keys.json      # 数据库密钥（rel 表 + salt 表）
    └── points.json    # 本机微信窗口点位（留给以后自动化）
"""

from __future__ import annotations

import os
import sys

FROZEN = bool(getattr(sys, "frozen", False))
MEIPASS = getattr(sys, "_MEIPASS", "") if FROZEN else ""

# code/common/paths.py → code/ → 项目根（打包后 = exe 所在目录）
CODE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_ROOT = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(CODE_DIR)
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
DOC_DIR = os.path.join(PROJECT_ROOT, "doc")

CONFIG_DIR_ENV = "WECHAT_CTRL_HOME"
CONFIG_DIR_NAME = ".wechat_controller"


def config_dir() -> str:
    """配置目录（个人目录下，按机器区分）。"""
    from_env = os.environ.get(CONFIG_DIR_ENV)
    if from_env:
        return os.path.abspath(os.path.expanduser(from_env))
    home = os.path.expanduser("~")
    return os.path.join(home, CONFIG_DIR_NAME)


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def ensure_config_dir() -> str:
    return ensure_dir(config_dir())


def data_dir(*parts: str) -> str:
    """data/ 下的子路径（不自动创建）。"""
    p = os.path.join(DATA_DIR, *parts) if parts else DATA_DIR
    return p


def ensure_data_dir(*parts: str) -> str:
    return ensure_dir(data_dir(*parts))


def engine_candidates() -> list[str]:
    """解析引擎的候选目录，按优先级。

    默认用 ``code/vendor/src``（从上游 wechat-exp 抽出来的依赖）；完整上游
    目录只作为开发参考/兼容，不参与默认运行。
    """
    cands = []
    env = os.environ.get("WECHAT_EXP_SRC")
    if env:
        cands.append(os.path.abspath(os.path.expanduser(env)))
    if FROZEN and MEIPASS:
        cands.append(os.path.join(MEIPASS, "vendor_src"))
    cands.append(os.path.join(CODE_DIR, "vendor", "src"))
    cands.append(os.path.join(CODE_DIR, "wechat-exp", "src"))
    cands.append(os.path.join(PROJECT_ROOT, "wechat-exp", "src"))
    return cands


def legacy_config_files() -> list[str]:
    """老版本密钥配置（只读取，用来迁移到个人目录）。"""
    return [
        os.path.join(CODE_DIR, "vendor", ".wechat_exp_config.json"),
        os.path.join(CODE_DIR, "wechat-exp", ".wechat_exp_config.json"),
        os.path.join(PROJECT_ROOT, "wechat-exp", ".wechat_exp_config.json"),
        os.path.join(PROJECT_ROOT, ".wechat_exp_config.json"),
    ]


def rel_to_project(path: str) -> str:
    try:
        return os.path.relpath(os.path.abspath(path), PROJECT_ROOT)
    except ValueError:
        return os.path.abspath(path)


# ---------------------------------------------------------------------------
# 临时缓存（解密出来的库副本放这里，**不进 data/**）
# ---------------------------------------------------------------------------
#
# 聊天记录本身的真源永远是微信自己的数据目录（如
# ``D:\\xwechat_files\\<wxid>\\db_storage``）。解析前需要把 SQLCipher 解成明文，
# 那份**中间产物**只放系统临时目录，不往项目里存——否则 data/ 会堆出几 GB
# 的聊天记录副本，既冗余又敏感。
CACHE_DIR_NAME = "wechat_ctrl"


def cache_dir(*parts: str) -> str:
    """系统临时目录下的工作区（默认 ``%TEMP%/wechat_ctrl``）。"""
    import tempfile
    root = os.path.join(tempfile.gettempdir(), CACHE_DIR_NAME)
    return os.path.join(root, *parts) if parts else root


def ensure_cache_dir(*parts: str) -> str:
    return ensure_dir(cache_dir(*parts))
