# 功能函数详解

> 平时只需要看 `agent.md` 的速查表；这里给每个功能函数的完整参数、返回和场景，
> 需要精确控制时再读。

功能函数是**一个函数一个文件**，都在 `code/func/`；它们由 `code/atom/` 的原子函数组合而成
（开发细节看代码 docstring）。

统一返回：

```json
{"ok": true, "code": "OK", "message": "给人看的一句话", "data": { ... }}
```

失败时 `ok=false`、`code=ERR_*`、`message` 说明原因，`data` 里尽量带上下文。
错误码含义见本文末尾。

---

## 1. `status()` — 微信状态总览

**场景**：开工前先确认「微信在不在、登没登、几个账号、密钥齐不齐」，避免后面
的解析报一堆莫名其妙的错。

```python
from code.func import status
r = status(verbose=False)
```

| 参数 | 说明 |
|---|---|
| `verbose` | True 时 `data.windows` 带窗口列表（排查窗口问题用） |

返回 `data` 关键字段：

| 字段 | 含义 |
|---|---|
| `running` / `logged_in` | 进程在 / 真正登录（依据数据库是否被占用，不是看窗口） |
| `wxid` / `active_db_dir` | 当前登录账号、它正在用的 `db_storage` |
| `data_dirs` | 本机所有账号数据目录 |
| `decrypted_dirs` | 临时目录里已解密的副本 |
| `engine` | 解析引擎位置、缺哪些依赖 |
| `keys` | 密钥条数、配置文件位置 |
| `config_dir` / `output_root` | 个人配置目录、数据目录 |

CLI：

```bash
python code/cli.py status
python code/cli.py status -v
```

典型失败：`ERR_WECHAT_NOT_RUNNING`（没开）、`ERR_WECHAT_NOT_LOGGED_IN`（开了停在扫码页）。

---

## 2. `info()` — 库概况

**场景**：先看「库有多大、数据到哪天」，决定解析范围。

```bash
python code/cli.py info
```

库概况：分片数、会话表数、消息总数、时间跨度（不解全量消息，很快）。

```bash
python code/cli.py info
python code/cli.py info --source D:/xwechat_files/wxid_xxx/db_storage
```

返回 `data`：`shards` / `chat_tables` / `messages` / `first_time` / `last_time` /
`contact_db` / `session_db` / `decrypted_dir`。

## 3. `list_chats()` — 会话列表

**场景**：不知道准确名字或 `chat_id` 时先看这里。

有消息的会话，按消息条数降序。`keyword` 匹配显示名或 wxid。

```bash
python code/cli.py chats
python code/cli.py chats --filter 张 --limit 20
```

返回 `data.chats`：`[{chat_id, name, is_group, messages}]`。
**`chat_id` 就是后面 `--chat` 可以用的精确标识。**

## 4. `list_contacts()` — 联系人列表

**场景**：找没聊过天的人，或确认某个人的 wxid。

联系人（含没聊过天的）。`keyword` 匹配 wxid / 显示名 / 备注 / 昵称 / 微信号。

```bash
python code/cli.py contacts --filter 李
```

## 5. `chat_detail()` — 会话详情

**场景**：确认群成员、群主，或核对会话身份。

单个会话详情；群聊会带成员列表（`wxid` / 显示名 / 是否群主）。

```bash
python code/cli.py chat --chat 在五和🏡
```

同名/同备注匹配到多个时返回 `ERR_AMBIGUOUS_CONTACT`，用 wxid 再来一次。

---

## 6. `parse_database()` — 解析指定数据库（核心）

**场景**：几乎所有「把聊天记录取出来」的需求都走这里。

```python
from code.func import parse_database

r = parse_database(
    source=None,            # 数据目录 / 已解密目录 / 分片；省略=自动定位微信库
    chat=None,              # 会话：wxid / 显示名 / 备注；省略=全部会话
    date_from="2026-09-01", # 见下方时间写法
    date_to="2026-09-30",
    msg_types=None,         # "1,3,49" 只要文本+图片+链接
    sender=None,            # "__self__" / "__sys__" / "__unknown__" / 某个 wxid
    keyword=None,           # 正文关键词（含标题/描述）
    wxid=None,              # 本人账号；省略自动推断
    fmt="json",             # json / jsonl / csv / tsv / xlsx / md
    out_dir=None,           # 默认 data/exports
    split=False,            # 多会话时每会话一个文件
    write=True,             # False = 只返回数据不落盘
    limit=None,             # 每个会话最多多少条
    desc=False,             # True = 最新在前
)
```

### 时间写法

| 写法 | 含义 |
|---|---|
| `2026-09-30` | 那天 00:00:00；作为**结束**时自动含 23:59:59 |
| `2026-09-30 14:30` | 精确到分（也可到秒） |
| `今天` / `昨天` / `前天` | 本机自然日 |
| `7d` / `24h` / `30m` / `2w` | 从此刻往前推 |
| `1759200000` | Unix 秒（13 位毫秒也行） |
| 省略 | 不限 |

### 返回

`data` 关键字段：

| 字段 | 内容 |
|---|---|
| `wxid` | 本次用的本人账号 |
| `range` | 实际生效的时间范围 |
| `chats` | 每个会话：`chat_id` / `chat_name` / `count` / 首末时间 |
| `stats` | 总数、按类型分布、按发送方分布、首末时间、媒体文件命中数 |
| `outputs` | 导出文件路径（`write=True` 时） |
| `messages` | `write=False` 时是全量消息；否则只有前 20 条 |
| `sample` | 前 3 条，方便预览 |

单条消息的主要字段：

```json
{
  "msg_id": "wxid_xxx:230:1789901459",   // 跨分片唯一
  "time": "2026-09-20 18:50:59",
  "timestamp": 1789901459,
  "type": 1, "type_name": "文本",
  "side": "other", "sender": "小祖宗", "sender_wxid": null,
  "content": "下班了吗", "text": "下班了吗",
  "chat_id": "wxid_xxx", "chat_name": "小祖宗", "is_group": false,
  "xml_parsed": {}, "media_info": null
}
```

`side`：`me` 我 / `other` 对方 / `system` 系统提示 / `unknown` 判不了（不猜）。
链接、文件、图片等看 `text` 和 `xml_parsed`；媒体文件路径看 `media_info`。

### 常用组合

```bash
# 最近 7 天所有会话，最新 100 条，只看不落盘
python code/cli.py parse --from 7d --desc --limit 100 --no-write --json

# 某个客户半年的对话，导 Excel
python code/cli.py parse --chat 张三 --from 2026-01-01 --to 2026-06-30 --format xlsx

# 只要 9 月群里发的图片/文件/链接
python code/cli.py parse --chat 23066564255@chatroom --from 2026-09-01 --to 2026-09-30 \
    --types 3,6,49 --format csv -o D:/临时导出

# 我在 10 月说的话，找包含"报价"的
python code/cli.py parse --from 2026-10-01 --to 2026-10-31 --sender __self__ --keyword 报价

# 每个会话单独一个文件
python code/cli.py parse --from 3d --format md --split
```

### 注意

- 不传 `chat` = 解析全库所有会话。库大时务必带时间范围，否则慢且文件大。
- `limit` 是**每个会话**的上限，按 `desc`/`asc` 顺序取前 N 条。
- 关键词过滤在 Python 侧做（消息内容是 zstd 压缩的，SQL 里搜不了）。
- 媒体文件能否定位取决于本机微信文件目录是否还在；找不到时 `abs_path=null`。
- **刚发的消息可能延迟约 10 秒才能解析到**：微信先把消息写进 WAL，约 10 秒才
  checkpoint 到主库。工具会自动检测主库是否更新并重新解密（无需手动操作）；
  想立即强制重来一次可用 `--refresh`。

---

## 7. `query_contact()` — 按联系人解析

`parse_database(chat=...)` 的语义化包装，只是把参数名换成 `contact`：

```bash
python code/cli.py query --contact 张三 --from 2026-01-01 --format xlsx
```

行为和 `parse --chat` 完全一致。

---

## 8. `send_to()` — 给联系人/群聊发送文本或文件

**场景**：给指定的人/群发消息或文件。微信跑在隐藏桌面，全程不抢你主桌面的焦点。

```bash
python code/cli.py send --contact 在五和🏡 --text "你好"
python code/cli.py send --contact 张三 --file "D:/path/报价单.pdf"
python code/cli.py send --contact 张三 --text "资料发你了" --file "D:/path/a.pdf"
```

| 参数 | 说明 |
|---|---|
| `contact` | 联系人或群聊名称（显示名/备注/微信号） |
| `text` | 要发送的文字（可选） |
| `file_path` | 要发送的文件绝对路径（可选；两者都给则先发文字再发文件） |
| `init` | 是否先做窗口初始化（默认 True；连续发送可传 False） |

内部顺序：`init_window`（启动/登录/单窗口/右半屏）→ `load_chat`（点搜索框输入名字回车）
→ `send_text` / `send_file`。

失败时 `data.steps` 里能看到卡在哪一步。文件发送失败（路径无效/文件不存在）
返回 `ERR_FILE_SEND_FAILED`，会自动关掉文件选择器。

## 9. `monitor()` — 常驻监听，维护待回复会话列表

**场景**：后台常驻，找出「最近 5 分钟有新消息、且最后一句不是我」的会话。

```bash
python code/cli.py monitor                       # 每秒检查，窗口 5 分钟
python code/cli.py monitor --window 600          # 窗口 10 分钟
python code/cli.py monitor --self-name salingo   # 自己的微信名
python code/cli.py monitor --ttl 600             # 待回复超 10 分钟淘汰
python code/cli.py monitor --once                # 只跑一轮
```

| 参数 | 说明 |
|---|---|
| `interval` | 轮询间隔秒（默认 1） |
| `window` | 只看最近多少秒（默认 300 = 5 分钟） |
| `self_name` | 自己的微信名（默认 `salingo`），用于判断最后一句是不是我 |
| `pending_ttl` | 待回复/回复中超过多少秒淘汰（默认 600 = 10 分钟） |
| `out_path` / `state_path` | CSV / 状态文件路径 |

状态机：

```
有新消息且最后一句不是我  → pending（待回复）
最后一句是我              → 移出 pending（不需要回复）
在 replying              → 不动（AI 正在回）
pending/replying 超 ttl  → 淘汰
```

输出：

- `data/pending_reply.csv`：`chat, last_time, status`（按最后消息时间倒序）
- `data/reply_state.json`：`pending` / `replying` 完整状态（AI 模块用）

给 AI 回复模块的接口（`code/func/f_monitor.py`）：

```python
from code.func.f_monitor import list_pending, mark_replying, mark_done

for item in list_pending():        # [{chat_id, chat_name, last_time, since}]
    mark_replying(item["chat_id"])  # 开始回复（移入 replying）
    ...
    mark_done(item["chat_id"])      # 回复完成
```

## 11. `backup()` — 解密（一般不需要手动调）

同一功能的变体：`decrypt_only()` —— 只解密，**不**从微信进程提取密钥。

**场景**：只想先把库解密到临时目录、或想指定输出位置时。

`parse` / `info` 在没有明文目录时会**自动调用它**（缺密钥时还会自动从微信进程
提取），所以平时不用管。

```python
from code.func import backup, decrypt_only
backup(source=None, wxid=None, out_dir=None, auto_extract_key=True)
```

```bash
python code/cli.py decrypt                      # 自动定位 → %TEMP%/wechat_ctrl/decrypted/<wxid>
python code/cli.py decrypt -o D:/临时明文库
python code/cli.py key extract                  # 只提取密钥，不解密
```

`data.stats` 里是每个库的结果：解密 / 复制 / 已存在跳过 / 失败明细（含原因）。

---

## 附：错误码

| code | 含义 / 怎么办 |
|---|---|
| `OK` | 成功 |
| `ERR_WECHAT_NOT_RUNNING` | 微信没开。先启动微信 |
| `ERR_WECHAT_NOT_LOGGED_IN` | 开了没登录。扫码登录 |
| `ERR_NO_DB_DIR` | 给的路径不存在 |
| `ERR_NO_WECHAT_DATA` | 路径不是微信数据目录（要指到含 `message/` 的 `db_storage`） |
| `ERR_AMBIGUOUS_ACCOUNT` | 本机多个账号，用 `--wxid` 指定 |
| `ERR_NO_KEYS` | 没有可用密钥：确保微信已登录，或 `key extract` |
| `ERR_DECRYPT` | 解密失败（密钥和库对不上最常见） |
| `ERR_NOT_DECRYPTED` | 目标库仍是加密的：传目录而不是单个加密文件 |
| `ERR_NO_DECRYPTED_DIR` | 解密目录不完整（缺 contact / message） |
| `ERR_BAD_DATE` | 时间写法不认识，或起止颠倒 |
| `ERR_NO_CONTACT` | 找不到这个人：先 `chats` / `contacts --filter` 看准确名字 |
| `ERR_AMBIGUOUS_CONTACT` | 名字匹配到多个会话，用 wxid |
| `ERR_CHAT_NOT_FOUND` | 会话没有消息表（没聊过天） |
| `ERR_NO_CHATS` | 库里一个会话都没有 |
| `ERR_NO_MESSAGES` | 时间范围内没有符合条件的消息 |
| `ERR_QUERY` | 读库异常（通常伴随日志里的 traceback） |
| `ERR_NO_DEPS` | 缺 `pycryptodome` / `zstandard`，按提示 pip install |
| `ERR_NO_ENGINE` | 找不到 `code/vendor/src`，或设 `WECHAT_EXP_SRC` |
| `ERR_NOT_WINDOWS` | 非 Windows（进程/窗口检测不可用） |
| `ERR_OUTPUT` | 写文件失败（目录无权限 / 被占用） |
| `ERR_UNSUPPORTED` | 参数或输入类型不支持 |
| `ERR_INTERNAL` | 未预期异常，看 `log/wechat_ctrl.log` |
