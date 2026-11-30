# -*- coding: utf-8 -*-
"""回复控制台（随 `wechat_reply.exe` 一起启动的轻量页面）。

只做两件事：

1. **管理白名单** —— 私聊 / 群聊，增删
2. **配每个会话的概率** —— at / mention / other / 冷却，随手改随手生效

为什么放在 reply 模块里而不是 `code/web/server.py`：
打包 reply 时 `code.web` 被 exclude（那是测试台，只有网页按钮），
但这个面板要跟常驻回复服务一起起，所以放在 `code/reply/` 下。

配置读写走 `code.common.config.load_reply_config()` / `save_reply_config()`，
保存后下一轮（≤0.2 秒）自动生效，不用重启。
"""

from __future__ import annotations

import json
import os
import threading
from typing import Optional

from ..common.config import load_reply_config, save_reply_config
from ..common.logs import get_logger

log = get_logger(__name__)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8766

_PAGE = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>微信回复控制台</title>
<style>
:root{--bg:#0f1115;--card:#171a21;--line:#262b36;--fg:#e6e8ec;--muted:#8b93a3;
      --ok:#4ade80;--warn:#fbbf24;--accent:#60a5fa}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
     font:14px/1.6 -apple-system,"Segoe UI",sans-serif;padding:20px}
h1{font-size:18px;margin:0 0 4px}
h2{font-size:15px;margin:24px 0 8px;color:var(--accent)}
.sub{color:var(--muted);font-size:12px;margin-bottom:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px;margin-bottom:16px}
table{width:100%;border-collapse:collapse}
th,td{padding:6px 8px;text-align:left;border-bottom:1px solid var(--line);font-size:13px}
th{color:var(--muted);font-weight:500;font-size:12px}
input[type=text],input[type=number]{background:#0b0d11;border:1px solid var(--line);
     color:var(--fg);border-radius:6px;padding:4px 6px;width:88px;font-size:13px}
input[type=text]{width:auto;min-width:120px}
input[type=number]{width:72px}
button{background:#232838;color:var(--fg);border:1px solid var(--line);
       border-radius:6px;padding:5px 10px;cursor:pointer;font-size:13px}
button:hover{border-color:var(--accent)}
button.primary{background:var(--accent);color:#0b0d11;border-color:var(--accent);font-weight:600}
button.danger{color:#f87171;border-color:#3a2228}
.tag{font-size:11px;padding:1px 6px;border-radius:999px;border:1px solid var(--line);color:var(--muted)}
.tag.on{color:var(--ok);border-color:#1f3d2a}
#msg{position:fixed;right:20px;bottom:20px;background:#1f3d2a;color:var(--ok);
     padding:10px 16px;border-radius:8px;display:none;font-size:13px}
#msg.err{background:#3a2228;color:#f87171}
.row-actions{display:flex;gap:6px}
</style></head><body>

<h1>微信回复控制台</h1>
<div class="sub">保存后 ≤0.2 秒生效（回复模块每轮重读配置，不用重启）。
三档概率 <code>1.0 = 必回</code>：<code>at</code> 群里@我 · <code>mention</code> 只提到名字 · <code>other</code> 其他。</div>

<div class="card">
  <h2 style="margin-top:0">默认参数（没单独配的会话用它）</h2>
  <table>
    <thead><tr><th>类型</th><th>at</th><th>mention</th><th>other</th><th>冷却(秒)</th></tr></thead>
    <tbody id="defaults"></tbody>
  </table>
</div>

<div class="card">
  <h2 style="margin-top:0">私聊白名单 <span class="tag" id="dmCount"></span></h2>
  <table>
    <thead><tr><th>名字 / wxid</th><th>at</th><th>mention</th><th>other</th><th>冷却</th><th></th></tr></thead>
    <tbody id="dmBody"></tbody>
  </table>
  <div style="margin-top:10px;display:flex;gap:8px">
    <input type="text" id="dmNew" placeholder="加私聊：名字或 wxid">
    <button onclick="addItem('dm')">添加</button>
  </div>
</div>

<div class="card">
  <h2 style="margin-top:0">群聊白名单 <span class="tag" id="groupCount"></span></h2>
  <table>
    <thead><tr><th>群名 / @chatroom</th><th>at</th><th>mention</th><th>other</th><th>冷却</th><th></th></tr></thead>
    <tbody id="groupBody"></tbody>
  </table>
  <div style="margin-top:10px;display:flex;gap:8px">
    <input type="text" id="groupNew" placeholder="加群：群名或 xxx@chatroom">
    <button onclick="addItem('groups')">添加</button>
  </div>
</div>

<div class="card" style="display:flex;gap:10px;align-items:center">
  <button class="primary" onclick="save()">保存</button>
  <button onclick="load()">重新载入</button>
  <span class="sub" style="margin:0" id="status"></span>
</div>

<div id="msg"></div>

<script>
let CFG = null;

function toast(t, err) {
  const m = document.getElementById('msg');
  m.textContent = t; m.className = err ? 'err' : ''; m.style.display = 'block';
  setTimeout(() => m.style.display = 'none', 2200);
}

// 某会话最终生效的参数 = defaults + override
function effective(list, key) {
  const kind = key === 'dm' ? 'dm' : 'group';
  const base = Object.assign({}, CFG.reply_defaults[kind] || {});
  const ov = (CFG.reply_overrides || {})[list[key]] || {};
  return Object.assign(base, ov);
}

function num(v, step, onchange) {
  const i = document.createElement('input');
  i.type = 'number'; i.step = step; i.value = v; i.onchange = onchange;
  return i;
}

function renderDefaults() {
  const tb = document.getElementById('defaults');
  tb.innerHTML = '';
  [['dm', '私聊'], ['group', '群聊']].forEach(([k, label]) => {
    const d = CFG.reply_defaults[k] || {};
    const tr = document.createElement('tr');
    tr.innerHTML = `<td>${label}</td>`;
    ['at', 'mention', 'other'].forEach(f => {
      const td = document.createElement('td');
      td.appendChild(num(d[f], 0.05, e => { CFG.reply_defaults[k][f] = +e.target.value; }));
      tr.appendChild(td);
    });
    const td = document.createElement('td');
    td.appendChild(num(d.cooldown_seconds, 1, e => { CFG.reply_defaults[k].cooldown_seconds = +e.target.value; }));
    tr.appendChild(td);
    tb.appendChild(tr);
  });
}

function renderList(listKey) {
  const tbody = document.getElementById(listKey === 'dm' ? 'dmBody' : 'groupBody');
  const count = document.getElementById(listKey === 'dm' ? 'dmCount' : 'groupCount');
  tbody.innerHTML = '';
  const items = CFG[listKey] || [];
  count.textContent = items.length + ' 个';
  items.forEach((name, idx) => {
    const eff = effective(listKey, [name]) !== undefined ? (function(){
      const kind = listKey === 'dm' ? 'dm' : 'group';
      const base = Object.assign({}, CFG.reply_defaults[kind] || {});
      const ov = (CFG.reply_overrides || {})[name] || {};
      return Object.assign(base, ov);
    })() : {};
    const hasOv = !!(CFG.reply_overrides || {})[name];
    const tr = document.createElement('tr');
    const nameTd = document.createElement('td');
    nameTd.textContent = name;
    if (hasOv) {
      const t = document.createElement('span');
      t.className = 'tag on'; t.textContent = '自定义';
      nameTd.appendChild(document.createTextNode(' ')); nameTd.appendChild(t);
    }
    tr.appendChild(nameTd);
    ['at', 'mention', 'other'].forEach(f => {
      const td = document.createElement('td');
      td.appendChild(num(eff[f], 0.05, e => {
        CFG.reply_overrides[name] = CFG.reply_overrides[name] || {};
        CFG.reply_overrides[name][f] = +e.target.value;
        renderList(listKey);
      }));
      tr.appendChild(td);
    });
    const cdTd = document.createElement('td');
    cdTd.appendChild(num(eff.cooldown_seconds, 1, e => {
      CFG.reply_overrides[name] = CFG.reply_overrides[name] || {};
      CFG.reply_overrides[name].cooldown_seconds = +e.target.value;
      renderList(listKey);
    }));
    tr.appendChild(cdTd);

    const actTd = document.createElement('td');
    const wrap = document.createElement('div');
    wrap.className = 'row-actions';
    if (hasOv) {
      const b = document.createElement('button');
      b.textContent = '恢复默认';
      b.onclick = () => { delete CFG.reply_overrides[name]; renderList(listKey); };
      wrap.appendChild(b);
    }
    const del = document.createElement('button');
    del.className = 'danger'; del.textContent = '删除';
    del.onclick = () => {
      CFG[listKey].splice(idx, 1);
      delete CFG.reply_overrides[name];
      renderList(listKey);
    };
    wrap.appendChild(del);
    actTd.appendChild(wrap);
    tr.appendChild(actTd);
    tbody.appendChild(tr);
  });
}

function render() {
  renderDefaults();
  renderList('dm');
  renderList('groups');
  document.getElementById('status').textContent =
    'self_name=' + CFG.self_name + ' · peer=' + CFG.peer +
    ' · 开关=' + (CFG.enabled ? '开' : '关');
}

async function load() {
  const r = await (await fetch('/api/config')).json();
  if (!r.ok) { toast(r.message || '载入失败', true); return; }
  CFG = r.data;
  CFG.reply_overrides = CFG.reply_overrides || {};
  render();
}

async function save() {
  const r = await (await fetch('/api/config', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(CFG)
  })).json();
  toast(r.ok ? '已保存，≤0.2 秒生效' : (r.message || '保存失败'), !r.ok);
  if (r.ok) load();
}

function addItem(listKey) {
  const inp = document.getElementById(listKey === 'dm' ? 'dmNew' : 'groupNew');
  const v = (inp.value || '').trim();
  if (!v) return;
  CFG[listKey] = CFG[listKey] || [];
  if (!CFG[listKey].includes(v)) CFG[listKey].push(v);
  inp.value = '';
  renderList(listKey);
}

load();
</script>
</body></html>
"""


def _merge_save(patch: dict) -> dict:
    """只接受白名单和三档参数这几块，其他字段保持原样。"""
    allowed = ("enabled", "dm", "groups", "reply_defaults", "reply_overrides")
    clean = {k: patch[k] for k in allowed if k in patch}
    return save_reply_config(clean)


def create_app():
    from flask import Flask, jsonify, request, Response

    app = Flask("wechat-reply-panel")
    app.config["JSON_AS_ASCII"] = False

    @app.get("/")
    def index():
        return Response(_PAGE, mimetype="text/html; charset=utf-8")

    @app.get("/api/config")
    def get_config():
        try:
            cfg = load_reply_config()
            return jsonify({"ok": True, "data": cfg})
        except Exception as e:
            return jsonify({"ok": False, "message": f"{type(e).__name__}: {e}"})

    @app.post("/api/config")
    def post_config():
        patch = request.get_json(silent=True) or {}
        try:
            _merge_save(patch)
            log.info("控制台保存了回复配置")
            return jsonify({"ok": True})
        except Exception as e:
            return jsonify({"ok": False, "message": f"{type(e).__name__}: {e}"})

    return app


def serve(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    """阻塞启动（内部用 werkzeug，够用了）。"""
    app = create_app()
    log.info("回复控制台: http://%s:%s/", host, port)
    app.run(host=host, port=port, debug=False, use_reloader=False,
            threaded=True)


def start_in_thread(host: str = DEFAULT_HOST,
                    port: int = DEFAULT_PORT) -> Optional[threading.Thread]:
    """起一个后台线程跑面板（回复模块启动时调用）。"""
    try:
        import flask  # noqa: F401
    except ImportError:
        log.warning("没装 flask，回复控制台不启动")
        return None
    th = threading.Thread(target=serve, args=(host, port), daemon=True,
                          name="reply-panel")
    th.start()
    return th
