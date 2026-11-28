# code/vendor/ · 解析引擎（上游精简副本）

## 这是什么

从上游 wechat-exp 项目里**只抽出解析链需要的模块**，当第三方库用。
不是完整上游——上游仓库还包含本机改造的 `my_tools/`、`my_automation/`、`skill-scripts/`、
`src/web/` 和几十 M 运行产物，那些和「读数据库」无关。
本机已不保留完整上游，需要时按下面「怎么更新」重新拉取。

```
vendor/
└── src/
    ├── engine/        解密（SQLCipher）、zstd、消息解码、Name2Id、媒体定位
    ├── backup/        decryptor / scanner / migrator / indexer / pipeline
    ├── key_scan.py    从微信进程内存提取密钥
    └── chat_list.py   会话扫描（scan_chats）
```

体积约 1.1M / 50 个 .py，够跑通 `status / info / chats / parse / decrypt / key extract`。

## 怎么用

不要直接 import。走 `code/common/engine.py`：

```python
from code.common.engine import ensure_engine
ensure_engine()                       # 注入 sys.path，找不到抛 EngineNotFound
from engine.services.message import _row_to_message
```

查找顺序：`$WECHAT_EXP_SRC` → **`code/vendor/src`（默认）** →
`code/wechat-exp/src` → `项目根/wechat-exp/src`（后两个只在把完整上游 clone 回来时才存在）。

## 怎么更新

上游升级后，从仓库重新抽这几个路径（不要整目录搬）：

```bash
# 1. 把上游拉到项目外（只读参考）
git clone https://github.com/hong2301/wechat-exp "$TEMP/wechat-exp"

# 2. 只抽需要的模块
cd <项目根>
rm -rf code/vendor/src && mkdir -p code/vendor/src
SRC="$TEMP/wechat-exp/src"
cp -r "$SRC/engine" "$SRC/backup" code/vendor/src/
cp "$SRC/key_scan.py" "$SRC/chat_list.py" code/vendor/src/
find code/vendor -name __pycache__ -type d -prune -exec rm -rf {} +

# 3. 冒烟
python code/cli.py info
```

## 约定

- **不在 vendor 里改业务逻辑**。要修引擎行为，改项目根 `wechat-exp/src`，再按上面同步。
- `vendor/.wechat_exp_config.json` 是引擎自己写的密钥缓存（`key_scan` 的产物），
  已 gitignore；项目自身的密钥在 `~/.wechat_controller/keys.json`。
- 缺依赖的表现是**静默**的（消息内容空、解密失败），所以
  `common/engine.missing_deps()` 会显式检查 `pycryptodome` / `zstandard`。
- 引擎里有些模块依赖 `flask`（`services/media.py`）、`blackboxprotobuf`（媒体解析），
  它们只在对应路径上 import；缺 `keystone` 不影响（仅 `py_wx_key_v2/v3` 用到）。
