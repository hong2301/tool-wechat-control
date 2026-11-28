# reply/ · AI 回复模块

把监听产出的「待回复会话」送到 salingo，拿回回复，再发回微信。

二次开发自 [peer-rpc](../../peer-rpc)，**克隆一份到 `reply/peer_rpc/` 独立维护**
（不改原仓库）。

## 结构

```
reply/
├── peer_rpc/      克隆的 peer-rpc（Node，原样；直连 broker 的同步 RPC）
├── rules.json     判断规则（改这里调行为，不动代码）
├── rules.py       规则引擎：白名单 / 概率 / @ / 敏感 / 时间 / 频率
├── client.py      问 salingo（子进程调 peer-rpc，同步拿回复）
└── service.py     主流程：待回复 → 规则 → salingo → 发回微信
```

## 用法

```python
from reply.service import reply_once
reply_once(dry_run=True)                    # 只生成不发送（推荐先这样测）
reply_once()                                # 真发
reply_once(max_chats=3, timeout_ms=60000)   # 限流
```

命令行（可选）：

```bash
python -c "from reply.service import reply_once; print(reply_once(dry_run=True))"
```

## 规则（`~/.wechat_controller/reply.json`）

| 规则 | 默认 | 说明 |
|---|---|---|
| `whitelist.dm` | `["泰运长临"]` | 私聊白名单：**在待回复列表就必回** |
| `whitelist.groups` | `["在五和🏡"]` | 群聊白名单：提到我必回，否则概率 |
| `whitelist.group_reply_probability` | `0.33` | 群聊没提到我时按 1/3 概率回 |
| `whitelist.reply_when_mentioned` | `true` | 群聊文本含 `self_name`（@或名字）必回 |
| `max_age_minutes` | `10` | 只回最近 N 分钟的消息 |
| `skip_keywords` | 公众号/服务号/文件传输助手… | 会话名命中就跳过 |
| `skip_chat_ids` | `[]` | 精确拉黑（优先于白名单） |
| `sensitive` | 转账/红包/密码/身份证… | 命中只记录不自动回 |
| `max_replies_per_hour` | `5` | 同一会话每小时上限 |
| `reply_if_last_is_me` | `false` | 最后一句是自己时是否也回 |
| `self_name` | `salingo` | 自己的微信名 |

判断顺序：开关 → 拉黑 → 关键词 → 白名单 → 私聊/群聊（概率/@）→ 最后一句是否我
→ 太旧 → 频率 → 敏感内容。

## 会话状态（重要）

`service` 对每个会话统一走：

```
list_pending() → mark_replying()（取出，进「回复中」）
              → 规则判断 / 调 salingo / 发回微信
              → 成功后**保持 replying 12 秒**（等微信 checkpoint）
              → mark_done()
```

**为什么要保持 12 秒**：微信发出去的消息要 ~10 秒才落库。如果立刻 `mark_done`，
监听看到「最后一句还是对方」会重新入 `pending`，就会重复回复。

**双重去重**：

1. `reply_handled.json` 记录每个会话已处理的 `last_ts`（独立文件，不和监听的
   `reply_state.json` 抢，避免两个进程读写竞态）
2. 发送后保持 `replying`，监听直接跳过

失败/规则跳过：立即 `mark_done`（不占着列表），`handled` 也会记 `last_ts`，
防止每轮重复判断。

## salingo 的边界（别指望）

- 只能收消息，不能主动 `agent_send`
- 只在 `C:\Users\jiang\workspace\salingo` 里活动
- 记忆是**异步整理**的，不是实时 → 上下文必须随消息一起传（`_build_prompt` 已经拼了最近 12 条）
- LLM 不保证会回：超时是常态，`timeout_ms` 默认 150s

## 地址

```python
client.resolve_addr()   # 显式 > WECHAT_REPLY_PEER > mesh 自动探测 @salingo > 默认值
```

本机实际地址：`C:\Users\jiang\workspace\salingo@salingo`
（注意带一层 `\salingo` 目录，不是任务里写的 `C:\Users\jiang\workspace@salingo`）

排查：

```python
from reply import client
client.list_peers()     # mesh 上现在有哪些 peer
client.available()      # node / peer-rpc.js 是否就绪
```

## TODO（等用户确认）

- [ ] `max_age_minutes`：10 分钟是否合适
- [ ] `max_replies_per_hour`：5 次/小时是否合适
- [ ] 群聊回复概率：0.3 是否合适
- [ ] 敏感内容：`log_only` 命中后是否要给人发提醒
- [ ] 白名单里还要加哪些个人/群
