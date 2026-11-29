# -*- coding: utf-8 -*-
"""连 salingo（remote-pi mesh 上的 AI peer），同步拿一条回复。

底层用克隆过来的 ``peer_rpc/peer-rpc.js``（Node），它是直连 broker 本地 IPC 的
同步 RPC：一次调用拿到对方这一轮的回答，不占任何 agent 的 turn。

    ask(text, context) → {"ok": bool, "text": str, "status": str, ...}

salingo 的边界（来自任务说明，别指望它记住上下文）：
- 只能收消息，不能主动 agent_send
- 只在 ``C:\\Users\\jiang\\workspace\\salingo`` 里活动
- 记忆是异步整理的，不是实时 → **一次对话的上下文必须由我们随消息传过去**
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from typing import Optional

from code.common.logs import get_logger

log = get_logger(__name__)

# 默认按**名字**匹配（@salingo），不写死机器路径：
# 本机是 C:\Users\jiang\workspace\salingo@salingo，
# comet 上是 comet-window:C:\Users\86150\workspace\salingo@salingo，
# 结尾都是 @salingo —— 配 @salingo 就两边都能跑。
DEFAULT_TARGET = "@salingo"
PEER_RPC_JS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "peer_rpc", "peer-rpc.js")
DEFAULT_TIMEOUT_MS = 150_000

# 后台跑（pythonw / 隐藏窗口）时，node 是控制台程序，不屏蔽就会闪一个终端
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0


def _run(cmd, **kw):
    """subprocess.run 的包装：Windows 上不弹控制台窗口。"""
    if _NO_WINDOW:
        kw.setdefault("creationflags", _NO_WINDOW)
    return subprocess.run(cmd, **kw)


def _peer_name(addr: str = None) -> str:
    """地址 → 名字（``<路径>@dobadoo`` → ``dobadoo``），日志用，别写死。"""
    try:
        a = str(addr or target_of()).strip()
    except Exception:
        a = str(addr or "")
    if "@" in a:
        return a.rsplit("@", 1)[-1] or a
    return a or "AI"


_AVAILABLE = None          # None = 还没检测过


def available(force: bool = False) -> bool:
    """node 和 peer-rpc.js 是否就绪（结果缓存）。

    每次问都起一个 ``node --version`` 子进程约 80ms，而「node 装没装」这种
    事实运行期间不会变。第一次检测后缓存，``force=True`` 可强制重检。
    """
    global _AVAILABLE
    if force or _AVAILABLE is None:
        if not os.path.isfile(PEER_RPC_JS):
            _AVAILABLE = False
        else:
            try:
                _run(["node", "--version"], capture_output=True, timeout=10)
                _AVAILABLE = True
            except (OSError, subprocess.SubprocessError):
                _AVAILABLE = False
        if not _AVAILABLE:
            log.warning("peer-rpc 不可用：node 或 %s 缺失", PEER_RPC_JS)
    return bool(_AVAILABLE)


_PEERS = {"at": 0.0, "list": []}
_PEERS_TTL = 10.0          # peer 上下线不频繁，10 秒缓存足够


def list_peers(timeout_s: int = 20, ttl: float = None) -> list:
    """列出当前 mesh 上的 peer 地址（带 TTL 缓存）。

    每次调用起一个 node 子进程约 120ms，而 peer 列表变化很慢 —— 缓存 10 秒。
    **空列表不缓存**：mesh 还没起来时查到空，缓存住会让之后 10 秒都判定
    「找不到 peer」。
    """
    global _PEERS
    now = time.time()
    if ttl is None:
        ttl = _PEERS_TTL
    if ttl > 0 and _PEERS["list"] and now - _PEERS["at"] < ttl:
        return list(_PEERS["list"])
    try:
        r = _run(["node", PEER_RPC_JS, "--list"],
                 capture_output=True, text=True, encoding="utf-8",
                 timeout=timeout_s)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("peer-rpc --list 失败: %s", e)
        return []
    for line in (r.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
                peers = data.get("peers") or []
                if peers:               # 空列表不缓存
                    _PEERS = {"at": now, "list": peers}
                return peers
            except ValueError:
                continue
    # 纯文本输出：一行一个地址
    peers = [x.strip() for x in (r.stdout or "").splitlines()
             if x.strip() and not x.startswith("{")]
    if peers:                       # 空列表不缓存（mesh 可能还没起来）
        _PEERS = {"at": now, "list": peers}
    return peers


class PeerNotFound(RuntimeError):
    def __init__(self, target: str, peers: list):
        self.target = target
        self.peers = peers
        super().__init__(
            "mesh 上找不到 peer「" + target + "」。可用地址："
            + "、".join(peers or ["(空)"]))


class PeerAmbiguous(RuntimeError):
    def __init__(self, target: str, hits: list):
        self.target = target
        self.hits = hits
        super().__init__(
            "「" + target + "」匹配到 " + str(len(hits))
            + " 个 peer，请写全地址：" + "、".join(hits))


def _match_peer(target: str, peers: list) -> str:
    """把配置里的目标解析成具体地址。

    - ``@name``：在 peers 里找唯一以它结尾的地址（0 个/多个都报错）
    - 其他：当成完整地址，必须**在 peers 里**（不在说明地址已失效）
    """
    target = str(target or "").strip()
    if not target:
        raise PeerNotFound(target, peers)
    if target.startswith("@"):
        hits = [p for p in peers if p.endswith(target)]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise PeerNotFound(target, peers)
        raise PeerAmbiguous(target, hits)
    if target in peers:
        return target
    raise PeerNotFound(target, peers)


def target_of(addr: str = None) -> str:
    """要连接的目标（原样，可能还是 @name）：显式 > 环境变量 > 配置 > 默认。"""
    if addr:
        return addr
    env = os.environ.get("WECHAT_REPLY_PEER")
    if env:
        return env
    try:
        from code.common.config import load_reply_config
        cfg = load_reply_config()
        if cfg.get("peer"):
            return cfg["peer"]
        # 注意：self_name 是**微信昵称**，不是 mesh 上的 agent 名（两者不同名），
        # 不能拿它拼 @ 地址；没配 peer 就用默认目标。
        return DEFAULT_TARGET
    except Exception:
        return DEFAULT_TARGET


def resolve_addr(addr: str = None) -> str:
    """解析成**具体地址**（会查 mesh 校验，失败抛 PeerNotFound/PeerAmbiguous）。"""
    return _match_peer(target_of(addr), list_peers())


def check_peer(addr: str = None) -> dict:
    """启动自检：目标在不在 mesh 上。

    Returns: ``{"ok": bool, "target", "addr", "peers", "error"}``
    """
    target = target_of(addr)
    peers = list_peers()
    try:
        return {"ok": True, "target": target, "addr": _match_peer(target, peers),
                "peers": peers}
    except (PeerNotFound, PeerAmbiguous) as e:
        return {"ok": False, "target": target, "peers": peers,
                "error": str(e)}


def ask(text: str,
        context: Optional[dict] = None,
        addr: str = None,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        probe: bool = True) -> dict:
    """给 salingo 发一条消息并同步等回复。

    Args:
        text: 要问它的内容（微信消息 + 上下文摘要，我来拼）
        context: 附加结构化上下文（会话名、是否群聊、最近几条历史）
        addr: peer 地址，默认 ``SALINGO_ADDR``
        timeout_ms: 等回复上限
        probe: 先探测 peer 是否存在（省得白等超时）

    Returns:
        ``{"ok": True, "text": "...", "status": "ok", "elapsed_ms": n}``
        ``{"ok": False, "status": "timeout|no_such_peer|error", ...}``
    """
    if not available():
        return {"ok": False, "status": "error",
                "error": f"peer-rpc 不可用（node 或 {PEER_RPC_JS} 缺失）"}

    body = {"text": text, "via": "wechat-reply", "expect_reply": True}
    if context:
        body["context"] = context

    cmd = ["node", PEER_RPC_JS, resolve_addr(addr),
           "--json-body", json.dumps(body, ensure_ascii=False),
           "--timeout", str(int(timeout_ms))]
    if not probe:
        cmd.append("--no-probe")

    try:
        r = _run(cmd, capture_output=True, text=True,
                 encoding="utf-8", errors="replace",
                 timeout=timeout_ms / 1000 + 30)
    except subprocess.TimeoutExpired:
        return {"ok": False, "status": "timeout", "error": "peer-rpc 超时"}
    except OSError as e:
        return {"ok": False, "status": "error", "error": str(e)}

    payload = None
    for line in (r.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                payload = json.loads(line)
                break
            except ValueError:
                continue
    if payload is None:
        return {"ok": False, "status": "error",
                "error": (r.stderr or r.stdout or "")[:400]}

    status = payload.get("status")
    if status != "ok":
        return {"ok": False, "status": status,
                "error": payload.get("error") or payload.get("hint") or "",
                "peers": payload.get("peers"),
                "elapsed_ms": payload.get("elapsed_ms")}

    reply = payload.get("reply") or {}
    reply_body = reply.get("body")
    # salingo 的 body 有时是「字符串化的 JSON」（如 '{"text":"喵…"}'），先解开
    if isinstance(reply_body, str) and reply_body.strip().startswith("{"):
        try:
            parsed = json.loads(reply_body)
            if isinstance(parsed, dict):
                reply_body = parsed
        except ValueError:
            pass
    if isinstance(reply_body, dict):
        reply_text = reply_body.get("text") or reply_body.get("content") or ""
        if not reply_text:
            reply_text = json.dumps(reply_body, ensure_ascii=False)
    else:
        reply_text = str(reply_body or "")

    log.info("%s 回复 %d 字（%.1fs）", _peer_name(addr), len(reply_text),
             (payload.get("elapsed_ms") or 0) / 1000)
    return {"ok": True, "status": "ok", "text": reply_text,
            "elapsed_ms": payload.get("elapsed_ms"),
            "sent_id": payload.get("sent_id"),
            "raw_body": reply_body}
