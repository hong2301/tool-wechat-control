# peer-rpc

同步给 [remote-pi](https://remote-pi.jacobmoura.work) mesh 上的一个 peer 发消息，**在同一个进程里等它的回复**，一次调用拿到结果。

```bash
peer-rpc --list
peer-rpc "C:\Users\jiang\workspace@workspace" "帮我确认一下部署端口是多少" --timeout 150000
```

```json
{"status":"ok","to":"C:\\Users\\jiang\\workspace@workspace","sent_id":"01a221ad-cf3c-...",
 "from_account":"C:\\Users\\jiang\\AppData\\Local\\Temp@rpc-9088",
 "ack":{"type":"ack","status":"received","target":"C:\\Users\\jiang\\workspace@workspace"},
 "reply":{"from":"C:\\Users\\jiang\\workspace@workspace","id":"01a221ad-dca7-...","re":"01a221ad-cf3c-...","body":{"text":"pong"}},
 "elapsed_ms":3455}
```

## 为什么能同步

`agent_send` 是事件驱动的：ACK 只代表"broker 投递了"，回复要等对方**下一轮 turn**才回来，所以调用方在同一 turn 里永远拿不到答案。

peer-rpc 绕开 agent 的 turn，直接连 broker 的本地 IPC：

| 平台 | 地址 |
|---|---|
| Windows | `\\.\pipe\remote-pi-broker-local-<用户名>`（named pipe） |
| macOS / Linux | `~/.pi/remote/sessions/local/broker.sock` |

协议是 JSON lines，和 `remote-pi peers` CLI 用的是同一套（实现见 remote-pi 的 `dist/session/broker.js`）：

```text
→ {"type":"register","name":"rpc-cli","cwd":"<任意绝对路径>"}
← {"type":"register_ack","address_assigned":"<cwd>@rpc-cli","name_assigned":"rpc-cli"}

→ {from:"<自己地址>", to:"<目标地址>", id:"<uuid>", re:null, body:{text:"..."}}
← {from:"broker",  re:"<我的 id>", body:{type:"ack",status:"received",target:"<目标>"}}   # 投递确认
← {from:"<目标>",  re:"<我的 id>", body:...}                                              # 对方的回复
```

拿到 `re == 我的 id` 的那条内容回复就返回。整个过程不碰任何 agent 的 turn。

## 选项

| 选项 | 说明 |
|---|---|
| `--list` | 列出当前 mesh 上所有 peer 地址 |
| `--timeout <ms>` | 等回复的上限，默认 `120000` |
| `--name <名字>` | 注册用的 peer 名，默认 `rpc-<pid>`（撞名时 broker 自动加 `#N`） |
| `--cwd <路径>` | 注册用的 cwd，默认当前目录（地址是 `<cwd>@<name>`） |
| `--json-body '<json>'` | 直接给结构化 body，忽略 `<消息>` |
| `--raw` | body 就是消息原文，不套 `{text,via,expect_reply}` |
| `--body-only` | 只打印 `reply.body`（方便 `jq`/shell 接着用） |
| `--pretty` | 多行缩进输出 |
| `--no-probe` | 跳过"目标是否存在"检查（省一次往返） |

退出码：`ok=0`，`timeout` / `no_such_peer` / `error` / 用法错误都是 `1`。

## status 语义

| status | 含义 | 该怎么办 |
|---|---|---|
| `ok` | 拿到对方的回复 | 用 `reply.body` |
| `timeout` | 已投递（`ack.status == "received"`），对方没在超时内回 | 加大 `--timeout`、换人、或改用异步 `agent_send` |
| `no_such_peer` | 地址不在当前 roster（附完整 `peers` 列表） | 地址要**原样复制** `--list` 输出，别自己拼；跨机地址带 `<pc>:` 前缀 |
| `error` | 连不上 broker / 参数错 | 看 `error` 字段 |

## 跟 `agent_send` 的分工

| | peer-rpc | agent_send |
|---|---|---|
| 语义 | 同步 RPC，一次调用拿结果 | 异步投递，结果在后续 turn |
| 谁用 | 脚本、CLI、需要立刻拿结果的地方 | agent 在 turn 内协作 |
| 阻塞 | 阻塞调用方进程 | 不阻塞（turn 结束即返回） |
| 跨机 | 支持（走 relay，地址带 `<pc>:`） | 支持 |

## 限制

- **对方是 LLM，不保证会回**。闲着的 agent 通常几秒就回；在干长活的可能几十分钟，或压根不回 —— 只有超时兜底，没有"失败"信号。
- **只认第一条匹配的回复**。回多条、多轮追问需要自己再做会话状态。
- **每次调用会 join/leave 一次 mesh**：期间出现在别人的 `list_peers` 里，并触发 `peer_joined` / `peer_left` 广播。高频场景应改成常驻进程。
- 没测过的路径：跨机 relay 往返（`<pc>:` 前缀）、对同一 peer 并发提问。

## 依赖与自测

只要求 node ≥ 18；broker 必须在跑（机器上至少有一个 pi 带着 remote-pi 扩展在线）。

```bash
node test/selftest.js    # 或 npm run selftest
```

自测不碰真人 agent：自己注册 `selftest-echo-*` / `selftest-mute-*` 两个假 peer，再用子进程跑真实 CLI，覆盖 `ok` / `no_such_peer` / `timeout` 三条路径。

## 许可

MIT
