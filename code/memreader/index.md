# code/memreader/ · 从微信进程内存读新消息（实验）

> **状态：实验分支 `feature/mem-reader`，未合入 main。**
> 目标：绕开「微信批量落盘 ~12 秒」，消息一进内存就读到，把端到端延迟从 21s 压到 9s。

## 为什么要做

实测（`dist/log` + 文件 mtime 采样）：

```
消息发出 → 磁盘上 0 变化 → +11.9s  contact/general/session 批量更新
                            +12.6s  message_0.db 批量更新（size 不变，页内追加）
```

微信把新消息攒在**进程内存**里，约 12 秒一次 flush 到 SQLite。落盘前磁盘上没有任何
半成品可读，所以「读库」这条路的天花板就是微信的 flush 周期。

而 `key_scan` 已经证明：**只读**（`ReadProcessMemory`）在这个进程上是可行的，微信不拦。

## 已确认的事实（本机实测）

| 事实 | 证据 |
|---|---|
| 消息文本在内存里是 **UTF-8 明文** | `MARKB9931` 等标记串扫到 62~118 处 |
| 主进程是 `Weixin.exe` 的 **PID 796**（5 个进程里只有它有） | 其余 4 个进程 0 命中 |
| 扫 342MB 可读私有内存约 **1.5 秒** | `winmem.scan(deadline_s=20)` |
| 内存里还散落 `wxid_qbqf205t7ujk12`（自己）、`wxid_isdsn6ni2p5g12`（对方） | 各自 1300+ 处，**不能单独当特征** |
| 附近有 `fa719ccef8,1795941883956,input_box_mic` 这类**埋点日志** | 逗号分隔、含毫秒时间戳和 UI 组件名 |

## 关键负面结论

**自己发的消息（`side=me`）在内存里找不到完整对象**：

- 文本命中 114 处
- 但「文本 + chat_id + 邻近时间戳」三者在同一 4KB 内的：**0 处**
- 已排除的候选（33 个页）全是 `coroutine-coroutine_22049`、`XFilesOfficeReader` 这类日志缓冲

**推断**：发送路径是「输入框文本 → 网络包 → SQLite」，中途没有构造"本地消息对象"；
接收路径才有（收包 → protobuf 解析 → Message 对象 → 写库 + UI）。

**所以下一步必须测「对方发来的消息」**——这是路线 A 能否成立的判据。

## 已解决：扫描速度

| 阶段 | 耗时 | 说明 |
|---|---|---|
| 全进程 342MB 逐字节扫 | 6~7 s | 不可用 |
| `scan_records` 改 anchor 定位 | **0.8 s** | `find(b"wxid_")` / `find(b"@chatroom")` 再往回 240 字节找记录头 |
| `discover()` 只记「含消息的区域」 | 0.8 s | 10 个区域 / 23.8MB |
| **`poll()` 只扫这 10 个区域** | **85 ms** | 可以 0.2 秒一轮 |

关键优化（`proto.scan_records`）：

```python
# 原来：逐字节扫（23.8MB → 3.1 秒）
i = 0
while i < n:
    if buf[i] != 0x08: i += 1; continue
    ...

# 现在：消息记录里必有 chat_id（wxid_xxx 或 xxx@chatroom）
for pat in (b"wxid_", b"@chatroom"):
    pos = buf.find(pat)              # C 实现，几 ms
    while pos >= 0:
        for off in range(max(0, pos-240), pos):   # 往回找记录头
            if buf[off] == 0x08 and parse_record(buf, off): ...
        pos = buf.find(pat, pos+1)
```

实测 4 个区域：2085ms → 35ms，**去重后结果完全一致（漏=0 多=0）**。

## 待验证（卡在这）

请对方（泰运长临 / 卷心菜）发一条**独特字符串**，例如 `RECVMARK1234`，然后：

```python
from code.memreader import winmem
hits = winmem.scan(796, [b"RECVMARK1234"])
# 对每个命中，看前后 4KB 里是否同时有：
#   - chat_id（wxid_isdsn6ni2p5g12）
#   - 时间戳（秒/毫秒，4/8 字节小端，±8 秒）
#   - sender wxid
```

- 三者齐 → 消息对象存在，可以继续定位结构（vtable / 字段偏移）
- 只有文本 → 接收路径也没有明文对象，路线 A 要换思路（protobuf 缓冲 / SQLite page cache）

## 目录

```
memreader/
└── winmem.py    只读内存的底层封装（枚举进程/区域、ReadProcessMemory、扫描、hexdump）
```

约定：
- **只读**：`PROCESS_VM_READ`，不 WriteProcessMemory、不挂调试器、不改任何字节
- 扫大进程要给 deadline（微信 342MB 全扫 ~1.5s）
- 跳过 `MEM_IMAGE` / `MEM_MAPPED`（模块映像和映射文件里不会有堆上的消息）

## 用法

```python
import sys
sys.path.insert(0, "D:/sun_space/library/chocolate_factory/tool/微信控制器")
from code.memreader import winmem

pids = winmem.pids_of("Weixin.exe")          # [(796, 'Weixin.exe'), ...]
hits = winmem.scan(796, [b"needle"])         # [(addr, needle), ...]
data = winmem.read(796, addr - 128, 512)
print(winmem.hexdump(data, addr - 128, mark=b"needle"))
```


---

## 最终结论（2026-11-29，实测后停止）

### 实测数据

一条测试消息（`MEMLIVE2024`）发出后扫全进程：

```
含该文本的内存区域：            27 个
其中能解析出「完整消息记录」：    1 个   ← 而且是 AI 的回复，不是用户原文
```

**关键事实**：
- 消息**文本**在内存里有大量副本（UI 缓存 / 日志 / 发送缓冲），27 个区域都有
- 但**结构化的消息记录**（`{chat_id, ts, msg_id, text}`）**生命周期极短**，用完就释放
- 能稳定留下完整记录的是**我们自己发出的消息**（触发 UI 重绘，存活更久）
- **对方发来的新消息，等 discover 的轮询打到它时，记录往往已经没了**

### 时序实测（内存 vs 数据库）

```
+27.0s  源库落盘（mtime 变）
+27.4s  解密库可读
+37.9s  内存看到（而且是 AI 的回复，不是原文）
```

**内存比数据库慢了 10.5 秒** —— 因为抓到的只是后来的回复记录。

### 性能这块是成功的（可复用）

| 项 | 结果 |
|---|---|
| `proto.scan_records` 改 anchor 定位 | 23.8MB 从 3.1s → **35ms**（40 倍） |
| `MemWatcher.discover()` | 11.5s → **0.8s** |
| `MemWatcher.poll()` | 3166ms → **85ms** |

**这部分代码保留**：将来若做内存 hook 或深度逆向（Qt model 的消息列表），解析器和扫描器能直接复用。

### 为什么停

| 目标 | 结果 |
|---|---|
| 扫描提速 | ✅ |
| 读到消息文本 | ✅ |
| **稳定拿到完整记录** | ❌ 窗口太短 |
| **比数据库快** | ❌ 实测慢 10.5s |

真正的零延迟只剩两条路，成本都远超收益：

1. **Hook 微信内存写入**（注入 DLL）—— 高风险、可能被检测/崩溃
2. **深度逆向聊天记录容器**（Qt model 里那个长期存在的消息列表）—— 几天到几周

### 决定

- **主链路继续用数据库**：10~12 秒落盘延迟可接受（真正影响体验的是 AI 的 8.7 秒）
- 内存方案**不进 main**，代码留分支备查
