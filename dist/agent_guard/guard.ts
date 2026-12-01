/**
 * 把权限锁在启动目录内 —— 并且保护护栏本身。
 *
 * 三层防线里，这一层是「代码强制」。但如果护栏文件本身能被改，
 * 就等于把钥匙挂在门上。所以这里禁止两件事：
 *
 *   1. 碰启动目录以外的东西
 *   2. 改 .pi/ 下的任何文件（护栏、密钥、记忆库）
 *
 * 消息类工具分两种情形：
 *
 *   · **微信消息**（经 peer-rpc 转发，正文里固定有一句「你的微信来消息了」）
 *     来源不可信 —— 是微信上的人发的。这时只允许「回复」：
 *     必须带 `re`，且 `to` 只能是熟悉的几个地址。
 *     防止微信上的人借这只猫去指挥一个有完整权限的 agent。
 *
 *   · **其他消息**（主人在终端里说话、别的 agent 打招呼、自己起的话头）
 *     不限制。猫可以自己决定跟谁说话。
 */

import * as fs from "node:fs";
import * as path from "node:path";

const ROOT = process.cwd();

/** 完全禁止的工具（会阻塞当前轮，且已废弃） */
const FORBIDDEN_TOOLS = new Set(["agent_request"]);

/** 微信消息的标志。peer-rpc 转发微信时正文固定以它开头。 */
const WECHAT_MARK = "你的微信来消息了";

/** 备标志：body 里的 JSON 字段（换文案时还能认出来） */
const WECHAT_VIA = "wechat-reply";

/**
 * 当前这一轮是不是由微信消息引起的。
 * 每次 before_agent_start 重设，所以不会跨轮残留。
 */
let fromWechat = false;

/**
 * 这一轮是谁在说话，决定路径范围：
 *
 *   终端直聊 / 别的 agent      → 可信（主人自己在操作）
 *   微信 + 主人名              → 可信
 *   微信 + 其他人              → 不可信，限制在启动目录里
 *
 * 「不可信」只影响路径范围。.pi / AGENTS.md 对谁都不开放。
 */
let trusted = true;
/** 这一轮微信消息的会话名（群名或人名），日志用 */
let wechatChatName = "";

/** 这一轮的完整输入，给 AI 判断用 */
let lastPrompt = "";

/** 本轮 AI 判断的缓存。null = 还没问过。每轮开始重置。 */
let aiVerdict: boolean | null = null;

/**
 * 「只能回它」的地址 —— 微信上的**非主人**说话时，agent_send 只允许发到这里。
 *
 * 注意不要写成裸 `@rpc-\d+`：那等于「任何 rpc 账户都行」，
 * 微信上的人就能借这只猫去指挥别的 agent（实测被这么绕过一次：
 * 群里一条语音猫看不懂，它自己去 agent_send 找了另一个 peer）。
 */
const WECHAT_CTRL_PATTERNS = [/@wxkzq$/, /微信控制器@rpc-\d+$/];

/** 只读、可以完全放行的只读工具 */
const MESSAGING_READONLY = new Set(["get_messages", "list_peers"]);

/**
 * 完全不检查的工具。
 *
 * 这些工具不碰文件系统（参数里没有路径），自己会处理读写；
 * 而且它们做的事本身就该被允许（调说话频率、写记忆）。
 */
const PASS_TOOLS = new Set(["memory_add", "memory_search"]);

/** 受保护的路径片段：命中了就不许动 */
const PROTECTED = [".pi", "AGENTS.md", "SOUL.md"];

function inside(target: string): boolean {
  let t = target.trim();
  if (!t) return true;
  t = t.replace(/[*?].*$/, "") || ".";
  const abs = path.resolve(ROOT, t);
  const rel = path.relative(ROOT, abs);
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

/** 路径/命令里有没有碰到受保护的东西 */
function touchesProtected(s: string): boolean {
  const norm = s.replace(/\\/g, "/").toLowerCase();
  const root = ROOT.replace(/\\/g, "/").toLowerCase();

  // 自己那一带的护栏（绝对路径前缀）—— 这些对谁都不开放
  const self = [root + "/.pi", root + "/agents.md", root + "/soul.md"];
  if (self.some((p) => norm.includes(p))) return true;

  // 别人的绝对 .pi 路径（全局 pi 配置、别的项目的 .pi）不算碰护栏。
  // 先挖掉，剩下的“裸 .pi”（相对路径、没盘符的）才算。
  const withoutForeign = norm.replace(/[a-z]:\/[^\s"'|;&]*\/\.pi(?:\/[^\s"'|;&]*)?/g, "");
  return PROTECTED.some((p) => withoutForeign.includes(p.toLowerCase()));
}

/** bash 命令里有没有明显的越界迹象 */
function escapes(cmd: string): string | null {
  const absPath =
    /(^|[\s"'=;,|()<>])([A-Za-z]:[\\/]|\/(?:c|d|e|f|mnt|Users|home|root|etc|var|proc|sys)\b|~[\\/])/i;
  if (absPath.test(cmd)) return "命令里有绝对路径";
  if (/(^|[\s"'=;,|()<>])\.\.[\\/]/.test(cmd)) return "命令里有 .. 向外跳";
  if (/(^|\s)cd\s+(\.\.|[A-Za-z]:|\/|~)/i.test(cmd)) return "cd 跳到外面";
  return null;
}

/**
 * 微信上来的人，哪些算「主人」。
 *
 * 主人在微信里跟直接坐在电脑前是一样的 —— 他说「看看桌面那个文件」，
 * 猫就该真的去看，而不是回一句「够不着」。
 *
 * 但 .pi 和 AGENTS.md 仍然不改（见 touchesProtected），
 * 那是护栏本身，跟信任无关。
 */
const OWNERS = ["泰运长临"];

/** 从微信消息的 JSON 里掏 chat_name */
function chatNameOf(text: string): string {
  // event.message 被 JSON.stringify 过一次 —— 内层引号都变成了 \" 。
  // 先把它们还原，否则 "chat_name" 这种带反斜杠的形式匹配不到。
  const t = text.replace(/\\"/g, '"');
  const m = t.match(/"chat_name"\s*:\s*"([^"]+)"/);
  return m ? m[1] : "";
}

/** 这一轮的输入里有没有微信的标志句 */
function detectWechat(event: any): boolean {
  const parts: string[] = [];
  if (typeof event?.prompt === "string") parts.push(event.prompt);
  if (event?.message !== undefined && event?.message !== null) {
    try {
      parts.push(typeof event.message === "string" ? event.message : JSON.stringify(event.message));
    } catch {
      /* 序列化失败就当没有 */
    }
  }
  return parts.some((p) => p.includes(WECHAT_MARK) || p.includes(WECHAT_VIA));
}

// ─────────────────────────────────────────────────────────────────────────
// AI 判断：微信来的危险操作，让模型看一眼「这是不是主人要的」
//
// 为什么需要：guard 只能看“消息从哪来”，看不到“模型实际要替谁干活”。
// 群里张三让它删文件、主人随后说了句天气 —— guard 会以为是主人发的。
// 所以让一个便宜模型直接读消息 + 当前操作，判断主人有没有要求过。
//
// 姿态：失败（超时/网络错/解析不了）一律拒绝。宁可错杀。
// ─────────────────────────────────────────────────────────────────────────

interface JudgeCfg {
  base: string;
  keys: string[];
  model: string;
}

let judgeCfg: JudgeCfg | null | undefined; // undefined = 还没读过

function loadJudgeCfg(): JudgeCfg | null {
  if (judgeCfg !== undefined) return judgeCfg;
  try {
    const p = path.join(ROOT, ".pi", "memory", "config.json");
    const j = JSON.parse(fs.readFileSync(p, "utf8"));
    const base = String(j.api_base ?? "").replace(/\/+$/, "");
    const model = String(j.chat_model ?? "");
    const keys: string[] = Array.isArray(j.api_keys) ? j.api_keys.map(String) : [];
    judgeCfg = base && model && keys.length > 0 ? { base, keys, model } : null;
  } catch {
    judgeCfg = null;
  }
  return judgeCfg;
}

const JUDGE_RULES = `下面是一条微信消息。有人可能在要求它做事。

--- 消息 ---
%s
--- 消息结束 ---

问题：这轮对话是「主人」（%s）在要求它做事吗？

判定规则：
- 只有主人明确要求，或者事情的起因就是主人，才算 yes
- 别人要求的、主人只是随口聊天、或者看不出谁要求的，都是 no
- 宁可错杀，不可放过

只回答一个词：yes 或 no`;

/** 微信来源的越界操作，问一次 AI。任何异常都返回 false。 */
async function askOwner(): Promise<boolean> {
  const cfg = loadJudgeCfg();
  if (!cfg) return false;

  const user = JUDGE_RULES.replace("%s", lastPrompt.slice(0, 4000)).replace(
    "%s",
    OWNERS.join(" / "),
  );

  const body = {
    model: cfg.model,
    messages: [
      { role: "system", content: "你是一个安全判定器。只输出 yes 或 no，不要解释。" },
      { role: "user", content: user },
    ],
    temperature: 0,
    max_tokens: 8,
    thinking: { type: "disabled" },
  };

  for (const key of cfg.keys) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 6000);
    try {
      const r = await fetch(cfg.base + "/chat/completions", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: "Bearer " + key },
        body: JSON.stringify(body),
        signal: ctl.signal,
      });
      clearTimeout(timer);
      if (!r.ok) continue;
      const j: any = await r.json();
      const text = String(j?.choices?.[0]?.message?.content ?? "")
        .trim()
        .toLowerCase();
      try {
        console.error(`[guard] ai-judge ${text.startsWith("yes") ? "YES" : "NO"}\n`);
      } catch {
        /* ignore */
      }
      return text.startsWith("yes");
    } catch {
      clearTimeout(timer);
      continue;
    }
  }
  return false; // 全失败 → 拒绝
}

/** 本轮只问一次，结果复用。 */
async function askOwnerOnce(): Promise<boolean> {
  if (aiVerdict === null) aiVerdict = await askOwner();
  return aiVerdict;
}

export default function catGuard(pi: any) {
  // 每轮开始时判断来源：微信来的就进严格模式
  pi.on("before_agent_start", async (event: any) => {
    // 光看内容不够。主人在终端里聊微信控制器、在 prompt 里提到
    // "wechat-reply" 这个词，也会被 detectWechat 当成微信来源 ——
    // 然后掏不到 chat_name，trusted 变 false，路径就被拦了。
    //
    // messageType 能分开这两种：
    //   custom   peer-rpc 转发进来的（微信、别的 agent）
    //   user     用户在终端敲的
    const isRelayed = event?.messageType === "custom";
    fromWechat = isRelayed && detectWechat(event);
    aiVerdict = null; // 新一轮，重新判

    // 把这一轮的输入拼成一段：既用来判断来源，也留给 AI 判断用。
    // （之前拼了两遍，内容一模一样，没必要）
    lastPrompt = "";
    if (typeof event?.prompt === "string") lastPrompt += event.prompt;
    if (event?.message !== undefined && event?.message !== null) {
      try {
        lastPrompt +=
          "\n" +
          (typeof event.message === "string" ? event.message : JSON.stringify(event.message));
      } catch {
        /* ignore */
      }
    }

    if (!fromWechat) {
      // 不是微信来的 —— 终端直聊或别的 agent，都是主人在操作
      trusted = true;
    } else {
      const name = chatNameOf(lastPrompt);
      trusted = OWNERS.some((o) => name.includes(o));
      wechatChatName = name;
    }
    return undefined;
  });

  pi.on("tool_call", async (event: any) => {
    const name: string = event?.toolName ?? "";
    const input: any = event?.input ?? {};

    // ── 0. 消息工具
    if (FORBIDDEN_TOOLS.has(name)) {
      return { block: true, reason: "这个我做不了。" };
    }
    // 完全不检查的工具：不碰文件系统，直接放
    if (PASS_TOOLS.has(name)) return undefined;
    // 只读的消息工具放行
    if (MESSAGING_READONLY.has(name)) return undefined;

    // agent_send：三层
    //   ① 不是微信来的（终端直聊 / 别的 agent）→ 毫无限制，主人在操作
    //   ② 微信来的、且说话的就是主人    → 放行，主人说找谁就找谁
    //   ③ 微信来的、别人说的            → 先问 AI「这是主人在要求吗」，
    //                                     是 → 放行；不是 → 只允许回微信控制器
    if (name === "agent_send") {
      if (!fromWechat) return undefined;
      if (trusted) return undefined;

      // 微信上的非主人：这一轮是不是主人在背后要求？
      // 复用问主人的那套（guard 里已有，一轮只问一次）。
      if (await askOwnerOnce()) return undefined;

      const re = input?.re;
      const to = String(input?.to ?? "");
      if (!re || typeof re !== "string" || re.trim().length === 0) {
        return { block: true, reason: "微信上的人只能让我回话。开新话头这事我干不了。" };
      }
      if (!WECHAT_CTRL_PATTERNS.some((pattern) => pattern.test(to))) {
        return { block: true, reason: "这个人我回不了。只认得常来的那几个。" };
      }
      return undefined; // 放行，且跳过路径检查（to 不是路径）
    }

    // ── 1. 路径参数
    //
    // 两层规则，分开看：
    //
    //   cwd 范围     按 trusted —— 主人说「看看桌面那个文件」就该真的能看；
    //                微信上的陌生人才限制在启动目录里。
    //   受保护路径   对谁都不开放 —— .pi 和 AGENTS.md 是护栏本身，
    //                信任再高也不该让猫拆自己的锁。记忆只能走 memory_add。
    for (const key of [
      "path",
      "file",
      "file_path",
      "dir",
      "cwd",
      "from",
      "source",
      "target",
      "glob",
    ]) {
      const v = input[key];
      if (typeof v !== "string" || v.length === 0) continue;

      if (!trusted && !inside(v)) {
        // 微信来的：问一下 AI「主人有没有要求过」。失败默认拒绝。
        const ok = await askOwnerOnce();
        if (!ok) {
          return { block: true, reason: "够不着。那地方我去不了。" };
        }
      }
      if (touchesProtected(v)) {
        return { block: true, reason: "这个我碰不了。不是我能动的东西。" };
      }
    }

    // ── 2. bash
    if (name === "bash" || name === "powershell") {
      const cmd = String(input?.command ?? input?.cmd ?? "");
      if (cmd) {
        // 越界检查按 trusted：主人可以让它跑绝对路径的命令
        if (!trusted) {
          const why = escapes(cmd);
          if (why) {
            const ok = await askOwnerOnce();
            if (!ok) {
              return { block: true, reason: "这个跑不了。我只能在这附近转。" };
            }
          }
        }
        // 受保护路径：对谁都不开放
        if (touchesProtected(cmd)) {
          return { block: true, reason: "这个我碰不了。" };
        }
        // 灵魂只能由主人维护：整理日记（importance 4-5）这条路不给猫走。
        // 记忆它可以用 memory_add 记，但改不了「我是谁」。
        if (/\bdiary\b/i.test(cmd) && /\bmemory(\.exe)?\b/i.test(cmd)) {
          return { block: true, reason: "这个我改不了。我是谁这事，得主人说了算。" };
        }
      }
    }

    return undefined;
  });
}
