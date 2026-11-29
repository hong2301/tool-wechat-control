# -*- coding: utf-8 -*-
"""命令行入口。

    python -m code.cli <命令> [参数]

命令一览
--------
===================== ==================================================
status                微信状态（启动 / 登录 / 账号目录 / 密钥 / 引擎）
send                  给联系人/群聊发送文本或文件（隐藏桌面）
monitor               常驻监听 → 待回复会话列表 data/pending_reply.csv
serve                 局域网测试页面（浏览器/手机点按钮）
info                  库概况（分片 / 会话表 / 消息数 / 时间跨度）
chats                 会话列表
contacts              联系人列表
chat                  会话详情（群成员等）
key status            本地密钥库状态
key extract           从微信进程提取密钥
decrypt               解密整棵数据库目录（输出到临时目录）
parse                 解析指定数据库（时间范围 / 会话 / 类型 / 发送者）
query                 按联系人解析
config show           查看配置
config paths          打印所有路径
config set k=v        改配置
points show           查看本机点位（留给以后的自动化）
===================== ==================================================

通用开关（放在任意位置都行）
----------------------------
``--json``            输出完整结果结构（给 agent / 脚本用）
``-v/--verbose``      日志同时打到控制台
``--log-level LEVEL`` DEBUG / INFO / WARNING / ERROR

约定
----
- 成功退出码 0，失败 1。
- 每次运行都会写 ``log/runs.jsonl`` 一行摘要；详细过程在 ``log/wechat_ctrl.log``。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

# 保证 `python code/cli.py` 与 `python -m code.cli` 都能跑
if __package__ in (None, ""):  # pragma: no cover
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from code.common import config, logs  # noqa: E402
from code.common.paths import config_dir, data_dir  # noqa: E402
from code.common.result import EC  # noqa: E402

log = logs.get_logger("cli")

# 当前运行（main 里填）——写 logs/runs.jsonl 用
_RUN = {"command": None, "t0": time.time(), "params": {}}


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------
_SKIP_KEYS = {"windows", "data_dirs", "locked_dirs", "probe_errors", "sample", "messages"}


def _reconfigure_stdout():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _record(r: dict) -> None:
    logs.record_run(_RUN["command"] or "?", _RUN["params"], r,
                    time.time() - _RUN["t0"])
    if r.get("ok"):
        log.info("%s 成功: %s", _RUN["command"], r.get("message"))
    else:
        log.warning("%s 失败 [%s] %s", _RUN["command"], r.get("code"), r.get("message"))


def _print_result(r: dict, as_json: bool = False) -> int:
    code = 0 if r.get("ok") else 1
    if as_json:
        print(json.dumps(r, ensure_ascii=False, indent=2, default=str))
        _record(r)
        return code

    tag = "[OK]  " if r.get("ok") else "[FAIL]"
    print(f"{tag} {r.get('message')}")
    if not r.get("ok"):
        print(f"       code: {r.get('code')} ({EC.label(r.get('code') or '')})")

    data = r.get("data")
    if isinstance(data, dict):
        for k, v in data.items():
            if k in _SKIP_KEYS:
                continue
            if isinstance(v, (list, dict)):
                print(f"       {k}: {_brief(v)}")
            elif v is not None and v != "":
                print(f"       {k}: {v}")
    elif isinstance(data, (list, tuple)):
        print(f"       条数: {len(data)}")
    _record(r)
    return code


def _brief(v) -> str:
    if isinstance(v, list):
        if v and isinstance(v[0], dict):
            return f"{len(v)} 项（用 --json 看全部）"
        if len(v) > 4:
            return f"{len(v)} 项: " + ", ".join(str(x) for x in v[:2]) + " …（用 --json 看全部）"
        return ", ".join(str(x) for x in v)
    if isinstance(v, dict):
        return f"{len(v)} 个键（用 --json 看全部）"
    return str(v)


# ---------------------------------------------------------------------------
# 子命令
# ---------------------------------------------------------------------------
def cmd_status(a) -> int:
    from code.func import status
    return _print_result(status(verbose=a.verbose), a.json)


def cmd_info(a) -> int:
    from code.func import info
    return _print_result(info(a.source), a.json)


def cmd_chats(a) -> int:
    from code.func import list_chats
    r = list_chats(a.source, keyword=a.filter, limit=a.limit)
    if r["ok"] and not a.json:
        for c in r["data"]["chats"]:
            flag = "群" if c["is_group"] else "单"
            print(f"  [{flag}] {c['messages']:>7}  {c['name']}   ({c['chat_id']})")
        print(f"\n{r['message']}")
        _record(r)
        return 0
    return _print_result(r, a.json)


def cmd_contacts(a) -> int:
    from code.func import list_contacts
    r = list_contacts(a.source, keyword=a.filter, limit=a.limit)
    if r["ok"] and not a.json:
        for c in r["data"]["contacts"]:
            alias = f"  别名:{c['alias']}" if c.get("alias") else ""
            print(f"  {c['display_name']}   ({c['wxid']}){alias}")
        print(f"\n{r['message']}")
        _record(r)
        return 0
    return _print_result(r, a.json)


def cmd_chat(a) -> int:
    from code.func import chat_detail
    return _print_result(chat_detail(a.source, a.chat), a.json)


def cmd_key(a) -> int:
    from code.atom import wx_key
    if a.action == "status":
        return _print_result(wx_key.check(), a.json)
    if a.action == "extract":
        from code.atom import wx_data_dir
        r = wx_data_dir.resolve(a.db_dir)
        if not r["ok"]:
            return _print_result(r, a.json)
        db_path = r["data"]["db_path"]
        print(f"[1/2] 数据目录: {db_path}")
        print("[2/2] 从微信进程提取密钥……")
        out = wx_key.extract(db_path,
                             on_log=(lambda m: print("       " + m)) if not a.json else None)
        return _print_result(out, a.json)
    raise SystemExit(f"未知 action: {a.action}")


def cmd_decrypt(a) -> int:
    from code.func import backup

    def _p(detail, pct):
        if not a.json:
            sys.stdout.write(f"\r       {pct*100:5.1f}%  {detail[:60]:<60}")
            sys.stdout.flush()

    r = backup(a.source, wxid=a.wxid, out_dir=a.output,
               auto_extract_key=not a.no_extract, force=a.force, on_progress=_p)
    if not a.json:
        print()
    return _print_result(r, a.json)


def _parse_kwargs(a) -> dict:
    return {
        "source": a.source,
        "date_from": a.date_from,
        "date_to": a.date_to,
        "msg_types": a.types,
        "sender": a.sender,
        "keyword": a.keyword,
        "wxid": a.wxid,
        "fmt": a.format,
        "out_dir": a.output,
        "split": a.split,
        "write": not a.no_write,
        "limit": a.limit,
        "desc": a.desc,
        "refresh": a.refresh,
    }


def cmd_parse(a) -> int:
    from code.func import parse_database
    return _print_result(parse_database(chat=a.chat, **_parse_kwargs(a)), a.json)


def cmd_query(a) -> int:
    from code.func import query_contact
    return _print_result(query_contact(a.contact, **_parse_kwargs(a)), a.json)


def cmd_monitor(a) -> int:
    from code.func import monitor
    if not a.json:
        print(f"监听中… 间隔 {a.interval}s，窗口 {a.window}s，Ctrl+C 停止")
    r = monitor(interval=a.interval, window=a.window,
                out_path=a.out, state_path=a.state,
                self_name=a.self_name, pending_ttl=a.ttl,
                once=a.once,
                on_progress=None if a.json else (lambda info: print(
                    f"  第 {info['round']} 轮：新待回复 {info['touched']}，"
                    f"pending={info['pending']} replying={info['replying']} "
                    f"淘汰={info['expired']}")))
    return _print_result(r, a.json)


def cmd_serve(a) -> int:
    from code.web.server import serve
    import socket
    print(f"测试台已启动，局域网访问：http://<本机IP>:{a.port}")
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        print(f"  本机：http://{s.getsockname()[0]}:{a.port}")
        s.close()
    except Exception:
        pass
    print("Ctrl+C 停止")
    serve(host=a.host, port=a.port, debug=a.debug)
    return 0


def cmd_send(a) -> int:
    from code.func import send_file_to, send_text_to, send_to
    if a.text and a.file:
        r = send_to(a.contact, text=a.text, file_path=a.file)
    elif a.text:
        r = send_text_to(a.contact, a.text)
    elif a.file:
        r = send_file_to(a.contact, a.file)
    else:
        from code.common.result import fail
        r = fail("ERR_UNSUPPORTED", "至少提供 --text 或 --file 之一")
    return _print_result(r, a.json)


def cmd_config(a) -> int:
    if a.action == "show":
        cfg = config.load_config()
        if a.json:
            print(json.dumps(cfg, ensure_ascii=False, indent=2))
        else:
            print(f"配置文件: {config.config_path()}")
            for k, v in cfg.items():
                print(f"  {k} = {v}")
        return 0
    if a.action == "paths":
        print(json.dumps({
            "config_dir": config_dir(),
            "config_file": config.config_path(),
            "keys_file": config.keys_path(),
            "points_file": config.points_path(),
            "data_dir": data_dir(),
            "log_dir": logs.log_dir(),
        }, ensure_ascii=False, indent=2))
        return 0
    if a.action == "set":
        if not a.kv:
            raise SystemExit("用法: config set key=value [key=value ...]")
        updates = {}
        for pair in a.kv:
            if "=" not in pair:
                raise SystemExit(f"参数格式应为 key=value: {pair}")
            k, v = pair.split("=", 1)
            try:
                updates[k] = json.loads(v)
            except ValueError:
                updates[k] = v
        print(json.dumps(config.update_config(**updates), ensure_ascii=False, indent=2))
        return 0
    raise SystemExit(f"未知 action: {a.action}")


def cmd_points(a) -> int:
    if a.action == "show":
        pts = config.load_points()
        if a.json:
            print(json.dumps(pts, ensure_ascii=False, indent=2))
            return 0
        print(f"点位文件: {config.points_path()}")
        if not pts:
            print("  （空）—— 微信客户端自动化还没接入，点位先留位置")
        for name, p in pts.items():
            print(f"  {name}: {p}")
        return 0
    if a.action == "set":
        if not a.name or a.x is None or a.y is None:
            raise SystemExit("用法: points set --name search_box --x 100 --y 200")
        pts = config.load_points()
        pts[a.name] = {"x": a.x, "y": a.y}
        config.save_points(pts)
        print(f"已记录点位 {a.name} = ({a.x}, {a.y}) → {config.points_path()}")
        return 0
    raise SystemExit(f"未知 action: {a.action}")


# ---------------------------------------------------------------------------
# 参数
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m code.cli",
        description="微信数据读取：状态 / 解密 / 会话 / 解析（只读，不操作微信客户端）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例:\n"
               "  python -m code.cli status\n"
               "  python -m code.cli chats --filter 张\n"
               "  python -m code.cli parse --chat 张三 --from 2025-01-01 --to 2025-12-31\n"
               "  python -m code.cli parse --from 7d --format csv\n")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("status", help="微信状态总览")
    p.add_argument("-v", "--verbose", action="store_true", help="包含窗口列表")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("info", help="库概况")
    p.add_argument("--source", help="数据目录 / 已解密目录 / 分片文件")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("chats", help="会话列表")
    p.add_argument("--source")
    p.add_argument("--filter", help="按名字/wxid 过滤")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_chats)

    p = sub.add_parser("contacts", help="联系人列表")
    p.add_argument("--source")
    p.add_argument("--filter", help="按名字/wxid/备注/别名过滤")
    p.add_argument("--limit", type=int, default=200)
    p.set_defaults(func=cmd_contacts)

    p = sub.add_parser("chat", help="会话详情（群成员等）")
    p.add_argument("--source")
    p.add_argument("--chat", required=True, help="wxid / 显示名 / 备注")
    p.set_defaults(func=cmd_chat)

    p = sub.add_parser("key", help="密钥")
    p.add_argument("action", choices=["status", "extract"])
    p.add_argument("--db-dir", help="微信 db_storage（默认自动定位）")
    p.set_defaults(func=cmd_key)

    p = sub.add_parser("decrypt", help="解密数据库目录（输出到临时目录）")
    p.add_argument("--source", help="数据目录（默认自动定位）")
    p.add_argument("--wxid", help="多账号时指定")
    p.add_argument("-o", "--output", help="输出目录（默认 %%TEMP%%/wechat_ctrl/decrypted/<wxid>）")
    p.add_argument("--no-extract", action="store_true", help="不自动提取密钥")
    p.add_argument("--force", action="store_true", help="忽略已有明文副本，重新解密")
    p.set_defaults(func=cmd_decrypt)

    def add_parse_args(p, with_chat=True):
        if with_chat:
            p.add_argument("--chat", help="会话（wxid/显示名/备注）；省略=全部会话")
        else:
            p.add_argument("--contact", required=True, help="联系人（wxid/显示名/备注）")
        p.add_argument("--source", help="数据目录 / 已解密目录 / 分片文件")
        p.add_argument("--from", dest="date_from", metavar="起始",
                       help="起始时间：2025-01-01 / 2025-01-01 12:00 / 今天 / 7d / 时间戳")
        p.add_argument("--to", dest="date_to", metavar="截止", help="截止时间（含当天）")
        p.add_argument("--types", help="消息类型，逗号分隔：1,3,49")
        p.add_argument("--sender", help="__self__ / __sys__ / __unknown__ / 某个 wxid")
        p.add_argument("--keyword", help="正文关键词")
        p.add_argument("--wxid", help="本人账号（判断'我'；默认自动推断）")
        p.add_argument("--format", default="json",
                       choices=["json", "jsonl", "csv", "tsv", "xlsx", "md"])
        p.add_argument("-o", "--output", help="输出目录（默认 data/exports）")
        p.add_argument("--split", action="store_true", help="多会话时每会话一个文件")
        p.add_argument("--no-write", action="store_true", help="只返回数据，不写文件")
        p.add_argument("--limit", type=int, help="每个会话最多多少条")
        p.add_argument("--desc", action="store_true", help="最新在前")
        p.add_argument("--refresh", action="store_true",
                       help="强制重新解密（要读最新消息时用；默认复用缓存副本）")

    p = sub.add_parser("parse", help="解析指定数据库（时间范围）")
    add_parse_args(p, with_chat=True)
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser("query", help="按联系人解析")
    add_parse_args(p, with_chat=False)
    p.set_defaults(func=cmd_query)

    p = sub.add_parser("serve", help="启动局域网测试页面")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--debug", action="store_true")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("monitor", help="常驻监听新消息，写待回复 CSV")
    p.add_argument("--interval", type=float, default=0.3,
                   help="轮询间隔秒，支持小数（默认 0.3）")
    p.add_argument("--window", type=int, default=300, help="每次解析的时间窗口秒（默认 300=5分钟）")
    p.add_argument("--self-name", default=None,
                   help="自己的微信名，默认读 ~/.wechat_controller/reply.json 的 self_name")
    p.add_argument("--ttl", type=int, default=600,
                   help="待回复/回复中超过多少秒淘汰（默认 600=10分钟）")
    p.add_argument("--out", help="会话列表 CSV（默认 data/pending_reply.csv）")
    p.add_argument("--state", help="状态文件（默认 data/reply_state.json）")
    p.add_argument("--once", action="store_true", help="只跑一轮（测试）")
    p.set_defaults(func=cmd_monitor)

    p = sub.add_parser("send", help="给联系人/群聊发送文本或文件")
    p.add_argument("--contact", required=True, help="联系人或群聊名称")
    p.add_argument("--text", help="要发送的文字")
    p.add_argument("--file", help="要发送的文件绝对路径")
    p.set_defaults(func=cmd_send)

    p = sub.add_parser("config", help="配置")
    p.add_argument("action", choices=["show", "paths", "set"])
    p.add_argument("kv", nargs="*", help="set 用：key=value")
    p.set_defaults(func=cmd_config)

    p = sub.add_parser("points", help="本机点位（留给以后的自动化）")
    p.add_argument("action", choices=["show", "set"])
    p.add_argument("--name")
    p.add_argument("--x", type=int)
    p.add_argument("--y", type=int)
    p.set_defaults(func=cmd_points)

    p = sub.add_parser("dpi", help="屏幕 / 缩放 / DPI 感知自检（部署用）")
    p.set_defaults(func=cmd_dpi)

    return ap


def _extract_global_flags(argv):
    """把全局开关从任意位置摘出来（argparse 只认子命令前的全局参数）。"""
    as_json = "--json" in argv
    verbose = any(a in ("-v", "--verbose") for a in argv)
    level = None
    rest = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--json", "-v", "--verbose"):
            i += 1
            continue
        if a == "--log-level":
            level = argv[i + 1] if i + 1 < len(argv) else None
            i += 2
            continue
        if a.startswith("--log-level="):
            level = a.split("=", 1)[1]
            i += 1
            continue
        rest.append(a)
        i += 1
    return as_json, verbose, level, rest


def cmd_dpi(a):
    from code.func import screen_info
    return _print_result(screen_info(), getattr(a, "json", False))


def main(argv=None) -> int:
    _reconfigure_stdout()
    raw = list(sys.argv[1:] if argv is None else argv)
    # 无参数：打印帮助。双击 exe 时停住等回车，避免窗口一闪而过
    if not raw:
        build_parser().print_help()
        if getattr(sys, "frozen", False):
            try:
                input("\n按回车退出…")
            except (EOFError, KeyboardInterrupt):
                pass
        return 0
    as_json, verbose, level, argv = _extract_global_flags(raw)
    args = build_parser().parse_args(argv)
    args.json = as_json
    logs.setup(level=level, console=verbose)
    # 点位是物理像素：进程一启动就声明 DPI 感知，否则 125%/150% 下整体偏移
    from code.common import dpi as _dpi
    _dpi.enable()
    args.verbose = verbose or getattr(args, "verbose", False)

    _RUN["command"] = args.cmd
    _RUN["params"] = {k: v for k, v in vars(args).items()
                      if k not in ("func", "json", "verbose") and v not in (None, False, [], "")}
    _RUN["t0"] = time.time()
    log.debug("命令: %s 参数: %s", args.cmd, _RUN["params"])
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        print("\n[中断]")
        log.warning("用户中断: %s", args.cmd)
        return 130
    except SystemExit:
        raise
    except Exception as e:  # 最后一层兜底：不把 traceback 糊到用户脸上
        log.exception("未预期异常: %s", args.cmd)
        from code.common.result import fail
        r = fail(EC.ERR_INTERNAL, f"{type(e).__name__}: {e}")
        return _print_result(r, getattr(args, "json", False))


if __name__ == "__main__":
    sys.exit(main())
