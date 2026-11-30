# code/atom/ · 原子函数

一个模块只做一件事。对外函数返回统一结构；内部用 `load_*` / `*_of` 这类纯数据
函数（可抛异常），方便上层组合。

| 模块 | 对外函数 | 一句话 |
|---|---|---|
| `wx_process.py` | `is_running()` `pids()` `windows()` `main_window()` `window_rect()` `window_info()` `process_map()` `process_name()` `is_wechat_process()` `check()` | 微信进程 / 窗口（窗口带 `exe` 字段） |
| `wx_login.py` | `is_logged_in()` `locked_dirs()` `active_db_dir()` `check()` | 是否登录、用的哪个库 |
| `wx_data_dir.py` | `detect_all()` `classify()` `resolve()` `check()` | 数据目录规范化 |
| `wx_key.py` | `status()` `resolve_for()` `has_coverage()` `extract()` `ensure()` | 密钥 |
| `wx_decrypt.py` | `is_encrypted_db()` `decrypt_db()` `decrypt_tree()` `ensure_decrypted()` `default_out_dir()` | 解密 |
| `wx_source.py` | `kind_of()` `shards()` `chat_tables()` `table_for_chat()` `name2id()` `chat_id_for_table()` `resolve_dir()` `resolve_default()` `overview()` `inspect()` | 库结构 / 定位明文目录 |
| `wx_contact.py` | `contacts()` `chats()` `find_chats()` `resolve_name()` `group_members()` `infer_own_wxid()` | 联系人 / 会话 / 群成员 |
| `wx_message.py` | `load_chat_messages()` `parse_chat()` `chat_table_index()` `poll_window()` `compose_text()` `resolve_media_path()` | 解析消息 / 监听取窗口 |
| `desk.py` | `find_wechat()` `windows()` `switch()` `launch_on()` `rect()` `client_origin()` `screen_to_client()` `move_window()` | 独立桌面（HiddenDesk） |
| `wx_input.py` | `click()` `clear()` `type_text()` `press_enter()` `select_all()` `press_key()` | 窗口消息输入原语 |
| `wx_window.py` | `init_window()` | 窗口初始化（启动/登录/单窗口/右半屏） |
| `wx_chat.py` | `load_chat(name)` | 加载指定聊天 |
| `wx_reply.py` | `send_text(text)` | 回复文本 |
| `wx_file.py` | `send_file(path)` | 发送文件 |

## 依赖顺序

```
wx_process   wx_login ──> wx_data_dir ──> wx_decrypt ──> wx_key
                                            │
wx_source ──────────────────────────────────┘
wx_contact ──> wx_source
wx_message ──> wx_source, wx_contact
```

## 关键约定

### 启动 ≠ 登录

`wx_process` 只看进程；`wx_login` 用「数据库文件是否被微信独占」判定真正登录
（主窗口存在不代表已登录，可能停在扫码页）。句柄探测失败时降到窗口启发式：
有登录窗 → 未登录；有主窗口 → 已登录。

### 数据目录的形态

`wx_data_dir.classify()` 统一成 `{db_path, wxid, db_count, decrypted, kind}`：

- `.../db_storage` → 原样
- `.../<账号>`（含 `db_storage/`）→ 取子目录
- `.../xwechat_files` → 唯一账号才收敛，多个返回 `ERR_AMBIGUOUS_ACCOUNT`
- `.../message/message_0.db` → 向上找 `db_storage`
- `decrypted` = 第一个消息库是不是明文 SQLite

`resolve()` 优先级：显式 path → 正在登录的账号 → 个人配置记录的目录 → 全盘扫描。

### 密钥按 salt 索引

salt = 加密库 page1 前 16 字节，文件级唯一。不同账号都有
`message/message_0.db`，只有 salt 能区分，所以 `db_keys_by_salt` 是主索引，
`db_keys`（相对路径）兜底。`has_coverage()` 判断一个目录下是否**全部**有密钥，
避免每次重复扫描进程内存。提取走引擎 `key_scan.run_key_scan`，结果会先写进引擎
自己的配置，再由 `extract()` 读回来合并到个人配置。

### 解密

- `is_encrypted_db()`：非 `SQLite format 3\0` 即加密（微信没有别的格式）。
- `decrypt_tree()` 保持相对目录结构，逐库解析密钥；已是明文的直接复制；
  失败的进 `data.failed`（含原因），不算整体失败（只要关键库成功）。
- **默认输出到 `%TEMP%/wechat_ctrl/decrypted/<wxid>`**，不写项目 `data/`。

### 消息表与分片

`Msg_<md5(chat_id)>`；同一会话可能散在多个 `message_N.db`。
`local_id` 分片间会重号，所以对外主键是 `msg_id = chat_id:local_id:create_time`。
`chat_table_index()` 用分片 `Name2Id` 的 md5 反查会话 id（反查不到记 `unknown_<hash>`）。

### 发送者归属

以分片内 `Name2Id` 为权威（`ShardSenderModel`）：命中本人 → `me`；单聊等于
`chat_id` → `other`；群聊命中成员 → `other` + `sender_wxid`。拿不到才退回内容证据
（`fromusername` / 正文前缀）→ `origin_source` → `unknown`（不猜）。

本人 wxid 推断（`infer_own_wxid`）：显式 → 路径 → 配置唯一账号 →
**单聊表投票**（单聊只有 {本人, 对方}，非对方 id 投票取显著领先者）。

### 过滤在哪做

SQL 只过滤 `create_time` 和 `local_type & 0xFFFF`（走表扫描）。
关键词、发送者、`limit` 都在 Python 侧：消息正文是 zstd 压缩的，SQL 里搜不到；
发送者要经过 `Name2Id` 模型才能判定。

## 自动化链路（隐藏桌面）

```
wx_window.init_window()   启动+登录检查 → 单窗口检查 → 移到主屏右半屏
wx_chat.load_chat(name)   点搜索框(点位 chat_search) → 清空 → 输入 → 回车
wx_reply.send_text(text)  清空 → 输入 → 回车
wx_file.send_file(path)   点文件按钮(点位 send_file_button) → 文件选择器 → 写路径 → 点「打开」
                          → 对话框没关 = 发送失败（关掉它 + 返回 ERR_FILE_SEND_FAILED）
```

约定：

- **原子函数不自己调 init_window**，顺序由功能函数保证
- 全部走 `SendMessage`（窗口消息），不碰真实鼠标键盘、不抢主桌面焦点
- 点位存 `~/.wechat_controller/points.json`，坐标是**屏幕绝对坐标**（mouse_coords 读到的值）；
  发消息前用 `desk.point_to_client()` 转成客户区（`SendMessage` 的 lParam 要客户区坐标）。
  窗口固定在隐藏桌面 (960,30) 时屏幕坐标稳定；挪窗口就要重采。

## 踩过的坑（改这里之前看）

- **Windows 的输入/光标/窗口 API 都是「per-Desktop」的，且不报错**。多 Desktop（我们的
  `HiddenDesk`、系统的 Winlogon/屏保桌面）环境下，`GetCursorPos` / `GetForegroundWindow` /
  `SendInput` 只对**调用线程所在的那个 Desktop** 生效：
  - `GetCursorPos` 返回的不是「屏幕上你看到的鼠标」，而是你所在 Desktop 坐标系里的值，
    可以是负数、可以完全对不上（实测 `dpi` 命令在 1920×1080 上报 `(-969, 504)`）
  - `SendInput` 只注入到线程绑定的 Desktop（人在 HiddenDesk 时主桌面收不到真实键鼠）
  - 都**不报错**，只是“没效果”或“数值离谱”

  所以：任何涉及输入/光标/窗口的代码，先确认自己在哪个 Desktop（`desk.current_desktop()`），
  不要拿这类 API 的读数当全局真理；诊断命令输出里也不要让用户拿它校验点位。
- **找微信窗口必须按 PID 过滤**：只看标题含「微信」会误命中别的程序——比如打开本项目
  的 VS Code 标题就是「微信控制器 - Visual Studio Code」。`wx_process.main_window()`
  已经用 `pid_filter=pids()`，自己写探测时别再按标题裸找。
- **桌面句柄必须保持打开**：`OpenDesktop` 之后如果 `CloseDesktop`，该桌面的窗口句柄在当前进程里会
  失效（`IsWindow=False`、`SendMessage` 报 1400 `INVALID_WINDOW_HANDLE`）。`desk.py` 因此缓存句柄、不主动关闭。
- **`SendMessageTimeoutW` 的返回值是窗口过程返回值**：`WM_CHAR` 返回 0 属正常。只有「返回 0 且
  `GetLastError != 0`」才是失败（典型 `ERROR_TIMEOUT=1460`）。判 `bool(ret)` 会全部误判为失败。
- **`PostMessage` 微信不响应**，必须 `SendMessage`（键盘的 Enter 同理）。
- **文件选择器是 Vista 风格对话框**（`#32770` + `DirectUIHWND`）：文件名输入框是**子 `Edit`**，
  键盘消息必须发给它，发给对话框本身无效；确认要点「打开」按钮（`BM_CLICK`），
  单发回车不会触发默认按钮。
- **同一个「发文件」按钮，微信可能弹两种对话框**：标准 `#32770`（有 Edit，能填路径）
  或 Qt 自绘窗口 `Qt51514QWindowToolSaveBits`（**没有任何子控件**，填不进去）。
  `send_file` 只处理前者；后者会报 `ERR_NO_FILE_DIALOG`。
  **实测同一台机器两次能碰到不同形态** —— 不是代码 bug，是微信内部有两条路径。
- **两个可见窗口就发不了文件**：残留的「选择文件」对话框会让 `init_window` 报
  `ERR_WX_MULTIPLE_WINDOWS`。测试中断后要先把旧对话框关掉。
- **emoji 要拆代理对**：`WM_CHAR` 一次只收一个 UTF-16 码元，`🏡`（U+1F3E1）要拆成两个。
- **局部变量别叫 `log`**：`log = on_log or ...` 会让模块级 logger 变成局部变量，
  前面一用就 `UnboundLocalError`。用 `emit`。
- **`argparse` 的 help 里有 `%` 要写 `%%`**，否则 `badly formed help string`。
- **`media_info` 不一定有 `local_path`**（只有 hardlink 命中时才有），用 `.get()`。
- **`ctypes.windll` 非 Windows 不存在**：进程/窗口相关调用都要先判 `sys.platform`，
  或在函数内延迟取。
- **媒体绝对路径的 base** 是「微信文件存储根/账号目录」，由 hardlink.db 的
  `db_info.uuid` 或配置里 `db_dirs` 的父目录推出；源目录不在本机时 `abs_path=null` 属正常。
- **zstd / pycryptodome 缺失不会报错**：消息内容会变空、解密会失败，所以
  `missing_deps()` 要显式检查并在入口返回 `ERR_NO_DEPS`。
