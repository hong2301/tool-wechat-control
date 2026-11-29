# -*- coding: utf-8 -*-
"""常驻自动回复入口（打包成 wechat_reply.exe）。

    wechat_reply.exe                # 1 秒一轮，真发
    wechat_reply.exe --dry-run      # 只生成不发送
    wechat_reply.exe --timeout 90   # 等 salingo 的秒数

只监听「待回复列表」，不自己扫数据库（监听进程负责）。
"""

import argparse
import sys
import os

if __package__ in (None, ""):
    # code/entry_reply.py → 项目根（保证 import code.xxx 能用）
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from code.common.logs import get_logger  # noqa: E402
from code.reply.client import check_peer  # noqa: E402
from code.reply.service import reply_loop  # noqa: E402

log = get_logger(__name__)


def run() -> int:
    ap = argparse.ArgumentParser(prog="wechat_reply",
                                 description="常驻自动回复（只监听待回复列表）")
    ap.add_argument("--interval", type=float, default=0.2,
                    help="轮询间隔秒，支持小数（默认 0.2）")
    ap.add_argument("--dry-run", action="store_true", help="只生成不发送")
    ap.add_argument("--timeout", type=int, default=90, help="等 salingo 的秒数（默认 90）")
    ap.add_argument("--rules", help="规则文件（默认个人目录 reply.json）")
    args = ap.parse_args()

    # 启动自检：AI peer 必须在 mesh 上，否则立刻报错（别等发消息才失败）
    chk = check_peer()
    if not chk.get("ok"):
        log.error("AI peer 不可用：%s", chk.get("error"))
        return 2
    log.info("AI peer: %s（配置目标 %s）", chk["addr"], chk["target"])
    log.info("自动回复启动：interval=%ss dry_run=%s timeout=%ss",
             args.interval, args.dry_run, args.timeout)
    r = reply_loop(interval=args.interval, dry_run=args.dry_run,
                   rules_path=args.rules, timeout_ms=args.timeout * 1000)
    log.info("结束：%s 轮，处理 %s 个", r.get("rounds"),
             len(r.get("handled") or []))
    return 0


def _enable_dpi():
    try:
        from code.common import dpi as _dpi
        _dpi.enable()
    except Exception:
        pass


if __name__ == "__main__":
    _enable_dpi()
    sys.exit(run())
