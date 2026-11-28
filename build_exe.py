# -*- coding: utf-8 -*-
"""打包单文件 exe（放在项目根）：python build_exe.py

产物：
    wechat_ctrl.exe        项目根，直接双击/命令行使用
    build/                 中间文件（可删）

打包内容：
    code/                  本项目的 common / atom / func / cli
    code/vendor/src        解析引擎（engine/, backup/, key_scan, chat_list）
    pycryptodome / zstandard / openpyxl / blackboxprotobuf / flask / keystone

运行时约定（exe 模式）：
    - 配置/密钥/点位仍在 ~/.wechat_controller/（跟机器走，不进 exe）
    - data/ 和 log/ 在 exe 所在目录（paths.py 的 FROZEN 分支）
    - 引擎从 exe 内解包的 vendor_src 加载
"""

from __future__ import annotations

import os
import shutil
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.join(ROOT, "code")
VENDOR = os.path.join(CODE, "vendor", "src")
ENTRY = os.path.join(CODE, "cli.py")
BUILD = os.path.join(ROOT, "build")
NAME = "wechat_ctrl"


def build(mode: str = "onefile") -> int:
    if not os.path.isfile(ENTRY):
        print(f"入口不存在: {ENTRY}")
        return 1
    if not os.path.isdir(VENDOR):
        print(f"引擎目录不存在: {VENDOR}")
        return 1

    try:
        import PyInstaller.__main__
    except ImportError:
        print("缺少 pyinstaller，先执行: python -m pip install pyinstaller keystone-engine")
        return 1

    onefile = mode != "onedir"
    out_name = NAME
    args = [
        ENTRY,
        "--name", out_name,
        *(["--onefile"] if onefile else ["--onedir"]),
        "--console",
        "--noconfirm",
        "--clean",
        "--distpath", os.path.join(BUILD, "dist"),
        "--workpath", os.path.join(BUILD, "work"),
        "--specpath", BUILD,
        "--paths", ROOT,
        "--paths", VENDOR,
        # 引擎随 exe 走（frozen 后 paths.py 从 _MEIPASS/vendor_src 加载）
        "--add-data", f"{VENDOR}{os.pathsep}vendor_src",
        # 引擎模块（大多在函数内 import，静态分析看不到）
        "--collect-submodules", "engine",
        "--collect-submodules", "backup",
        "--hidden-import", "key_scan",
        "--hidden-import", "chat_list",
        # 第三方（函数内 import 的必须显式列）
        "--hidden-import", "Crypto",
        "--hidden-import", "Crypto.Cipher.AES",
        "--hidden-import", "zstandard",
        "--hidden-import", "blackboxprotobuf",
        "--hidden-import", "openpyxl",
        "--hidden-import", "flask",
        "--hidden-import", "requests",
        "--hidden-import", "keystone",
        # 浏览器测试台（Flask）只在源码跑，exe 里不带
        "--exclude-module", "code.web",
        "--exclude-module", "code.web.server",
        "--exclude-module", "flask",
    ]

    print("PyInstaller 参数:\n  " + "\n  ".join(args))
    PyInstaller.__main__.run(args)

    if onefile:
        exe = os.path.join(BUILD, "dist", f"{out_name}.exe")
        target = os.path.join(ROOT, f"{NAME}.exe")
        if not os.path.isfile(exe):
            print(f"打包失败，未生成: {exe}")
            return 1
        shutil.copy2(exe, target)
        size = os.path.getsize(target) / 1024 / 1024
        print(f"\n完成: {target}  ({size:.1f} MB)")
        print("启动会有 1.5~2s 解包开销；要快用: python build_exe.py onedir")
        return 0

    # onedir：整个目录放到项目根（启动不用解包，快很多）
    src_dir = os.path.join(BUILD, "dist", out_name)
    dst_dir = os.path.join(ROOT, "wechat_ctrl_dir")
    if not os.path.isdir(src_dir):
        print(f"打包失败，未生成目录: {src_dir}")
        return 1
    if os.path.isdir(dst_dir):
        shutil.rmtree(dst_dir)
    shutil.copytree(src_dir, dst_dir)
    size = sum(os.path.getsize(os.path.join(b, f))
               for b, _d, fs in os.walk(dst_dir) for f in fs) / 1024 / 1024
    print(f"\n完成: {dst_dir}  ({size:.1f} MB)")
    print(f"自检: .\\wechat_ctrl_dir\\{out_name}.exe status")
    return 0


if __name__ == "__main__":
    sys.exit(build(sys.argv[1] if len(sys.argv) > 1 else "onefile"))
