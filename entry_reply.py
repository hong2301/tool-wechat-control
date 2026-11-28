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
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from reply.service import reply_loop  # noqa: E402


def run() -> int:
    ap = argparse.ArgumentParser(prog="wechat_reply",
                                 description="常驻自动回复（只监听待回复列表）")
    ap.add_argument("--interval", type=int, default=1, help="轮询间隔秒（默认 1）")
    ap.add_argument("--dry-run", action="store_true", help="只生成不发送")
    ap.add_argument("--timeout", type=int, default=90, help="等 salingo 的秒数（默认 90）")
    ap.add_argument("--rules", help="规则文件路径（默认 reply/rules.json）")
    args = ap.parse_args()

    print(f"自动回复启动：interval={args.interval}s dry_run={args.dry_run} "
          f"timeout={args.timeout}s", flush=True)
    r = reply_loop(interval=args.interval, dry_run=args.dry_run,
                   rules_path=args.rules, timeout_ms=args.timeout * 1000)
    print(f"结束：{r.get('rounds')} 轮，处理 {len(r.get('handled') or [])} 个", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(run())
