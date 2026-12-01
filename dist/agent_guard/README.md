# 角色护栏 guard.ts（同步用）

这份是 **salingo** 的 `.pi/extensions/guard.ts`，用于跨机器同步「微信消息限制 agent_send」的修复。

## 放到哪

```
<角色目录>/.pi/extensions/guard.ts
```

comet 那边是 `C:\Program Files\dobadoo\.pi\extensions\guard.ts`。

**放完要在角色 pane 里打 `/reload` 才生效。**

## 本次修的是什么

微信消息（不可信来源）能让角色 `agent_send` 去找别的 agent。两个问题：

### 1. 白名单太宽

```js
// 旧：任何 rpc 账户都行
const REPLY_PATTERNS = [/@workspace$/, /@wxkzq$/, /@rpc-\d+$/];

// 新：只认微信控制器
const WECHAT_CTRL_PATTERNS = [/@wxkzq$/, /微信控制器@rpc-\d+$/];
```

`@rpc-\d+` 等于「任何 peer-rpc 账户」，微信上的人就能借角色去指挥别的 agent。
实测被绕过一次：群里一条语音角色看不懂，它自己去 `agent_send` 找了另一个 peer。

### 2. agent_send 改成三层判断

```
① 不是微信来的（终端直聊 / 别的 agent 递来的）
   → 零限制（主人在操作）

② 微信来的，且说话的就是主人（OWNERS 里）
   → 放行，主人说找谁就找谁

③ 微信来的，别人说的
   → 先问推理模型「这轮对话是主人在要求吗」
     是   → 放行
     不是 → 只允许「回复微信控制器」（必须带 re，to 必须命中 WECHAT_CTRL_PATTERNS）
```

复用 guard 里已有的 `askOwnerOnce()`（一轮只问一次，失败 fail-closed）。

## 三个角色的差异

不同角色 `OWNERS` 不同、`WECHAT_CTRL_PATTERNS` 里的控制器名可能不同。
拷过去之后**检查这两处**：

```js
const OWNERS = ["泰运长临"];                                  // 主人名
const WECHAT_CTRL_PATTERNS = [/@wxkzq$/, /微信控制器@rpc-\d+$/];  // 微信控制器地址
```

## 验证

改完 `/reload`，然后在微信里（用非主人身份）让角色「去告诉别的 agent 一句话」，应该被拦：

```
微信上的人只能让我回话。开新话头这事我干不了。
```
