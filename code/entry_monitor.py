# -*- coding: utf-8 -*-
"""常驻监听入口（打包成 wechat_monitor.exe）。

    wechat_monitor.exe --interval 1 --window 300

参数直接透传给 ``code.cli monitor``；不带参数时用默认值（1 秒 / 5 分钟）。
"""

import sys
import os

if __package__ in (None, ""):  # 直接运行时把项目根加进 sys.path
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from code.cli import main  # noqa: E402


def run() -> int:
    argv = sys.argv[1:]
    return main(["monitor"] + argv)


def _enable_dpi():
    try:
        from code.common import dpi as _dpi
        _dpi.enable()
    except Exception:
        pass


if __name__ == "__main__":
    _enable_dpi()
    sys.exit(run())
