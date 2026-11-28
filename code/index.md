# code/ · 开发说明

## 分层

```
cli.py     命令行（参数、输出、日志、退出码）
func/      功能函数：组合原子函数，一条完整使用路径
atom/      原子函数：一件事一个模块
common/    公共层：结果 / 路径 / 配置 / 时间 / 输出 / 日志 / 引擎注入
vendor/src       上游解析引擎的精简副本（解密、zstd、消息解码），只通过 common.engine 使用
```

依赖只能**向下**。`common` 不 import `atom`/`func`；`atom` 之间的单向依赖只有
`wx_data_dir → wx_decrypt → wx_key`（`wx_message → wx_source / wx_contact`）。

## 目录

| 路径 | 放什么 |
|---|---|
| `code/common/` | 与业务无关的能力，任何模块都能用 |
| `code/atom/` | 单一动作：检测进程、取密钥、解密、读某张表… |
| `code/func/` | 场景：状态总览、会话列表、解析导出、备份解密 |
| `code/cli.py` | 只做参数映射与打印，不写业务逻辑 |
| `code/build_exe.py` | 打包三个 exe 到 `dist/` |
| `code/entry_monitor.py` / `code/entry_reply.py` | 常驻服务入口 |
| `code/reply/` | AI 自动回复模块（peer-rpc 二次开发） |
| `code/vendor/src/` | 上游依赖的精简副本：`engine/` + `backup/` + `key_scan.py` + `chat_list.py`。**当第三方库用，不在里面改业务代码**；需要新能力时从上游仓库重新抽（见 `vendor/index.md`） |

## 规范

- 文件 UTF-8，模块顶部一段中文 docstring（说清「干什么 / 怎么用 / 注意什么」）。
- 公开函数写类型注解；参数、返回值用中文说明。
- **对外一律返回** `{"ok", "code", "message", "data"}`（`common.result`）。
  失败不抛异常（`KeyboardInterrupt` 除外），用 `code` 表达原因。
- 模块内 logger：`log = get_logger(__name__)`；不要 `print`（CLI 层除外）。
- 不把密钥写进日志或返回值；需要记录时用 `logs.mask_key()`。
- 新增第三方依赖必须同时更新 `common/engine.REQUIRED_DEPS` 与这里。

## 新增一个能力

1. `atom/`：新建模块，一个动作一个函数；纯数据函数命名 `load_*` / `*_of`，
   对外包装 `check()` / `parse_*()` 返回统一结构。
2. `func/`：组合原子函数，一个函数一个文件（文件名为 `f_<函数名>.py`）。
3. `cli.py`：挂子命令，只负责把参数传下去、把结果打出来。
4. 文档：使用说明写 `doc/index.md`，开发细节写对应目录的 `index.md`。

## 运行方式

两种都支持（脚本内部会把项目根加进 `sys.path`）：

```bash
python -m code.cli status
python code/cli.py status
```

库调用：`from code.func import parse_database`（功能函数一个函数一个文件，`func/__init__.py` 统一转出）。

## 用引擎（code/vendor/src）

```python
from code.common.engine import ensure_engine
ensure_engine()               # 找不到会抛 EngineNotFound
from engine.services.message import _row_to_message   # 然后才能 import
```

引擎查找顺序：`$WECHAT_EXP_SRC` → `code/vendor/src`（默认）→ `code/wechat-exp/src` → `项目根/wechat-exp/src`（后两个只在把完整上游 clone 回来时才存在）。

## 打包 exe

```bash
python build_exe.py          # → wechat_ctrl.exe（单文件，41MB，启动 ~2.8s 有解包开销）
python build_exe.py onedir   # → wechat_ctrl_dir/wechat_ctrl.exe（目录版，85MB，启动 ~0.8s）
```

- 入口是 `code/cli.py`，`code/` 与 `code/vendor/src` 一起打进去
- frozen 时 `paths.py` 把 `PROJECT_ROOT` 指到 exe 目录（`data/`、`log/` 跟着 exe）
- 引擎从 `_MEIPASS/vendor_src` 加载（`engine_candidates` 的 FROZEN 分支）
- 新增第三方依赖时，在 `build_exe.py` 的 `--hidden-import` 里补一行
- 改了代码要重新打包，源码运行与 exe 互不影响

## 自测

本机微信在跑时直接拿真实库验证（不需要备份夹具）：

```bash
python code/cli.py info
python code/cli.py chats --limit 5
python code/cli.py parse --from 3d --limit 5 --no-write --json
```

改解析逻辑时也可临时指一个已解密目录：`--source <明文目录>`。
