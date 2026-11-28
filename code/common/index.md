# code/common/ · 公共层

| 模块 | 职责 |
|---|---|
| `result.py` | 统一结果结构 + 错误码 `EC` |
| `paths.py` | 项目 / data / 个人配置 / 临时缓存目录 |
| `config.py` | 配置、密钥、点位读写（都在个人目录） |
| `engine.py` | 定位并注入解析引擎，检查依赖 |
| `timerange.py` | 时间范围解析 |
| `output.py` | json / jsonl / csv / tsv / xlsx / md 写出 |
| `logs.py` | 日志（文件轮转 + 运行摘要 + 脱敏） |

## result.py

- `result(ok, code, message, data)` / `ok()` / `fail()` / `is_ok()`
- `EC`：全部错误码 + `EC.label(code)` 中文说明。
- **新增错误码要同步** `doc/index.md` 末尾的错误码表。

## paths.py

| 函数 | 位置 |
|---|---|
| `PROJECT_ROOT` / `CODE_DIR` / `DATA_DIR` / `DOC_DIR` | 项目内 |
| `config_dir()` | `$WECHAT_CTRL_HOME` 或 `~/.wechat_controller` |
| `data_dir()` / `ensure_data_dir()` | 项目 `data/` |
| `cache_dir()` / `ensure_cache_dir()` | `%TEMP%/wechat_ctrl`（解密副本） |
| `engine_candidates()` | 引擎候选目录 |
| `legacy_config_files()` | 老版本配置（只读，用于迁移密钥） |

配置**不进项目**：项目目录可以整份同步，不带走别的机器的密钥和点位。

## config.py

三个文件（都在 `config_dir()`）：

| 文件 | 内容 |
|---|---|
| `config.json` | `output_dir` / `default_format` / `parse_xml` / `resolve_media` / `default_wxid` |
| `keys.json` | `db_keys`（相对路径→hex）、`db_keys_by_salt`（salt→hex）、`db_dirs`、`updated_at` |
| `points.json` | 点位 `{name: {x, y}}`，留给以后的自动化；按机器不同 |

- `load_key_store()` 在本机没有 `keys.json` 时自动从 `code/vendor/.wechat_exp_config.json`
  迁移（只读老文件）。
- `save_db_keys()` 只增不改；salt 表是**主索引**，相对路径表是兜底。
- `load_points()` / `get_point()` / `save_points()`。

## engine.py

- `find_engine()` / `ensure_engine()` / `missing_deps()` / `engine_info()`
- `REQUIRED_DEPS`：`Crypto → pycryptodome`、`zstandard → zstandard`
  （缺了不会报错，而是**静默返回空内容**，所以每次都显式检查）。
- 找不到引擎抛 `EngineNotFound`（带候选列表），由上层转成 `ERR_NO_ENGINE`。

## timerange.py

- `parse_point(value, end_of_day=False)`、`parse_range(from, to)`、`format_ts()`、`describe_range()`
- `end_of_day` 只对**纯日期**生效（补到 23:59:59）。
- `7d` 与 `-7d` 同义（都是往前推）；`LOCAL_TZ` 取本机时区。
- 解析失败抛 `ValueError`，上层转 `ERR_BAD_DATE`。

## output.py

- `write_records(records, path, fmt, columns, sheet_name)`；`build_path(out, name, fmt, suffix)`
- `MESSAGE_COLUMNS`：表格导出的列顺序。
- `flatten_record()`：嵌套 dict 转 JSON 字符串，list 用 `; ` 连接。
- csv/tsv 用 `utf-8-sig`（Excel 双击不乱码）；xlsx 用 openpyxl 的 write_only 模式。
- `safe_filename()`：去掉 Windows 非法字符、截断 60 字。

## logs.py

- `setup(level, console)` 幂等；`get_logger(name)` 懒初始化。
- 输出：`log/wechat_ctrl.log`（5MB × 5 轮转）+ `log/runs.jsonl`（一次运行一行）。
- 级别：默认 INFO，`WECHAT_CTRL_LOG_LEVEL` 或 `--log-level`；`-v` 上屏。
- `record_run(command, params, result, elapsed)` 写 `runs.jsonl`，
  `_sanitize()` 会把 `key/keys/enc_key/...` 字段替换成 `<hidden:n>`。
- `mask_key()` / `mask_salt()`：只留前 8 位，**禁止**打印完整密钥。
