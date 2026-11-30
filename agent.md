# 微信控制器 · agent 入口

只读地取本机微信的聊天记录：查状态、解密数据库、按联系人 / 时间 / 类型 / 关键词
解析消息并导出。**不做发消息、点窗口等客户端自动化**（那部分已移除）。

聊天记录始终在微信自己的目录（如 `D:/xwechat_files/<wxid>/db_storage`）；
本工具只读，不会把记录搬进 `data/`。

## 目录

```
agent.md         本文件
code/            代码（common 公共层 / atom 原子函数 / func 功能函数 / cli.py）
  vendor/src/    从上游抽出来的解析引擎（解密 / zstd / 消息解码），当第三方库用
doc/             功能函数详细说明（需要精确参数时看）
data/            预留，现在不存东西（导出默认也放这里，仅在你要求时才产生）
log/             运行日志（自动创建）
```

## 功能函数

一个函数一个文件，都在 `code/func/`，CLI 一一对应。

```
status  info  list_chats  list_contacts  chat_detail
parse_database  query_contact  backup  decrypt_only
send_to  monitor
```

### `status()` — 状态总览

**场景**：开工前先确认微信开没开、登没登、当前是哪个账号、密钥齐不齐。

```bash
python code/cli.py status          # -v 同时看窗口列表
```

### `info()` — 库概况

**场景**：先看库里有多少会话、多少消息、数据到哪天。

```bash
python code/cli.py info
```

### `list_chats()` — 会话列表

**场景**：不知道准确名字或 `chat_id` 时先看这里。

```bash
python code/cli.py chats --filter 张
```

`chat_id`（如 `23066564255@chatroom`）是后面最精确的定位方式。

### `list_contacts()` — 联系人

**场景**：找没聊过天的人，或确认某个人的 wxid。

```bash
python code/cli.py contacts --filter 李
```

### `chat_detail()` — 会话详情

**场景**：确认群成员、群主，或核对会话身份。

```bash
python code/cli.py chat --chat 在五和🏡
```

### `parse_database()` — 解析（核心）

**场景**：几乎所有取聊天记录的需求都走这里。可组合：时间范围、会话、类型、
发送方、关键词、输出格式。

```bash
# 最近 7 天所有会话，最新 100 条，只看不落盘
python code/cli.py parse --from 7d --desc --limit 100 --no-write --json

# 某个客户半年对话，导 Excel
python code/cli.py parse --chat 张三 --from 2026-01-01 --to 2026-06-30 --format xlsx

# 只要 9 月的图片/文件/链接
python code/cli.py parse --chat 23066564255@chatroom \
    --from 2026-09-01 --to 2026-09-30 --types 3,6,49 --format csv

# 我发的、含"报价"的消息
python code/cli.py parse --from 2026-10-01 --to 2026-10-31 --sender __self__ --keyword 报价

# 每个会话单独一个文件
python code/cli.py parse --from 3d --format md --split
```

主要参数：

| 参数 | 说明 |
|---|---|
| `--source` | 数据目录 / 已解密目录 / 分片；省略自动定位微信库（必要时自动解密） |
| `--chat` | 会话：wxid / 显示名 / 备注；**省略 = 全部会话** |
| `--from` / `--to` | 时间范围（写法见下） |
| `--types` | `1` 文本 `3` 图片 `6` 文件 `34` 语音 `43` 视频 `47` 表情 `48` 位置 `49` 链接/小程序/引用/红包 |
| `--sender` | `__self__` 我 / `__sys__` 系统 / `__unknown__` 判不了 / 某人的 wxid |
| `--keyword` | 正文关键词（标题、描述也搜） |
| `--format` | `json`（默认，全字段）/ `jsonl` / `csv` / `tsv` / `xlsx` / `md` |
| `-o` | 输出目录，默认 `data/exports` |
| `--no-write` | 不写文件，数据只在返回里（配 `--json` 最方便） |
| `--limit` | **每个会话**最多多少条 |
| `--desc` | 最新在前 |
| `--split` | 多会话时每会话一个文件 |

### `query_contact()` — 按联系人

`parse --chat` 的等价写法，参数名用 `--contact`：

```bash
python code/cli.py query --contact 张三 --from 今天 --format csv
```

### `send_to()` — 给联系人/群聊发送文本或文件

**场景**：给指定的人/群发一条消息或一个文件。微信跑在隐藏桌面，全程不抢你的焦点。

```bash
python code/cli.py send --contact 在五和🏡 --text "你好"
python code/cli.py send --contact 张三 --file "D:/path/报价单.pdf"
python code/cli.py send --contact 张三 --text "资料发你了" --file "D:/path/a.pdf"
```

流程：窗口初始化（启动/登录/单窗口/右半屏）→ 加载聊天（点搜索框）→ 发文本 / 发文件。
原子函数：`wx_window` / `wx_chat` / `wx_reply` / `wx_file`（`code/atom/`）。

文件发送失败分几种：路径无效/文件不存在 → `ERR_FILE_SEND_FAILED`；
点「文件」按钮后没弹出选择器 → `ERR_NO_FILE_DIALOG`（点位不对，或微信弹了 Qt 自绘形态）；
已有别的可见窗口（比如残留的「选择文件」）→ `ERR_WX_MULTIPLE_WINDOWS`（先关掉它）。

### `monitor()` — 常驻监听，维护待回复会话列表

**场景**：后台常驻，找出「最近 5 分钟有新消息、且最后一句不是我」的会话，列为待回复。

```bash
python code/cli.py monitor                     # 每秒检查，只看最近 5 分钟
python code/cli.py monitor --self-name salingo  # 自己的微信名（默认 salingo）
python code/cli.py monitor --ttl 600            # 待回复超 10 分钟淘汰
python code/cli.py monitor --once               # 只跑一轮（测试）
```

- 输出：`data/pending_reply.csv`（`chat, last_time, status`）+ `data/reply_state.json`
- 状态：`pending`（待回复）/ `replying`（回复中）
- 进入条件：5 分钟内有新消息，且最后一句**不是**我发的
- 淘汰：进入列表超过 `--ttl`（默认 600 秒）自动移除
- 扫描时先排除 `replying`；没有新消息的会话跳过
- 低开销：每秒只 stat 源库，没变化不解析；不存消息内容（要回复时再翻库）
- 点位是**屏幕绝对坐标**（mouse_coords 读到的值），运行时自动转客户区

### `serve()` — 局域网测试页面

```bash
python code/cli.py serve --port 8765
# 浏览器/手机打开 http://<本机IP>:8765
```

页面里能点：状态、发文本/文件、待回复列表、监听开关、点位编辑，
以及**每个原子函数单独测试**（窗口初始化/加载聊天/回复文本/发送文件/点击/输入/回车/切桌面）。

AI 回复模块（还没做）从 `pending` 取会话 → `mark_replying()` → 回复 → `mark_done()`。

### `backup()` / `decrypt_only()` — 解密（一般不用手动调）

`parse` / `info` 会自动解密；只有想指定输出位置或单独提取密钥时才用。

```bash
python code/cli.py decrypt              # → %TEMP%/wechat_ctrl/decrypted/<wxid>
python code/cli.py decrypt -o D:/临时
python code/cli.py key extract          # 只提取密钥
```

## 自动化（逐步补齐）

自动化的前置检查直接用现有能力，不再单独封装：

```bash
python code/cli.py status     # 启动 + 登录 + 账号目录 + 主窗口
```

库调用：

```python
from code.atom import wx_process, wx_login
wx_process.check()            # 启动 + 主窗口句柄
wx_login.check()              # 是否登录 + 占用哪个 db_storage
wx_process.window_info(hwnd)  # 主窗口标题 / 矩形（定位、点击要用）
```

判定口径：**登录看数据目录是否被占用**，不是看窗口（停在扫码页时主窗口也在）。

## EXE（免 Python 环境）

有两个版本，命令与 `python code/cli.py` 完全一致：

| 路径 | 启动 | 说明 |
|---|---|---|
| `wechat_ctrl_dir/wechat_ctrl.exe` | **~0.8s** | 目录版，日常测试用 |
| `wechat_ctrl.exe` | ~2.8s | 单文件，方便拷到别的机器 |

```bash
./wechat_ctrl_dir/wechat_ctrl.exe status
./wechat_ctrl_dir/wechat_ctrl.exe parse --from 7d --desc --limit 50 --no-write
./wechat_ctrl_dir/wechat_ctrl.exe parse --chat 张三 --format xlsx
```

- 配置/密钥/点位仍在 `~/.wechat_controller/`（跟机器走）
- `data/`、`log/` 在 exe 同目录
- 单文件版每次启动都要解包约 2s（onefile 机制），所以日常用目录版
- 重新打包：`python build_exe.py`（单文件）或 `python build_exe.py onedir`（目录版）

## 产物 vs 运行：dist/ 只是构建产物

```
项目里的 dist/                 ← 构建产物（本尊），不直接运行
  ↓ deploy.ps1 / 手动拷
D:\Program Files\微信控制器\   ← 本机运行目录（exe + vbs + deploy.ps1）
C:\Program Files\微信控制器\   ← comet 的运行目录
  ↓ Run 键
wscript silent-start.vbs       ← 开机自启指向**运行目录**，不是 dist
```

**约定**：
- `dist/` 永远是"最新构建产物"，不直接跑（跑它会让数据/log 落在项目里）
- 运行目录放 `Program Files\微信控制器`，配置仍在 `~/.wechat_controller/`
- 换包 = 停进程 → 从 dist 拷到运行目录 → 起（`deploy.ps1` 干的就是这个）
- Run 键只指向运行目录

## 常驻服务（三个 exe）

```bash
dist/wechat_ctrl.exe ...       # 命令级（非常驻）
dist/wechat_monitor.exe        # 监听（常驻，1 秒一轮）
dist/wechat_reply.exe          # 自动回复（常驻，只监听待回复列表）
```

- 重新打包：`python code/build_exe.py all`（或 ctrl / monitor / reply 单个）
- 回复规则在 `~/.wechat_controller/reply.json`（白名单 / 群聊概率 / 提到必回 / 时间 / 频率 / peer 地址）
- 微信窗口停哪边：`config.json` 的 `window_side`（`right` 默认 / `left`）
- `wechat_reply.exe` 需要系统 node（peer-rpc 是 Node 脚本）


## 判断"该退出还是该降级"：这个失败会不会自己好？

出错时先问一句 **"等一会儿它会不会自己恢复？"**

| 会不会自己好 | 例子 | 该怎么处理 |
|---|---|---|
| **会** | broker 没起来（开机时晚几十秒）、网络抖动、文件被临时占用 | **探针 + 告警 + 重试**（软失败，别退出） |
| **不会** | 密钥永久不匹配、目录不存在、配置语法错 | **门槛 + 立即退出**（硬失败，别硬撑） |
| **可能** | salt 变了但密钥能重新提取 | **先尝试自愈（ensure/重试），失败再降级** |

实际踩过的例子：

- **`entry_reply` 的 peer 自检**把"broker 还没起"当成硬失败 → `return 2` → 开机时
  reply 直接死，监听还在跑但没人回复（本机瘫 25 分钟、comet 瘫 37 分钟）。
  **改成 warning + 继续运行**（`reply_once` 每轮会重新 resolve，broker 一上线就恢复）。
- **`decrypt_tree` 缺密钥**：先 `wx_key.ensure` 自愈，失败也继续"能解几个算几个"，
  而不是整棵树失败退出 —— 微信重建库导致 salt 变化时自动补上。

**关键区分**：「可靠的状态探针」和「硬性门槛」是两种用法。
把探针当门槛用，会把可恢复的软失败变成不可恢复的硬退出。

## 划界用「身份」，别用「时间」

判断「这条消息处理过没有」，用**时间戳边界**还是**身份记录**，稳定性差很多：

```
❌ 时间戳边界（since_ts = 上次处理到的时间）
   依赖"时间"这个维度 → 而时间有两个来源：
     我方回复的 ts（写入侧，落库有 12 秒延迟）
     上次处理的消息 ts（读取侧）
   两者不同步 → 边界会漂 → 要么漏、要么重复

✅ 身份记录（at_seen = 见过哪些具体的消息）
   key = chat_id:ts:正文前20字，是这条消息自己的身份
   不依赖任何时间同步 → 天然免疫延迟
```

**实际案例**（`reply/rules.py` 的 @ 去重）：先用了 `since_ts`，出现「同一群 38~51 秒
内连续回复」—— 因为回复落库前（~12 秒）旧的 @ 一直被重新扫到。改成 `at_seen`
表之后从根上绕开：**记录"我见过哪条消息"，不是"我处理到几点"**。

一句话：**用一个会漂移的标尺划界，就得处理漂移；记录具体对象，就不用。**

### 「处理不可靠」比「绕开不可靠」贵得多

同一个坑今天出现两次，形态不同但骨架一样：

```
① Test-Path 返回 false → 加 fallback 去处理它 → fallback 猜错 → 报假错误
② 时间戳会漂        → 加 since_ts 去补偿它   → 补偿边界不对 → @ 重复必回
```

**两次都是：先接受一个不可靠的东西 → 再为它写补偿 → 补偿本身成了新 bug 源。**

两次的正确解法都是**绕开不可靠的那一维**，而不是补偿它：

```
UNC 路径不可靠  → 不走 UNC，走 %TEMP% 中转（不补偿）
时间不可靠      → 不用时间划界，用身份记录（不补偿）
```

**所以遇到"某个东西不太可靠"时，先问：能不能不用它？** 能绕开就别补偿 ——
补偿逻辑要自己正确、还要被测试覆盖，代价远高于换个维度。

### 母题：错误信息是线索，不是结论

上面这些坑有一个共同的上游 —— **报错信息经常指向错的地方**：

```
Copy-Item 失败   → 报「MD5 对不上」
UNC 不可达       → 报「Z 盘不存在」
chcp 不对        → 报「不是内部或外部命令」
done 提前推进    → 报「消息不见了」
```

**五条里有五条，报错信息都指错了地方。** 所以排查的第一步永远是不相信报错信息：

```
不信 MD5 对上就以为拷成功      → 回读文件大小 / mtime
不信 netstat 有监听就以为服务好 → 查日志心跳
不信 at_seen 不存在就是 bug     → 查代码的创建条件
```

**做法**：报错只是"哪里疼"，不是"哪坏了"。先找一个**独立于报错信息的证据**
（产物、日志、状态文件、跑一次单测），再判断。

### 更深一层：「符合预期」的信息同样不能信

**真正的坑不是"不知道要验证"，是"验证只在结果意外时触发"。**

实际对比（同一天、同一个人）：

```
deploy.ps1 输出 "OK: 三个 exe 全部 MATCH"
  → 符合预期 → 信了，跳过验证 → 服务其实没起来，挂了 45 分钟

reply.exe MD5 显示旧值
  → 不符合预期 → 查了第二遍 → 发现是自己查早了（deploy 还没跑完）
```

**区别只在于"那个信息符不符合预期"。** 而今天的坑**大多藏在符合预期的那一侧**：

```
MATCH 是对的，但服务没起
HTTP 200 是对的，但推理一直是 0
netstat 有监听是对的，但日志早停了
```

**所以：越是"看起来正常"的地方，越值得花一次确认。**

为什么今天特别容易踩：这一轮所有东西都是

```
跨机器（sun / comet / 共享盘）    → 我看到的不一定是对面看到的
跨进程（monitor / reply / pi）    → 我读到的状态可能已被覆盖
跨用户（普通权限 / 提权）          → 同一路径在两个身份下不同
跨时间（落库 12s / 冷却 10s / TTL 60s）→ 我读到的是某一刻的快照
```

这四个"跨"都会让"我看到的就是真的"失效。母题不是新道理，是**新条件下旧道理变致命了**。

### 验证什么：锚定「动作的产物」，不是「动作的返回」

光说"要多验证"没用，得说清**验证什么**。判据是：**验证动作留下的痕迹，不是它报的结果**。

| 动作 | 验证什么 | 不要验证什么 |
|---|---|---|
| 拷文件 | `Get-FileHash`（源和目标同一个值） | 拷贝命令没报错 |
| 起服务 | 日志里有**这一轮**的启动行 | 进程存在 |
| 改配置 | 读回来字段值是我要的 | 写入成功 |
| 打补丁 | `grep` 新代码真在原文件里 | 脚本没报错 |
| 部署 exe | 进程 **PID 变了** + 文件 MD5 变了 | 脚本打印 "OK" |
| 写入 JSON 字段 | 重新 `json.load` 读出来对比 | `dump` 没抛异常 |

**共同点：动作的返回值只说明"我请求了"，动作的产物才说明"生效了"。**

### 让亲手做过的事重新变得可疑

「亲手做过」危险，是因为脑子里已经有一个"操作序列 + 预期结果"，之后看到什么都会
先跟它对齐，**对齐上就停止判断**。陌生代码反而没有这个包袱。

所以动完自己的东西后，刻意做一次**独立复核**（换个通道看同一个事实）：

```
改完代码  → 跑测试，不看 grep 结果      （grep 只会告诉你"字符串在"，不会告诉你逻辑对）
部署完    → 查进程 PID + 启动日志        （不看脚本的输出）
写完文件  → 重新读一遍做 diff            （不看 write 的返回值）
```

**越是自己刚动手的地方，越值得花一次确认。**

### 日志要留下能「形成反差」的对照项

只有"正常值"的日志，正常和不正常看起来一样。

```
只有「帧数在涨」        → 看不出问题（涨了 = 正常）
只有「推理=0」
「帧数在涨」+「推理=0」  → 反差立现：输入在动，产出是 0
```

所以心跳/监控日志里，**把"输入量"和"产出量"并列打出来**，比单独打任何一个都有用。

具体到「回复模块卡死」这种形态，判据是**不是**「pending 不为 0」（排队本身正常），
而是：

```
N = 本轮待回复数      M = 已回复数      K = 跳过数
健康：M + K == N                （每条都有结论）
卡死：N > 0 且 M + K 一直 == 0   （进来了但没人处理）
```

2026-11-30 早上 reply 卡住时就是 `pending=1 replying=0` 持续几十分钟 ——
按这个判据能自动发现。（**告警本身还没做**：等真出第二次再说，别为没复现的问题
先写功能。）

### 这四条都是「动手前多问一句」，不是「事后复盘」

| 坑 | 动手前的自问 |
|---|---|
| 分支走不到 | 这个条件在什么情况下为真？ |
| 软失败/硬失败 | 这个失败会自己好吗？ |
| 看不到 X | X 什么时候会被创建？ |
| 划界用身份 | 这个标尺会漂吗？ |

**复盘只能防同一件事，前置检查能防一类事。**

### 修法本身也要被验证

这轮 @ 去重经历了三轮：

```
1. 用户报「回复好频繁」
2. 定位到 _scan_tail 只以「我方消息」为界
3. 第一版修法：加 since_ts（对**现象**的修复）
4. 发现 since_ts 依赖「我方消息 ts」，而它落库延迟 → 边界会飘
5. 用户改方案：at_seen 表（对**根因**的修复）
6. 审查时又发现 hit_mode 漏赋值，补上
```

**第 4 步是转折点** —— 如果没有"验证修法本身可靠吗"这一步，会带着一个
"看起来修好了、但换个场景还会炸"的版本上线。

**流程**：先用最简单的方式修 → **验证这个修法本身可靠吗** → 不可靠就换维度。

## 「看不到 X」先查「X 什么时候会被创建」

看到某个字段/日志/文件"不存在或没变"，有三种可能，**不能直接当 bug 报**：

| # | 可能 | 例子 |
|---|---|---|
| ① | **创建条件没满足**（分支没走到） | `at_seen` / `retry` 都是「用到时才 setdefault」 |
| ② | 创建了但被覆盖/清掉 | `done` 被 monitor 内存副本覆盖 |
| ③ | 真的出问题 | 密钥缺失、目录不存在 |

**排查顺序**：

```
1. 看现象（字段缺失 / 日志没打 / 文件 mtime 没变）
2. 查代码「什么条件下才会这样」   ← 关键，别跳过
3. 再判断是正常还是异常
```

**不要**：看现象 → 凭经验推断 → 报 bug（会误报）。

实际撞过两次：

- `at_seen` 在另一台的 `reply_handled.json` 里不存在 → 一度怀疑 bug → 查代码确认是 `setdefault` 按需创建
- `keys.json` 的 mtime 一直变 → 以为是 extract 在跑 → 查代码才发现是 `save_db_keys({}, {}, db_dir)` 无条件写盘

## 一类反复出现的坑：「代码写对了，但它所在的分支永远走不到」

这一轮 comet 部署实测撞到三次，形态相同，都**不报错**：

| 现象 | 真因 |
|---|---|
| `reply.json` 的 `self_name` 怎么改都不生效 | `cli.py` 的 `--self-name` 默认值写死 `"salingo"`，`None` 才读配置 → 配置分支永远走不到 |
| 发送失败的消息永久丢失 | `finally` 里无条件 `mark_done(chat_id, last_ts)` → 失败分支的 `sent_ok` 判断被绕过 |
| `list_peers` 的缓存"加了但没生效" | 缓存写在「纯文本输出」那条 return 前，而实际走的是上面的 JSON 分支 return |

共同点：**写的时候看着对，跑起来是另一条路径**。

自查习惯（这轮真正抓出问题的方法）：
- **用实测数据验证，不要只读代码**（"第 2 次仍 129ms" 才发现缓存没生效）
- 每个 `return` / `continue` 前问一句：这里的副作用（写盘、清理、计数）是不是也应该在其他分支发生
- 默认值、兜底值、`or` 短路，都是「分支被绕过」的高发地

## 时间范围写法

`2026-09-30`（结束日自动含当天）｜`2026-09-30 14:30`｜`今天` `昨天` `前天`｜
`7d` `24h` `30m` `2w`｜Unix 时间戳｜省略 = 不限。

## 输出约定

- 每条消息带 `msg_id`（跨分片唯一）、`time`、`type_name`、
  `side`（`me`/`other`/`system`/`unknown`）、`sender`、`text`（可读文本）、
  `xml_parsed`（链接/文件/引用等结构化字段）、`media_info`（媒体路径与是否存在）。
- 表格类格式（csv/xlsx）的 `content` 列会自动换成可读的 `text`。
- 命令成功退出码 0、失败 1。
- `--json` 输出完整 `{ok, code, message, data}`，可放任意位置；`-v` 日志上屏。

## 路径与敏感

| 内容 | 位置 |
|---|---|
| 配置 / 密钥 / 点位 | `~/.wechat_controller/`（`keys.json` 敏感，别外传） |
| 解密副本（中间产物） | `%TEMP%/wechat_ctrl/decrypted/<wxid>`，可随时删 |
| 导出结果 | `data/exports`（`-o` 可改） |
| 日志 | `log/wechat_ctrl.log`（5MB×5 轮转）+ `log/runs.jsonl`（每次运行一行） |

日志里不写密钥，只有数量和前缀。

## 出问题

| 现象 | 处理 |
|---|---|
| `ERR_WECHAT_NOT_RUNNING` / `NOT_LOGGED_IN` | 启动微信 / 扫码登录 |
| `ERR_NO_KEYS` / `ERR_DECRYPT` | 确保微信已登录后 `python code/cli.py key extract` |
| `ERR_AMBIGUOUS_CONTACT` | 名字命中多个，用 `chats --filter` 找到 wxid 再传 |
| `ERR_NO_MESSAGES` | 时间范围内确实没有，或 `--types/--sender/--keyword` 过滤太狠 |
| 刚发的消息解析不到 | 微信约 10 秒才把消息 checkpoint 进主库；等一下再查，或 `--refresh` 强制重解 |
| `ERR_NO_DEPS` | `pip install pycryptodome zstandard` |
| `ERR_NO_ENGINE` | `code/vendor/src` 不在；或设 `WECHAT_EXP_SRC` |
| 其他 | 看 `log/wechat_ctrl.log`，错误码全表在 `doc/index.md` 末尾 |

## 扩展

新增能力时：原子函数放 `code/atom/`（一件事一个模块），功能函数放 `code/func/`（一个函数一个文件），
在 `code/cli.py` 挂命令。参数与返回的完整说明见 `doc/index.md`；
底层解密/解码能力在 `code/vendor/src`（从上游 wechat-exp 抽出来的 engine/ + backup/ + key_scan + chat_list），
通过 `code/common/engine.py` 注入使用。
