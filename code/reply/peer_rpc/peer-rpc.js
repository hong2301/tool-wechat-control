#!/usr/bin/env node
/**
 * peer-rpc —— 同步给 remote-pi mesh 上的一个 peer 发消息，并等它的回复。
 *
 * 为什么能同步：不经过任何 agent 的 turn，直接连 broker 的本地 IPC
 * （Windows: named pipe，POSIX: ~/.pi/remote/sessions/local/broker.sock），
 * 用 JSON-lines 协议 register → send → 等 ack → 等 re 匹配的回复。
 * 这跟 `remote-pi peers` CLI 走的是同一套接口。
 *
 * 用法：
 *   peer-rpc --list
 *   peer-rpc <peer地址> "<消息>" [--timeout 120000]
 *
 * 输出（stdout 单行 JSON）：
 *   {status:"ok",            to, sent_id, from_account, ack, reply, elapsed_ms}
 *   {status:"timeout",       to, sent_id, from_account, ack, elapsed_ms, hint}
 *   {status:"no_such_peer",  to, from_account, peers, elapsed_ms}
 *   {status:"error",         error}
 *
 * 退出码：ok=0，其余=1（用法错误=2）。
 */
"use strict";

const crypto = require("node:crypto");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");

const BROKER_NAME = "broker";
/** 这些 body.type 不是"内容回复"，等回复时要跳过。 */
const NON_REPLY_TYPES = new Set([
  "ack",
  "peer_joined",
  "peer_left",
  "list_peers_reply",
  "transport_error",
]);
const DEFAULT_TIMEOUT_MS = 120000;

// ---------------------------------------------------------------- addressing

/**
 * broker 的本地 IPC 地址。Windows 是每用户 named pipe（plan/40），
 * POSIX 是 session 目录下的 socket 文件。跟 remote-pi 的 ipc.js 保持一致。
 */
function brokerAddress({
  platform = process.platform,
  home = os.homedir(),
  user = (() => {
    try {
      return os.userInfo().username;
    } catch {
      return "user";
    }
  })(),
} = {}) {
  if (platform === "win32") {
    const safe = String(user || "user").replace(/[^A-Za-z0-9_.-]/g, "_");
    return `\\\\.\\pipe\\remote-pi-broker-local-${safe}`;
  }
  return path.join(home, ".pi", "remote", "sessions", "local", "broker.sock");
}

/** UUID v7：格式合法 + 天然按时间有序，便于在 audit.jsonl 里对时间线。 */
function uuidv7() {
  const ts = Date.now();
  const rand = crypto.randomBytes(10);
  const buf = Buffer.alloc(16);
  buf[0] = (ts / 2 ** 40) & 0xff;
  buf[1] = (ts / 2 ** 32) & 0xff;
  buf[2] = (ts / 2 ** 24) & 0xff;
  buf[3] = (ts / 2 ** 16) & 0xff;
  buf[4] = (ts / 2 ** 8) & 0xff;
  buf[5] = ts & 0xff;
  rand.copy(buf, 6);
  buf[6] = (buf[6] & 0x0f) | 0x70; // version 7
  buf[8] = (buf[8] & 0x3f) | 0x80; // variant 10
  const hex = buf.toString("hex");
  return [
    hex.slice(0, 8),
    hex.slice(8, 12),
    hex.slice(12, 16),
    hex.slice(16, 20),
    hex.slice(20),
  ].join("-");
}

// ------------------------------------------------------------------- broker

/**
 * 一条 broker 连接，按行收发 JSON。
 *
 * broker 的规矩（见 remote-pi dist/session/broker.js）：
 *  - 未注册连接只能发 `{"type":"list_peers"}` 这种只读探针；
 *  - 注册后只能发正常 envelope，`from` 会被强制改写成注册地址；
 *  - 发给未知 peer 是**静默丢弃**，发送方只会超时——所以先探 roster。
 */
class BrokerLink {
  /** 注册后 broker 分配的地址（`<cwd>@<name>`）；未注册时为 null。 */
  address = null;

  #socket = null;
  #buffer = "";
  #pending = [];
  #backlog = [];
  #closed = false;

  constructor(address = brokerAddress()) {
    this.pipe = address;
  }

  /** 连接；传 register 就先做注册握手。 */
  async connect(register = null) {
    await new Promise((resolve, reject) => {
      const socket = net.connect(this.pipe);
      this.#socket = socket;
      socket.setEncoding("utf8");
      socket.on("data", (chunk) => this.#ingest(chunk));
      socket.on("error", (err) => {
        this.#closed = true;
        reject(new Error(`连接 broker 失败（${this.pipe}）：${err.message}`));
      });
      socket.on("close", () => {
        this.#closed = true;
      });
      socket.once("connect", resolve);
    });

    if (!register) return null;

    const ackPromise = this.waitFor((env) => env.type === "register_ack", 10000, "register_ack");
    this.#write({ type: "register", name: register.name, cwd: register.cwd });
    const ack = await ackPromise;
    this.address = ack.address_assigned;
    return ack;
  }

  /** 发一条 envelope（`id`/`re` 由调用方给，这里不改写）。 */
  send(envelope) {
    this.#write(envelope);
  }

  /** 等第一个满足 pred 的入站消息；超时抛错。 */
  waitFor(pred, ms, label = "reply") {
    // 先看backlog：应答可能在 waitFor 之前就到了（同一次 data 事件里）
    const hit = this.#backlog.findIndex(pred);
    if (hit >= 0) {
      const [env] = this.#backlog.splice(hit, 1);
      return Promise.resolve(env);
    }
    return new Promise((resolve, reject) => {
      const entry = { pred, resolve, timer: null, label };
      entry.timer = setTimeout(() => {
        const i = this.#pending.indexOf(entry);
        if (i >= 0) this.#pending.splice(i, 1);
        reject(new Error(`等待 ${label} 超时（${ms}ms）`));
      }, ms);
      this.#pending.push(entry);
    });
  }

  /** 当前 roster。未注册走只读探针，已注册把 list_peers 发给 broker。 */
  async listPeers(ms = 5000) {
    const reply = this.waitFor(
      (env) => env.body && env.body.type === "list_peers_reply",
      ms,
      "list_peers_reply"
    );
    if (this.address) {
      this.#write({
        from: this.address,
        to: BROKER_NAME,
        id: uuidv7(),
        re: null,
        body: { type: "list_peers" },
      });
    } else {
      this.#write({ type: "list_peers" });
    }
    return (await reply).body.peers;
  }

  close() {
    this.#closed = true;
    for (const entry of this.#pending.splice(0)) clearTimeout(entry.timer);
    try {
      this.#socket.end();
    } catch {
      /* already gone */
    }
  }

  #write(obj) {
    if (this.#closed) throw new Error("broker 连接已关闭");
    this.#socket.write(JSON.stringify(obj) + "\n");
  }

  #ingest(chunk) {
    this.#buffer += chunk;
    let nl;
    while ((nl = this.#buffer.indexOf("\n")) >= 0) {
      const line = this.#buffer.slice(0, nl);
      this.#buffer = this.#buffer.slice(nl + 1);
      if (!line) continue;
      let env;
      try {
        env = JSON.parse(line);
      } catch {
        continue; // 不是 JSON 就当噪声丢掉
      }
      this.#dispatch(env);
    }
  }

  #dispatch(env) {
    for (let i = 0; i < this.#pending.length; i++) {
      let matched = false;
      try {
        matched = this.#pending[i].pred(env);
      } catch {
        matched = false;
      }
      if (!matched) continue;
      const [entry] = this.#pending.splice(i, 1);
      clearTimeout(entry.timer);
      entry.resolve(env);
      return;
    }
    this.#backlog.push(env);
    if (this.#backlog.length > 200) this.#backlog.splice(0, this.#backlog.length - 200);
  }
}

// ----------------------------------------------------------------------- cli

const USAGE = `peer-rpc —— 同步给 mesh 上的 peer 发消息并拿回复

用法：
  peer-rpc --list
  peer-rpc <peer地址> "<消息>" [选项]

选项：
  --timeout <ms>     等回复的上限，默认 ${DEFAULT_TIMEOUT_MS}
  --name <名字>      注册用的 peer 名，默认 rpc-<pid>（撞名 broker 会加 #N）
  --cwd <路径>       注册用的 cwd，默认当前目录
  --json-body <j>    直接指定结构化 body（JSON 字符串），忽略 <消息>
  --raw              body 就是 <消息> 原字符串，不套 {text,...}
  --body-only        只打印 reply.body
  --pretty           多行缩进输出（人看）
  --no-probe         跳过"目标是否存在"检查（省一次往返）
`;

function parseArgs(argv) {
  const opts = {
    timeout: DEFAULT_TIMEOUT_MS,
    name: null,
    cwd: null,
    jsonBody: null,
    raw: false,
    bodyOnly: false,
    pretty: false,
    noProbe: false,
    list: false,
    positional: [],
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    switch (arg) {
      case "--timeout":
        opts.timeout = Number(argv[++i]);
        break;
      case "--name":
        opts.name = argv[++i];
        break;
      case "--cwd":
        opts.cwd = argv[++i];
        break;
      case "--json-body":
        opts.jsonBody = argv[++i];
        break;
      case "--raw":
        opts.raw = true;
        break;
      case "--body-only":
        opts.bodyOnly = true;
        break;
      case "--pretty":
        opts.pretty = true;
        break;
      case "--no-probe":
        opts.noProbe = true;
        break;
      case "--list":
        opts.list = true;
        break;
      case "-h":
      case "--help":
        opts.help = true;
        break;
      default:
        if (arg.startsWith("--")) throw new Error(`未知选项：${arg}`);
        opts.positional.push(arg);
    }
  }
  if (!Number.isFinite(opts.timeout) || opts.timeout <= 0) {
    throw new Error("--timeout 需要正数毫秒");
  }
  return opts;
}

function emit(payload, { pretty = false, bodyOnly = false } = {}) {
  const value = bodyOnly && payload && payload.reply ? payload.reply.body : payload;
  const text =
    typeof value === "string" ? value : JSON.stringify(value, null, pretty ? 2 : 0);
  process.stdout.write(text + "\n");
}

async function cmdList(opts) {
  const link = new BrokerLink();
  await link.connect(null);
  try {
    const peers = await link.listPeers();
    emit({ status: "ok", peers }, opts);
    return 0;
  } finally {
    link.close();
  }
}

async function cmdAsk(opts) {
  const [to, message] = opts.positional;
  if (!to) throw new Error("缺少 <peer地址>；先用 --list 看有哪些");

  let body;
  if (opts.jsonBody !== null) {
    try {
      body = JSON.parse(opts.jsonBody);
    } catch (err) {
      throw new Error(`--json-body 不是合法 JSON：${err.message}`);
    }
  } else if (message === undefined) {
    throw new Error('缺少 "<消息>"');
  } else if (opts.raw) {
    body = message;
  } else {
    body = { text: message, via: "peer-rpc", expect_reply: true };
  }

  const started = Date.now();
  const link = new BrokerLink();
  const ack = await link.connect({
    name: opts.name || `rpc-${process.pid}`,
    cwd: opts.cwd || process.cwd(),
  });

  try {
    if (!opts.noProbe) {
      const peers = await link.listPeers();
      if (!peers.includes(to)) {
        emit(
          {
            status: "no_such_peer",
            to,
            from_account: ack.address_assigned,
            peers,
            elapsed_ms: Date.now() - started,
            hint: "地址要原样复制 --list 的输出；跨机地址带 <pc>: 前缀。",
          },
          opts
        );
        return 1;
      }
    }

    const id = uuidv7();
    // ack 和回复分开等：ack 只说明 broker 投递了，不代表对方会回
    const ackPromise = link
      .waitFor(
        (env) => env.from === BROKER_NAME && env.re === id && env.body && env.body.type === "ack",
        15000,
        "ack"
      )
      .catch(() => null);
    const replyPromise = link.waitFor(
      (env) => env.re === id && !(env.body && NON_REPLY_TYPES.has(env.body.type)),
      opts.timeout,
      "reply"
    );

    link.send({ from: ack.address_assigned, to, id, re: null, body });

    const ackEnv = await ackPromise;
    let replyEnv;
    try {
      replyEnv = await replyPromise;
    } catch {
      emit(
        {
          status: "timeout",
          to,
          sent_id: id,
          from_account: ack.address_assigned,
          ack: ackEnv ? ackEnv.body : null,
          elapsed_ms: Date.now() - started,
          hint:
            "消息已经投递（ack=received），但对方没在超时内回。" +
            "LLM peer 不保证会回：它可能在忙，或根本没打算回。加大 --timeout 或换人。",
        },
        opts
      );
      return 1;
    }

    emit(
      {
        status: "ok",
        to,
        sent_id: id,
        from_account: ack.address_assigned,
        ack: ackEnv ? ackEnv.body : null,
        reply: { from: replyEnv.from, id: replyEnv.id, re: replyEnv.re, body: replyEnv.body },
        elapsed_ms: Date.now() - started,
      },
      opts
    );
    return 0;
  } finally {
    link.close();
  }
}

async function main(argv) {
  if (argv.includes("-h") || argv.includes("--help")) {
    process.stdout.write(USAGE);
    return 0;
  }
  const opts = parseArgs(argv);
  return opts.list ? cmdList(opts) : cmdAsk(opts);
}

if (require.main === module) {
  main(process.argv.slice(2)).then(
    (code) => process.exit(code),
    (err) => {
      const message = String((err && err.message) || err);
      process.stdout.write(JSON.stringify({ status: "error", error: message }) + "\n");
      if (/缺少|未知选项|不是合法 JSON|需要正数/.test(message)) process.stderr.write(USAGE);
      process.exit(1);
    }
  );
}

module.exports = { BrokerLink, brokerAddress, uuidv7 };
