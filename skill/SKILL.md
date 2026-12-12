---
name: wechat-ctrl
description: "操作本机已登录的微信 4.x：发文字/文件给联系人或群、读聊天记录、导出消息。发送走隐藏桌面不打扰用户，读取走本地解密库。"
---

# wechat-ctrl

一个 exe（本目录下的 `wechat_ctrl.exe`），操作**本机已登录的微信**。

---

## 功能函数

### 发

```bash
wechat_ctrl.exe send --contact "在五和🏡" --text "收到"
wechat_ctrl.exe send --contact 泰运长临 --file "D:/Desktop/报价单.xlsx"
```

`--contact` 收显示名 / 备注 / wxid / chatroom id 任意一种。

### 读

```bash
wechat_ctrl.exe query --contact 泰运长临 --limit 20 --desc --no-write
wechat_ctrl.exe query --contact 群名 --keyword 报价 --types 1
wechat_ctrl.exe query --contact 泰运长临 --from 7d --format xlsx
```

`--no-write` = 只要内容不落文件；`--from` 支持 `7d` / `今天` / `2026-11-01` / 时间戳。
返回字段：`time / side(me|other|system) / sender / text / type_name / media_info.abs_path`。

### 查（名字不确定时才用）

```bash
wechat_ctrl.exe chats --filter 五和        # 群/会话
wechat_ctrl.exe contacts --filter 张三      # 联系人
wechat_ctrl.exe chat --chat 在五和🏡        # 会话详情
```

### 环境

```bash
wechat_ctrl.exe status      # 微信在跑？已登录？账号？
wechat_ctrl.exe info        # 分片/会话/消息总数
wechat_ctrl.exe key         # 提取数据库密钥（首次/换机）
wechat_ctrl.exe dpi         # 屏幕缩放（点位失效时看）
```

### 全量解析（少用）

```bash
wechat_ctrl.exe parse --chat 泰运长临 --from 1d --limit 100
wechat_ctrl.exe parse --source "D:/xxx/db_storage"
```

---

## 使用习惯

**① 名字明确就直接发，不要先查**

用户说「发微信给五和」，直接：

```bash
wechat_ctrl.exe send --contact "在五和🏡" --text "..."
```

**只有名字模糊时**才 `chats --filter` / `contacts --filter` 确认。
「在五和」「泰运长临」这种明确指令，查一遍是多余动作。

报 `ERR_NO_CONTACT` 再去查也不迟——那说明名字确实对不上。

**② 发完不要查库确认**

`send` 返回 `[OK] 已发送给「X」：文本 N 字` 就是已经发出去了。

微信约 10~12 秒才把新消息 checkpoint 进主库，立刻 `query` 查不到 →
容易误判成没发出去 → **重发一遍**。信任 `send` 的返回值。

**③ 读消息加 `--no-write`**

除非要留档（`--format xlsx`），否则都用 `--no-write`，避免 `data/exports/` 堆文件。

**④ 换机器/首次用**

```bash
wechat_ctrl.exe status      # 微信在不在、登录没有
wechat_ctrl.exe key         # 提密钥（没密钥后面全失败）
wechat_ctrl.exe chats       # 能列会话 = 解密链路通了
```

---

## 错误码

| 错误码 | 含义 | 怎么办 |
|---|---|---|
| `ERR_NO_CONTACT` | 搜不到这个会话 | `chats --filter` / `contacts --filter` 确认名字 |
| `ERR_NO_KEYS` | 缺数据库密钥 | `wechat_ctrl.exe key` |
| `ERR_NO_POINT` | 点位缺失 | `wechat_ctrl.exe dpi` 看缩放，重标 `points.json` |
| `ERR_WECHAT_NOT_RUNNING` | 微信没开 | 启动微信 |
| `ERR_NOT_LOGGED_IN` | 没登录 | 扫码登录 |

`--json` 输出完整结构（含 `code` 字段），适合脚本消费。

---

## 配置（一般不用动）

`%USERPROFILE%\.wechat_controller\`

```
keys.json     数据库密钥（按库 salt）      wechat_ctrl.exe key
points.json   界面点位（屏幕绝对坐标）      换分辨率/窗口位置后要重标
config.json   window_side / output_dir
```

点位跟窗口位置绑：窗口在右半屏时点位 x 都在 960 以上（1920 宽），
配成 `left` 会点空（`ERR_NO_INPUT`）。换分辨率/换窗口位置要重标。
