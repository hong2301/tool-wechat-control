# -*- coding: utf-8 -*-
"""打包 exe（三个独立程序）。

    python build_exe.py ctrl       # wechat_ctrl.exe    命令级（非常驻）
    python build_exe.py monitor    # wechat_monitor.exe 监听（常驻）
    python build_exe.py reply      # wechat_reply.exe   自动回复（常驻）
    python build_exe.py all        # 三个都打

    # 可选模式（默认 onefile）：onedir 启动更快
    python build_exe.py ctrl onedir

产物：``dist/``（onefile）或 ``dist/<name>_dir/``（onedir）。

用法::

    python code/build_exe.py all                # 打包三个，产物进 dist/
    python code/build_exe.py reply              # 单个

``dist/`` 是**构建产物仓库**（不运行），已跑着的 exe 在 Program Files，
所以打包不需要停服务。真正换包用 ``dist/deploy.ps1``。

``--stage`` 保留为兼容（行为和默认一样）。

打包约定：
    - code/ + code/vendor/src（解析引擎）随 exe 走
    - 命令级/监听 exe **不含** reply 和 web（Flask）
    - 回复 exe 额外带 code/reply/peer_rpc（Node 脚本，运行时需要系统 node）
    - 配置/密钥/点位仍在 ~/.wechat_controller/（不进 exe）
"""

from __future__ import annotations

import os
import shutil
import sys

# code/build_exe.py → code/ → 项目根
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODE = os.path.join(ROOT, "code")
VENDOR = os.path.join(CODE, "vendor", "src")
BUILD = os.path.join(ROOT, "build")
DIST = os.path.join(ROOT, "dist")

TARGETS = {
    "ctrl": {
        "entry": os.path.join(CODE, "cli.py"),
        "name": "wechat_ctrl",
        "data": [],
        "excludes": ["code.web", "code.web.server", "reply", "reply.service"],
    },
    "monitor": {
        "entry": os.path.join(CODE, "entry_monitor.py"),
        "name": "wechat_monitor",
        "data": [],
        "excludes": ["code.web", "code.web.server", "reply", "reply.service"],
    },
    "reply": {
        "entry": os.path.join(CODE, "entry_reply.py"),
        "name": "wechat_reply",
        "data": [os.path.join(CODE, "reply", "peer_rpc"),
                 os.path.join(CODE, "reply", "rules.json")],
        "excludes": ["code.web", "code.web.server"],
    },
}


def _sync_skill_package(ctrl_exe: str) -> None:
    """把 ``skill/`` + ctrl exe 同步成 ``dist/skill/``（技能包，整目录可分发）。

    ``skill/SKILL.md`` 是唯一源（git 管理）；``~/.pi/agent/skills/wechat-ctrl/``
    是部署产物。dist/skill/ 是两者之间的"打包快照"，comet 那边从这拷。
    """
    src_skill = os.path.join(ROOT, "skill")
    if not os.path.isdir(src_skill):
        print("WARN: 没有 skill/ 目录，跳过技能包同步")
        return
    dst_dir = os.path.join(DIST, "skill")
    os.makedirs(dst_dir, exist_ok=True)

    sk = os.path.join(src_skill, "SKILL.md")
    if os.path.isfile(sk):
        shutil.copy2(sk, os.path.join(dst_dir, "SKILL.md"))
    else:
        print("WARN: skill/SKILL.md 不存在")
    try:
        shutil.copy2(ctrl_exe, os.path.join(dst_dir, os.path.basename(ctrl_exe)))
    except (OSError, shutil.SameFileError) as e:
        print(f"WARN: 同步 ctrl 到技能包失败: {e}")
    print(f"技能包: {dst_dir}")


def build(target: str = "ctrl", mode: str = "onefile", deploy: bool = True) -> int:
    cfg = TARGETS.get(target)
    if not cfg:
        print(f"未知 target: {target}（可选 {', '.join(TARGETS)}）")
        return 1
    entry = cfg["entry"]
    if not os.path.isfile(entry):
        print(f"入口不存在: {entry}")
        return 1
    if not os.path.isdir(VENDOR):
        print(f"引擎目录不存在: {VENDOR}")
        return 1

    try:
        import PyInstaller.__main__
    except ImportError:
        print("缺少 pyinstaller: python -m pip install pyinstaller keystone-engine")
        return 1

    onefile = mode != "onedir"
    name = cfg["name"]
    args = [
        entry,
        "--name", name,
        *(["--onefile"] if onefile else ["--onedir"]),
        "--console",
        "--noconfirm",
        "--clean",
        "--distpath", os.path.join(BUILD, "dist", target),
        "--workpath", os.path.join(BUILD, "work", target),
        "--specpath", os.path.join(BUILD, target),
        "--paths", ROOT,
        "--paths", VENDOR,
        "--add-data", f"{VENDOR}{os.pathsep}vendor_src",
        "--collect-submodules", "engine",
        "--collect-submodules", "backup",
        "--hidden-import", "key_scan",
        "--hidden-import", "chat_list",
        "--hidden-import", "Crypto",
        "--hidden-import", "Crypto.Cipher.AES",
        "--hidden-import", "zstandard",
        "--hidden-import", "blackboxprotobuf",
        "--hidden-import", "openpyxl",
        "--hidden-import", "requests",
        "--hidden-import", "keystone",
    ]
    for d in cfg["data"]:
        if os.path.exists(d):
            args += ["--add-data", f"{d}{os.pathsep}{os.path.relpath(d, ROOT)}"]
    for m in cfg["excludes"]:
        args += ["--exclude-module", m]

    print(f"打包 {name}（{mode}）…")
    PyInstaller.__main__.run(args)

    if onefile:
        exe = os.path.join(BUILD, "dist", target, f"{name}.exe")
        if not os.path.isfile(exe):
            print(f"打包失败，未生成: {exe}")
            return 1
        size = os.path.getsize(exe) / 1024 / 1024
        # 总是同步到 dist/：dist 是构建产物仓库，**不运行**，不会被文件锁影响。
        # 部署到运行目录（Program Files）是 deploy.ps1 的事，build 不管。
        # （之前 --stage 跳过这一步，导致 dist 里留着旧包，comet 按 dist 装成了旧版）
        os.makedirs(DIST, exist_ok=True)
        dst = os.path.join(DIST, f"{name}.exe")
        try:
            shutil.copy2(exe, dst)
            print(f"完成: {dst} ({size:.1f} MB)")
        except PermissionError:
            print(f"WARN: dist 被占用，产物留在 {exe}")

        # ctrl 是 pi 技能的命令级 exe —— 顺带把 skill/ 同步成一份完整的技能包
        # （dist/skill/ = SKILL.md + wechat_ctrl.exe），给别人拷的时候直接整目录拿走。
        if target == "ctrl":
            _sync_skill_package(dst)
        return 0

    src_dir = os.path.join(BUILD, "dist", target, name)
    os.makedirs(DIST, exist_ok=True)
    dst_dir = os.path.join(DIST, f"{name}_dir")
    if not os.path.isdir(src_dir):
        print(f"打包失败，未生成目录: {src_dir}")
        return 1
    if os.path.isdir(dst_dir):
        shutil.rmtree(dst_dir)
    shutil.copytree(src_dir, dst_dir)
    size = sum(os.path.getsize(os.path.join(b, f))
               for b, _d, fs in os.walk(dst_dir) for f in fs) / 1024 / 1024
    print(f"完成: {dst_dir} ({size:.1f} MB)")
    return 0


def main() -> int:
    argv = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    deploy = "--stage" not in flags          # --stage = 只打包，不拷到 dist/
    target = argv[0] if argv else "ctrl"
    mode = argv[1] if len(argv) > 1 else "onefile"
    if target == "all":
        rc = 0
        for t, cfg in TARGETS.items():
            rc = build(t, mode, deploy=deploy) or rc
        return rc
    return build(target, mode, deploy=deploy)


if __name__ == "__main__":
    sys.exit(main())
