# -*- coding: utf-8 -*-
"""微信内存里 protobuf 消息记录的解析。

本机实测（微信 4.x / Weixin.exe）消息记录长这样（字段编号按实测）：

```

field 1 (varint)              # 记录序号 / id
field 2 (bytes)               # 消息包装
    .1 (varint) = 1           # 消息类型（1 = 文本）
    .2 (bytes)                # Message
        ..1 (bytes)           # 会话/发送者包装
            ...1 = "wxid_xxx" # 实际 wxid（单聊=对方，群聊=群 id）
        ..2 = "正文"           # 消息正文
        ..3 = 1               # 方向/状态（待进一步确认）
        ..4 = 1795942040      # 时间戳（秒）
        ..5 = 673977299       # 消息 id 低位
        ..6 = "<msgsource>…"  # 元信息 XML
field 3 (varint)
field 4 (varint)
```

用法::

    blobs = scan_records(mem)         # mem = 一段内存 bytes
    for r in blobs: print(r["ts"], r["text"])
"""

from __future__ import annotations

import time
from typing import Iterator, List, Optional


def read_varint(buf: bytes, i: int):
    v = 0
    shift = 0
    n = len(buf)
    while i < n:
        b = buf[i]
        i += 1
        v |= (b & 0x7F) << shift
        if not (b & 0x80):
            return v, i
        shift += 7
        if shift > 63:
            return None, i
    return None, i


def parse_fields(buf: bytes, start: int = 0, end: Optional[int] = None) -> List[tuple]:
    """解一层 protobuf → ``[(field_no, wire_type, value)]``。"""
    i = start
    end = len(buf) if end is None else min(end, len(buf))
    out: List[tuple] = []
    while i < end:
        key, i = read_varint(buf, i)
        if key is None:
            break
        fn, wt = key >> 3, key & 7
        if fn == 0:
            break
        if wt == 0:
            v, i = read_varint(buf, i)
            if v is None:
                break
            out.append((fn, wt, v))
        elif wt == 2:
            ln, i = read_varint(buf, i)
            if ln is None or i + ln > end:
                break
            out.append((fn, wt, buf[i:i + ln]))
            i += ln
        elif wt == 5:
            if i + 4 > end:
                break
            out.append((fn, wt, int.from_bytes(buf[i:i + 4], "little")))
            i += 4
        elif wt == 1:
            if i + 8 > end:
                break
            out.append((fn, wt, int.from_bytes(buf[i:i + 8], "little")))
            i += 8
        else:
            break
    return out


def _dig(fields: List[tuple], no: int):
    for fn, _wt, v in fields:
        if fn == no:
            return v
    return None


def parse_record(buf: bytes, start: int) -> Optional[dict]:
    """从 ``start`` 尝试解一条消息记录；不是消息返回 None。"""
    outer = parse_fields(buf, start)
    if not outer:
        return None
    wrapper = _dig(outer, 2)
    if not isinstance(wrapper, (bytes, bytearray)):
        return None
    w = parse_fields(bytes(wrapper))
    msg = _dig(w, 2)
    if not isinstance(msg, (bytes, bytearray)):
        return None
    m = parse_fields(bytes(msg))
    text_b = _dig(m, 2)
    if not isinstance(text_b, (bytes, bytearray)):
        return None
    try:
        text = bytes(text_b).decode("utf-8")
    except UnicodeDecodeError:
        return None
    ts = _dig(m, 4)
    if not isinstance(ts, int) or not (1_400_000_000 < ts < 2_100_000_000):
        return None
    chat = None
    chat_wrap = _dig(m, 1)
    if isinstance(chat_wrap, (bytes, bytearray)):
        inner = _dig(parse_fields(bytes(chat_wrap)), 1)
        if isinstance(inner, (bytes, bytearray)):
            try:
                chat = bytes(inner).decode("utf-8")
            except UnicodeDecodeError:
                chat = None
        elif isinstance(inner, str):
            chat = inner
    return {
        "start": start,
        "seq": _dig(outer, 1),
        "msg_type": _dig(w, 1),
        "chat_id": chat,
        "text": text,
        "status": _dig(m, 3),
        "ts": int(ts),
        "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(ts))),
        "msg_id": _dig(m, 5),
        "source": (lambda v: bytes(v).decode("utf-8", "replace")
                   if isinstance(v, (bytes, bytearray)) else None)(_dig(m, 6)),
    }


def scan_records(buf: bytes, base_addr: int = 0) -> List[dict]:
    """扫描一段内存，返回所有能解析的消息记录（按时间升序）。"""
    out: List[dict] = []
    n = len(buf)
    i = 0
    while i < n:
        # 记录头几乎总是 0x08（field1 varint），先按这个筛，能少试很多偏移
        if buf[i] != 0x08:
            i += 1
            continue
        rec = parse_record(buf, i)
        if rec:
            rec["addr"] = base_addr + i
            out.append(rec)
            # 记录之间通常有对齐填充，跳到下一个 0x08 附近继续找
            i += 16
        else:
            i += 1
    out.sort(key=lambda r: (r["ts"], r.get("msg_id") or 0))
    return out


def iter_records_in_region(winmem, pid: int, base: int, size: int,
                           chunk: int = 64 << 20) -> Iterator[dict]:
    """按块读区域并解析（区域可能几十 MB，分块避免一次性占用）。"""
    off = 0
    while off < size:
        n = min(chunk, size - off)
        data = winmem.read(pid, base + off, n)
        if not data:
            break
        for rec in scan_records(data, base + off):
            yield rec
        off += n
