# -*- coding: utf-8 -*-
"""内存消息监控：先发现「哪些内存区域里有消息记录」，之后只盯这几个区域。

为什么不能每轮全扫：

    微信主进程 342MB 可读内存 / 413 个区域
    全扫一轮 ≈ 6~7 秒（实测）
    → 新消息在内存里只停留很短时间，全扫会直接错过

实测含消息的区域很小：

    0x020E8470C000  +1.6MB   ← 接收缓存（35 条消息）
    0x020EF136F000  +1.29MB  ← 发送缓冲（15 条）

所以：discover() 全扫一次拿到区域列表，poll() 只读这几个区域（~0.2 秒/轮）。
区域失效（微信重新分配内存）时自动重新 discover。
"""

from __future__ import annotations

import time
from typing import Dict, List, Optional, Tuple

from . import proto, winmem


class MemWatcher:
    """盯住「含消息记录的内存区域」，返回新出现的消息。

    用法::

        w = MemWatcher(pid=796)
        w.discover()                 # 全扫一次（约 6 秒）
        while True:
            for rec in w.poll():     # 只扫已知区域（约 0.2 秒）
                print(rec["time"], rec["chat_id"], rec["text"])
            time.sleep(1)
    """

    def __init__(self, pid: int,
                 max_region: int = 32 << 20,
                 min_region: int = 64 << 10):
        self.pid = pid
        self.max_region = max_region      # 太大的区域（堆主块）扫描太慢，跳过
        self.min_region = min_region      # 太小的区域不会有完整消息
        self.regions: List[dict] = []     # [{base, size}]
        self._seen: Dict[Tuple[str, int, int], float] = {}   # (chat, ts, msg_id) -> 首次看到时间
        self.last_discover = 0.0
        self.stats = {"discover": 0, "polls": 0, "reads_ok": 0, "reads_fail": 0}

    # -- 发现 -------------------------------------------------------------
    def discover(self, deadline_s: float = 30.0) -> List[dict]:
        """全扫一遍，找出所有含消息记录的区域。"""
        t0 = time.time()
        found = []
        for rg in winmem.regions(self.pid):
            if not (self.min_region <= rg["size"] <= self.max_region):
                continue
            if time.time() - t0 > deadline_s:
                break
            data = winmem.read(self.pid, rg["base"], rg["size"])
            if not data:
                continue
            # 先做便宜的预筛：消息记录里必有这两个片段
            if b"\x0a" not in data or b"wxid_" not in data:
                continue
            if proto.scan_records(data, rg["base"]):
                found.append({"base": rg["base"], "size": rg["size"]})
        self.regions = found
        self.last_discover = time.time()
        self.stats["discover"] += 1
        return found

    # -- 轮询 -------------------------------------------------------------
    def poll(self, rescan_if_dead: bool = True) -> List[dict]:
        """扫一遍已知区域，返回**之前没见过**的消息记录。"""
        if not self.regions:
            if rescan_if_dead:
                self.discover()
            if not self.regions:
                return []
        self.stats["polls"] += 1
        out: List[dict] = []
        dead = 0
        for rg in self.regions:
            data = winmem.read(self.pid, rg["base"], rg["size"])
            if not data:
                dead += 1
                self.stats["reads_fail"] += 1
                continue
            self.stats["reads_ok"] += 1
            for rec in proto.scan_records(data, rg["base"]):
                key = (rec["chat_id"], rec["ts"], rec.get("msg_id") or 0)
                if key in self._seen:
                    continue
                self._seen[key] = time.time()
                out.append(rec)
        # 区域全失效（微信重分配了内存）→ 重新发现
        if dead and dead == len(self.regions) and rescan_if_dead:
            self.regions = []
            self.discover()
        out.sort(key=lambda r: (r["ts"], r.get("msg_id") or 0))
        return out

    # -- 维护 -------------------------------------------------------------
    def prune(self, keep_seconds: float = 3600) -> int:
        """丢掉太老的去重记录（默认保留 1 小时）。"""
        now = time.time()
        old = [k for k, t in self._seen.items() if now - t > keep_seconds]
        for k in old:
            self._seen.pop(k, None)
        return len(old)

    def info(self) -> dict:
        return {
            "pid": self.pid,
            "regions": len(self.regions),
            "region_mb": round(sum(r["size"] for r in self.regions) / 1024 / 1024, 2),
            "seen": len(self._seen),
            "stats": dict(self.stats),
        }


def watch_demo(pid: int, seconds: float = 30) -> None:
    """演示：发现 + 轮询，把新消息打到 stdout（调试用）。"""
    w = MemWatcher(pid)
    print(f"[discover] 全扫中（可能要 5~10 秒）…")
    t0 = time.time()
    regs = w.discover()
    print(f"[discover] {len(regs)} 个区域 / "
          f"{sum(r['size'] for r in regs)/1024/1024:.1f}MB / {time.time()-t0:.1f}s")
    for r in regs:
        print(f"   0x{r['base']:012X}  {r['size']/1024/1024:.2f}MB")

    end = time.time() + seconds
    rounds = 0
    while time.time() < end:
        rounds += 1
        t1 = time.time()
        new = w.poll()
        cost = (time.time() - t1) * 1000
        for rec in new:
            print(f"  [+{time.strftime('%H:%M:%S')}] {rec['chat_id']:<24} "
                  f"{rec['text'][:40]!r}")
        if rounds % 20 == 1:
            print(f"  第 {rounds} 轮 {cost:.0f}ms {w.info()}")
        time.sleep(0.5)
    print(f"[done] {rounds} 轮, {w.info()}")


if __name__ == "__main__":
    import sys
    pid = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    if not pid:
        procs = winmem.pids_of("Weixin.exe")
        # 主进程 = 内存最大的那个
        best, best_size = 0, 0
        for p, _n in procs:
            h = winmem.open_process(p)
            if not h:
                continue
            total = sum(r["size"] for r in winmem.regions(p, handle=h))
            winmem.close(h)
            if total > best_size:
                best, best_size = p, total
        pid = best
        print(f"主进程 PID={pid} ({best_size/1024/1024:.0f}MB)")
    watch_demo(pid, float(sys.argv[2]) if len(sys.argv) > 2 else 30)
