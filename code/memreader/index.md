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
