#!/usr/bin/env node
/**
 * selftest —— 不依赖 herdr、不麻烦真人 agent 的自测。
 *
 * 做法：本进程自己注册成两个假 peer（echo / mute），再用子进程跑真实 CLI，
 * 覆盖 ok / no_such_peer / timeout 三条路径。只要求 broker 在跑。
 */
"use strict";

const { execFile } = require("node:child_process");
const os = require("node:os");
const path = require("node:path");
const crypto = require("node:crypto");

const { BrokerLink } = require("../peer-rpc.js");

const CLI = path.join(__dirname, "..", "peer-rpc.js");
const NON_REPLY = new Set(["ack", "peer_joined", "peer_left", "list_peers_reply", "transport_error"]);

function runCli(args, timeoutMs = 40000) {
  return new Promise((resolve) => {
    execFile(
      process.execPath,
      [CLI, ...args],
      { timeout: timeoutMs, encoding: "utf8" },
      (err, stdout) => {
        const line = String(stdout || "").trim().split("\n").pop() || "";
        let parsed = null;
        try {
          parsed = JSON.parse(line);
        } catch {
          /* leave null */
        }
        resolve({ code: err && typeof err.code === "number" ? err.code : 0, parsed, raw: line });
      }
    );
  });
}

/** 注册一个假 peer，按 mode 决定收到消息后回不回。 */
async function startFakePeer(mode) {
  const link = new BrokerLink();
  const ack = await link.connect({
    name: `selftest-${mode}-${crypto.randomBytes(3).toString("hex")}`,
    cwd: os.tmpdir(),
  });
  let alive = true;
  (async () => {
    while (alive) {
      let env;
      try {
        env = await link.waitFor(
          (e) => !(e.body && NON_REPLY.has(e.body.type)),
          60000,
          "fake-peer inbound"
        );
      } catch {
        return;
      }
      if (mode === "mute") continue;
      link.send({
        from: ack.address_assigned,
        to: env.from,
        id: crypto.randomUUID(),
        re: env.id,
        body: { echo: env.body, answered_by: ack.address_assigned },
      });
    }
  })();
  return {
    address: ack.address_assigned,
    stop() {
      alive = false;
      link.close();
    },
  };
}

async function main() {
  const checks = [];
  const record = (name, pass, detail) => {
    checks.push({ name, pass, detail });
    process.stderr.write(`${pass ? "PASS" : "FAIL"}  ${name}${pass ? "" : "  " + JSON.stringify(detail)}\n`);
  };

  const echo = await startFakePeer("echo");
  const mute = await startFakePeer("mute");

  try {
    const list = await runCli(["--list"]);
    record(
      "--list 能列出 peer",
      list.parsed && list.parsed.status === "ok" && Array.isArray(list.parsed.peers),
      list.parsed || list.raw
    );

    const ok = await runCli([echo.address, "selftest ping", "--timeout", "20000"]);
    record(
      "echo peer 同步拿到回复",
      ok.parsed &&
        ok.parsed.status === "ok" &&
        ok.parsed.reply &&
        ok.parsed.reply.body &&
        ok.parsed.reply.body.echo &&
        ok.parsed.ack &&
        ok.parsed.ack.status === "received",
      ok.parsed || ok.raw
    );

    const nope = await runCli([`${os.tmpdir()}@no-such-peer-xyz`, "hi", "--timeout", "5000"]);    record(
      "目标不存在 → no_such_peer（不等超时）",
      nope.parsed && nope.parsed.status === "no_such_peer" && nope.code === 1,
      nope.parsed || nope.raw
    );

    const bodyOnly = await runCli([echo.address, "selftest body-only", "--timeout", "20000", "--body-only"]);
    record(
      "--body-only 只输出 reply.body",
      bodyOnly.parsed && bodyOnly.parsed.echo && bodyOnly.parsed.answered_by,
      bodyOnly.parsed || bodyOnly.raw
    );

    const t0 = Date.now();
    const to = await runCli([mute.address, "hi", "--timeout", "3000"]);
    const elapsed = Date.now() - t0;
    record(
      "对方只收不回 → timeout，但 ack 仍是 received",
      to.parsed &&
        to.parsed.status === "timeout" &&
        to.parsed.ack &&
        to.parsed.ack.status === "received" &&
        to.code === 1 &&
        elapsed < 20000,
      to.parsed || to.raw
    );
  } finally {
    echo.stop();
    mute.stop();
  }

  const failed = checks.filter((c) => !c.pass);
  process.stdout.write(
    JSON.stringify({ total: checks.length, passed: checks.length - failed.length, failed: failed.length, ok: failed.length === 0, checks }, null, 2) +
      "\n"
  );
  return failed.length === 0 ? 0 : 1;
}

main().then(
  (code) => process.exit(code),
  (err) => {
    process.stdout.write(JSON.stringify({ status: "error", error: String((err && err.message) || err) }) + "\n");
    process.exit(1);
  }
);
