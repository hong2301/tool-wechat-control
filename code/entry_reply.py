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
from code.reply import panel  # noqa: E402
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

    # 启动自检：peer 不在 mesh 上**只告警，不退出**。
    #
    # 开机时 remote-pi broker 常常比我们起得晚，那一刻 list_peers() 是空的。
    # 原来这里 return 2 → reply 开机直接死，表现成「监听在跑、回复没人」，
    # 本机 2026-11-30 就这样瘫了 25 分钟（日志里有「可用地址：(空)」）。
    #
    # reply_once 每轮都会重新 resolve_addr（peer 列表有 10 秒 TTL 缓存），
    # broker 一上线就自动恢复，所以这里继续跑是对的。
    chk = check_peer()
    if chk.get("ok"):
        log.info("AI peer: %s（配置目标 %s）", chk["addr"], chk["target"])
    else:
        log.warning("AI peer 暂不可用：%s", chk.get("error"))
        log.warning("继续运行，每轮会重试；mesh 上线后自动恢复")
    # 回复控制台（白名单 + 每个会话的概率），跟着回复模块一起起
    try:
        from code.common.config import load_reply_config
        pc = (load_reply_config().get("panel") or {})
        if pc.get("enabled", True):
            panel.start_in_thread(pc.get("host") or panel.DEFAULT_HOST,
                                  int(pc.get("port") or panel.DEFAULT_PORT))
    except Exception:
        log.exception("回复控制台启动失败（不影响回复）")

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
