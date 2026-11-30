# -*- coding: utf-8 -*-
"""回复控制台（随 `wechat_reply.exe` 一起启动的轻量页面）。

两件事：

1. **管理白名单** —— 私聊 / 群聊，增删
2. **配每个会话的概率** —— at / mention / other / 冷却

设计取舍：

* 放在 `code/reply/` 而不是 `code/web/`：打包 reply 时 `code.web` 被 exclude，
  但这个面板要跟常驻回复服务一起起。
* **没有保存按钮**：任何输入 `change` 后防抖 400ms 直接 POST，跟热加载配合
  （配置落盘 → 下一轮 ≤0.2 秒读到新的）。
* 顶部右上角可以放**别的机器的控制台链接**（`panel.links`，`{label, src}`），
  两台机器互挂方便对照。
"""

from __future__ import annotations

import base64
import threading
from typing import Optional

from ..common.config import load_reply_config, save_reply_config
from . import presets as presets_mod
from ..common.logs import get_logger

log = get_logger(__name__)

# 默认只监听本机；`panel.host` 配成 0.0.0.0 就局域网可访问。
DEFAULT_HOST = "0.0.0.0"
# 8767：避开 8765（serve 测试台）和常用端口。
DEFAULT_PORT = 8767

# 内嵌 favicon（16/32/48/64 多尺寸 ICO），单文件部署不额外带资源
_ICO = base64.b64decode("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")

_PAGE = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black">
<meta name="apple-mobile-web-app-title" content="信任名单">
<meta name="theme-color" content="#0d0d0d">
<meta name="format-detection" content="telephone=no">
<title>信任名单</title>
<link rel="icon" type="image/png" sizes="16x16" href="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAYAAAAf8/9hAAAARklEQVR42mNgGAUY4MWLF//RMbJ8VFQUCp8JXTMuQ5E1oxtCPRcQAz60qDGQ7QWvew0oNFleQNdMlAvQNZPkAlyGjAIEAAC5o3Lpop6QeAAAAABJRU5ErkJggg==">
<link rel="icon" type="image/png" sizes="32x32" href="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAAfElEQVR42mNgGAWjYBSMggEGjIQUvHjx4j+xhklISGCYFxUV9X/ZsmU47WGiluXY1EdFRf1Hpkl2ADYfkaIe5nN8ITAKhn8u8LrX8H+bUsPA5AKvew3/kWm65wKYz/GFwCigOBESiiaaJ0J8auiSCPGpGU2Eo2AUjIIhAQA4M0gQRx+c1QAAAABJRU5ErkJggg==">
<link rel="apple-touch-icon" sizes="180x180" href="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAALQAAAC0CAYAAAA9zQYyAAACdklEQVR42u3czW3CQBRG0Q+L7ZThdSpICa4mdaQal5AKsnYxUACbgE08P+cskZCwffUkmGEupZRboBOTW4CgQdAgaBA0ggZBg6BB0CBoBA2CBkGDoEHQCBoEDYIGQYOgETQIGgQNggZBI2gQNAgaBA2CRtAgaBA0CBoEjaBB0CBoEDSCBkGDoEHQIGgEDYIGQYOgQdAIGgQNdbi6BfzFsiwPr63rWt3nvJRSbh4Xz4Rcc9iC5uWQawy76aC3bRsutHmeq4y5lqgnMbvu+JXDQ+31+vdM5yPeP1zQJpT70E3QHuJ778dR0/XMKW1hBRMaBA2Cho6D/o9FhZHvx1GLImcurkxWysRsQnuY3V7/3ulq6VvUrjs2JxG77QSN/dDgHyvgSyEIGgSNoEHQIGgQNAgaQUMc1kj7Pn+/Hl77+fiOpW+aD7nmsAXNyyHXGLbDGmOD/xEx1xK1wxpdd/zK4aF2e/17pvMR73dYo6hxWKOo3zldz5zSFlYwoUHQIGhwWGMssuTURZEzF1cc1ihmE9rD7Pf6905XS9+idt2xOYnYbSdo7IcG/1gBXwpB0CBoBA2CBkGDoEHQxNl2xEphrBRiL4egsdvO2Xaxd9nZdmKOg3HiVw6hdBi1s+0EYlKb0OOF0cJnd7YdmNAgaBA0go6FinE/u7PthOG0IxN6rEBai9nZdkIxmWP7KLHbTtDYDy1o/GMF4lcOEDQIGgSNoEHQIGgQNAgaQYOgQdAgaBA0ggZBg6BB0CBoBA2CBkGDoBE0CBoEDYIGQSNoEDQIGgQNgkbQIGgQNAgaBI2gQdAgaBA0CBpBg6BB0CBoEDSCBkGDoGGHO68Lzp26PBXNAAAAAElFTkSuQmCC">
<style>
:root{--bg:#0d0d0d;--card:#161616;--line:#2b2b2b;--fg:#e8e8e8;--muted:#8a8a8a;
      --ok:#4ade80;--accent:#e8e8e8;--danger:#f87171}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
     font:14px/1.6 -apple-system,"Segoe UI",sans-serif;
     -webkit-user-select:none;user-select:none;-webkit-touch-callout:none;
     /* iOS：去掉点击灰块、禁双击缩放、禁横屏字体放大、禁橡皮筋 */
     -webkit-tap-highlight-color:transparent;
     touch-action:manipulation;
     -webkit-text-size-adjust:100%;
     overscroll-behavior-y:contain;
     /* 安全区：刘海 / 圆角 / home indicator。先写兜底值再覆盖 */
     padding:20px;
     padding-top:calc(20px + env(safe-area-inset-top));
     padding-right:calc(20px + env(safe-area-inset-right));
     padding-bottom:calc(20px + env(safe-area-inset-bottom));
     padding-left:calc(20px + env(safe-area-inset-left));
     min-height:100vh;min-height:100dvh}
input,textarea{-webkit-user-select:text;user-select:text;-webkit-touch-callout:default}
header{display:flex;align-items:center;gap:14px;flex-wrap:wrap;
       margin-bottom:10px}
h1{font-size:18px;margin:0;line-height:28px;flex:0 0 auto;
   user-select:none;-webkit-user-select:none;-webkit-touch-callout:none}
nav{display:flex;gap:8px;flex-wrap:wrap;margin-left:auto}
nav a{display:inline-flex;align-items:center;gap:4px;color:var(--fg);
      text-decoration:none;font-size:13px;border:1px solid var(--line);
      border-radius:6px;padding:3px 10px;transition:border-color .12s,background .12s}
nav a:hover{border-color:#4a4a4a;background:#1a1a1a}
nav a svg{width:11px;height:11px;opacity:.7}
h2{font-size:15px;margin:24px 0 8px;color:var(--accent)}
h2.card-head{display:flex;justify-content:space-between;align-items:center;
             gap:10px;flex-wrap:wrap;margin:0 0 10px}
.head-actions{display:flex;gap:8px;align-items:center}
.head-actions input[type=text]{min-width:150px}
.sub{color:var(--muted);font-size:12px;margin-bottom:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px;margin-bottom:16px}
table{width:100%;border-collapse:collapse}
th,td{padding:6px 8px;text-align:left;border-bottom:1px solid var(--line);font-size:13px}
th{color:var(--muted);font-weight:500;font-size:12px}
.spin{display:inline-flex;align-items:stretch;border:1px solid var(--line);border-radius:6px;
      overflow:hidden;background:#101010}
.spin button{background:#1f1f1f;color:var(--fg);border:0;border-radius:0;
             padding:0 8px;cursor:pointer;font-size:14px;line-height:24px}
.spin button:hover{background:#2e2e2e}
.spin input{background:transparent;border:0;color:var(--fg);text-align:center;
            width:62px;padding:3px 2px;font-size:13px}
.spin input::-webkit-outer-spin-button,
.spin input::-webkit-inner-spin-button{-webkit-appearance:none;margin:0}
input[type=text]{background:#101010;border:1px solid var(--line);color:var(--fg);
     border-radius:6px;padding:0 8px;height:30px;min-width:150px;font-size:13px;
     box-sizing:border-box}
button{background:#1f1f1f;color:var(--fg);border:1px solid var(--line);
       border-radius:6px;padding:0 10px;height:30px;line-height:28px;cursor:pointer;
       font-size:13px;box-sizing:border-box}
button:hover{border-color:var(--accent)}
button.danger{color:var(--danger);border-color:#3d2626}
.tag{font-size:11px;padding:1px 6px;border-radius:999px;border:1px solid var(--line);color:var(--muted)}
.tag.on{color:var(--ok);border-color:#1f3d2a}
/* 三个 label + 一个灰色滑块，滑块宽度就是当前 label 的宽度 */
.tabs{position:relative;display:inline-flex;align-items:center;
      border:1px solid var(--line);border-radius:8px;overflow:hidden;
      background:#101010;padding:0}
.tabs .slider{position:absolute;top:0;bottom:0;left:0;width:0;
              background:#333;border-radius:6px;z-index:0;
              transition:left .18s ease,width .18s ease}
.tab{position:relative;z-index:1;display:flex;align-items:center;
     height:28px;padding:0 14px;font-size:13px;line-height:1;
     color:var(--muted);cursor:pointer;white-space:nowrap;
     transition:color .15s}
.tab:hover{color:var(--fg)}
.tab.active{color:var(--fg)}
.del-x{display:none}
.row-actions{display:flex;gap:6px;align-items:center;justify-content:flex-end;
             flex-wrap:wrap}
.chips{display:flex;gap:4px;margin-right:2px}
.chip{font-size:12px;padding:2px 7px;height:24px;line-height:20px;
      border:1px solid var(--line);border-radius:6px;background:#1a1a1a;
      color:var(--muted);cursor:pointer;transition:color .12s,border-color .12s}
.chip:hover{color:var(--fg);border-color:#4a4a4a}
th:last-child,td:last-child{width:340px}
#msg{position:fixed;left:50%;top:16px;transform:translateX(-50%);
     background:#1f1f1f;color:var(--ok);border:1px solid #35402f;
     padding:8px 20px;border-radius:8px;display:none;font-size:13px;z-index:9;
     box-shadow:0 4px 16px rgba(0,0,0,.5)}
#msg.err{color:var(--danger);border-color:#4a2a2a}
/* 桌面：空间够，不显示切换标签，三块全露出来 */
@media (min-width: 721px) {
  .tabs{display:none}
  .panel{display:block !important}
}

/* 手机竖屏：宽表挤不出去，每个会话改成一张卡（3 行） */
@media (max-width: 720px) {
  body{padding:12px;
       padding-top:calc(12px + env(safe-area-inset-top));
       padding-right:calc(12px + env(safe-area-inset-right));
       padding-bottom:calc(12px + env(safe-area-inset-bottom));
       padding-left:calc(12px + env(safe-area-inset-left))}
  /* 标题 + 外链一行，标签栏换到第二行（宽度跟着文字，不撑满） */
  header{display:grid;grid-template-columns:auto 1fr;gap:10px 12px;
         align-items:center;margin-bottom:0}
  h1{grid-column:1;grid-row:1}
  nav{grid-column:2;grid-row:1;justify-self:end;margin-left:0}
  .tabs{grid-column:1/-1;grid-row:2;justify-self:start;
        width:max-content;margin-bottom:10px}
  .card{margin-top:0}
  .card{padding:12px}
  table.list, table.list tbody{display:block}
  table.list thead{display:none}
  table.list.group tr{grid-template-areas:"name actions" "p1 p2" "p3 p4"}
  table.list.dm tr{grid-template-areas:"name actions" "p1 p2" "p3 p3"}
  table.list tr{display:grid;grid-template-columns:1fr 1fr;gap:10px 14px;
                border:1px solid var(--line);border-radius:10px;padding:12px;
                margin-bottom:10px;background:#101010}
  table.list td{border:0;padding:0;width:auto}
  /* 第一行：名字 + 操作；第二行：@我/提及；第三行：其他/冷却 */
  table.list td:nth-child(1){grid-area:name;align-self:center;font-weight:600;
                             overflow-wrap:anywhere;min-width:0}
  table.group td:nth-child(2){grid-area:p1}
  table.group td:nth-child(3){grid-area:p2}
  table.group td:nth-child(4){grid-area:p3}
  table.group td:nth-child(5){grid-area:p4}
  table.group td:nth-child(6){grid-area:actions;justify-self:end;align-self:center}
  table.dm td:nth-child(2){grid-area:p1}
  table.dm td:nth-child(3){grid-area:p2}
  table.dm td:nth-child(4){grid-area:p3}
  table.dm td:nth-child(5){grid-area:actions;justify-self:end;align-self:center}
  table.list td[data-label]::before{content:attr(data-label);display:block;
                                    font-size:11px;color:var(--muted);margin-bottom:3px}
  table.list .spin{width:100%}
  table.list .spin input{width:100%;min-width:0}
  table.list .row-actions{justify-content:flex-end;align-items:center;
                          flex-wrap:nowrap;gap:8px;min-width:0}
  /* 手机上预设是纯文字，不占视觉重量；三者统一高度，避免上下错位 */
  .chip,table.list .reset-btn,table.list .del-btn{
        display:inline-flex;align-items:center;justify-content:center;
        height:22px;line-height:22px;padding:0;border:0;background:transparent;
        font-size:11px;color:var(--muted);white-space:nowrap;flex:0 0 auto;
        box-sizing:border-box}
  .chip:active,table.list .reset-btn:active{color:var(--fg)}
  .chips{gap:8px;margin-right:0;flex:0 0 auto;display:flex;align-items:center}
  table.list .del-btn{width:22px}
  .del-x{font-size:16px;line-height:1}
  /* 手机上「删除」收成一个不显眼的叉 */
  .del-txt{display:none}
  .del-x{display:inline;font-size:18px;line-height:1}
  button.del-btn{width:26px;height:26px;padding:0;background:transparent;
                 border:0;color:#777}
  button.del-btn:active{color:#aaa}
  /* 默认参数：手机同样拆成卡片（类型一行 + 参数两行） */
  table.def, table.def tbody{display:block}
  table.def thead{display:none}
  table.def.def-dm tr{grid-template-areas:"name name" "p1 p2" "p3 p3"}
  table.def.def-group tr{grid-template-areas:"name name" "p1 p2" "p3 p4"}
  table.def tr{display:grid;grid-template-columns:1fr 1fr;gap:10px 14px;
               border:1px solid var(--line);border-radius:10px;padding:12px;
               margin-bottom:10px;background:#101010}
  table.def td{border:0;padding:0;width:auto}
  table.def td:nth-child(1){grid-area:name;font-weight:600}
  table.def.def-group td:nth-child(2){grid-area:p1}
  table.def.def-group td:nth-child(3){grid-area:p2}
  table.def.def-group td:nth-child(4){grid-area:p3}
  table.def.def-group td:nth-child(5){grid-area:p4}
  table.def.def-dm td:nth-child(2){grid-area:p1}
  table.def.def-dm td:nth-child(3){grid-area:p2}
  table.def.def-dm td:nth-child(4){grid-area:p3}
  table.def td[data-label]::before{content:attr(data-label);display:block;
                                   font-size:11px;color:var(--muted);margin-bottom:3px}
  table.def .spin{width:100%}
  table.def .spin input{width:100%;min-width:0}
  nav a{font-size:12px;padding:2px 10px}
}
</style></head><body>

<header>
  <h1>信任名单</h1>
  <div class="tabs">
    <i class="slider"></i>
    <span class="tab active" data-tab="dm">私聊</span>
    <span class="tab" data-tab="groups">群聊</span>
    <span class="tab" data-tab="def">默认参数</span>
  </div>
  <nav id="links"></nav>
</header>

<div class="card panel" data-panel="dm">
  <h2 class="card-head">
    <span>私聊 <span class="tag" id="dmCount"></span></span>
    <span class="head-actions">
      <input type="text" id="dmNew" placeholder="微信备注或昵称">
      <button onclick="addItem('dm')">添加</button>
    </span>
  </h2>
  <table class="list dm">
    <thead><tr><th>名字</th><th>提及</th><th>其他</th><th>冷却(秒)</th><th></th></tr></thead>
    <tbody id="dmBody"></tbody>
  </table>
</div>

<div class="card panel" data-panel="groups" style="display:none">
  <h2 class="card-head">
    <span>群聊 <span class="tag" id="groupCount"></span></span>
    <span class="head-actions">
      <input type="text" id="groupNew" placeholder="群名">
      <button onclick="addItem('groups')">添加</button>
    </span>
  </h2>
  <table class="list group">
    <thead><tr><th>群名</th><th>@我</th><th>提及</th><th>其他</th><th>冷却(秒)</th><th></th></tr></thead>
    <tbody id="groupBody"></tbody>
  </table>
</div>

<div class="card panel" data-panel="def" style="display:none">
  <h2 style="margin-top:0">默认参数</h2>
  <table class="def def-dm">
    <thead><tr><th>类型</th><th>提及</th><th>其他</th><th>冷却(秒)</th></tr></thead>
    <tbody id="defDm"></tbody>
  </table>
  <table class="def def-group" style="margin-top:12px">
    <thead><tr><th>类型</th><th>@我</th><th>提及</th><th>其他</th><th>冷却(秒)</th></tr></thead>
    <tbody id="defGroup"></tbody>
  </table>
</div>

<div id="msg"></div>

<script>
let CFG = null;
let timer = null;
const FIELD = {at: '@我', mention: '提及', other: '其他',
               cooldown_seconds: '冷却'};

// 预设表由 /api/config 的 presets 字段提供（后端 code/reply/presets.py 是唯一出处）
function presetsOf(kind) {
  return (CFG && CFG.presets && CFG.presets[kind]) || [];
}

function toast(t, err) {
  const m = document.getElementById('msg');
  m.textContent = t; m.className = err ? 'err' : ''; m.style.display = 'block';
  setTimeout(() => m.style.display = 'none', 1800);
}

// 任何改动都走这里：防抖 400ms 后立即保存（没有保存按钮）
function touch(msg) {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    try {
      const r = await (await fetch('/api/config', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(CFG)
      })).json();
      if (!r.ok) { toast(r.message || '保存失败', true); return; }
      toast(msg || '已保存');
    } catch (e) { toast('网络错误: ' + e, true); }
  }, 400);
}

function spin(value, step, min, max, onchange) {
  const wrap = document.createElement('span');
  wrap.className = 'spin';
  const dec = document.createElement('button');
  dec.textContent = '−'; dec.type = 'button';
  const inp = document.createElement('input');
  inp.type = 'number'; inp.step = step; inp.value = value;
  inp.min = min; inp.max = max;
  const inc = document.createElement('button');
  inc.textContent = '+'; inc.type = 'button';

  const clamp = v => Math.min(max, Math.max(min, +(+v).toFixed(4)));
  const fire = v => { inp.value = clamp(v); onchange(clamp(v)); };
  dec.onclick = () => fire(+inp.value - step);
  inc.onclick = () => fire(+inp.value + step);
  inp.onchange = () => fire(inp.value);
  wrap.append(dec, inp, inc);
  return wrap;
}

function ovOf(name) {
  CFG.reply_overrides = CFG.reply_overrides || {};
  return CFG.reply_overrides[name] || (CFG.reply_overrides[name] = {});
}

function effOf(kind, name) {
  const base = Object.assign({}, CFG.reply_defaults[kind] || {});
  return Object.assign(base, (CFG.reply_overrides || {})[name] || {});
}

// 长按标题切「局域网 / Tailscale」两套外链地址（隐藏功能，不改布局）
let tailMode = false;

function renderLinks() {
  const nav = document.getElementById('links');
  nav.innerHTML = '';
  ((CFG.panel || {}).links || []).forEach(l => {
    if (!l || !l.src) return;
    const a = document.createElement('a');
    a.href = (tailMode && l.tail) ? l.tail : l.src;
    a.target = '_blank'; a.rel = 'noopener';
    a.innerHTML = '<span></span><svg viewBox="0 0 12 12" fill="none" '
      + 'stroke="currentColor" stroke-width="1.4" stroke-linecap="round" '
      + 'stroke-linejoin="round"><path d="M4 8L8 4M8 4H4.6M8 4V7.4"/></svg>';
    a.firstChild.textContent = l.label || l.src;
    nav.appendChild(a);
  });
}

function renderDefaults() {
  const build = (tb, kind, label, fields) => {
    tb.innerHTML = '';
    const d = CFG.reply_defaults[kind] || (CFG.reply_defaults[kind] = {});
    const tr = document.createElement('tr');
    tr.innerHTML = `<td>${label}</td>`;
    fields.forEach(f => {
      const td = document.createElement('td');
      td.dataset.label = FIELD[f];
      td.appendChild(spin(d[f] ?? 1, 0.05, 0, 1, v => { d[f] = v;
        touch(`${label} ${FIELD[f]} = ${v}`); }));
      tr.appendChild(td);
    });
    const td = document.createElement('td');
    td.dataset.label = FIELD.cooldown_seconds;
    td.appendChild(spin(d.cooldown_seconds ?? 0, 5, 0, 99999, v => {
      d.cooldown_seconds = v;
      touch(`${label} ${FIELD.cooldown_seconds} = ${v}s`); }));
    tr.appendChild(td);
    tb.appendChild(tr);
  };
  build(document.getElementById('defDm'), 'dm', '私聊', ['mention', 'other']);
  build(document.getElementById('defGroup'), 'group', '群聊',
        ['at', 'mention', 'other']);
}

function renderList(listKey) {
  const isDm = listKey === 'dm';
  const tbody = document.getElementById(isDm ? 'dmBody' : 'groupBody');
  const count = document.getElementById(isDm ? 'dmCount' : 'groupCount');
  const kind = isDm ? 'dm' : 'group';
  tbody.innerHTML = '';
  const items = CFG[listKey] || [];
  count.textContent = items.length + ' 个';

  items.forEach((name, idx) => {
    const eff = effOf(kind, name);
    const hasOv = !!(CFG.reply_overrides || {})[name];
    const tr = document.createElement('tr');

    tr.dataset.name = name;
    const nameTd = document.createElement('td');
    nameTd.textContent = name;
    tr.appendChild(nameTd);

    // 私聊没有 @；名字出现按 mention 档（必回），所以只有提及/其他两档
    (isDm ? ['mention', 'other'] : ['at', 'mention', 'other']).forEach(f => {
      const td = document.createElement('td');
      td.dataset.label = FIELD[f];
      td.appendChild(spin(eff[f] ?? 1, 0.05, 0, 1, v => {
        ovOf(name)[f] = v;
        syncRow(listKey, name);       // 只切标签/按钮显隐，不重建整表
        touch(`${name} ${FIELD[f]} = ${v}`);
      }));
      tr.appendChild(td);
    });

    const cdTd = document.createElement('td');
    cdTd.dataset.label = FIELD.cooldown_seconds;
    cdTd.appendChild(spin(eff.cooldown_seconds ?? 0, 5, 0, 99999, v => {
      ovOf(name).cooldown_seconds = v;
      syncRow(listKey, name);
      touch(`${name} ${FIELD.cooldown_seconds} = ${v}s`);
    }));
    tr.appendChild(cdTd);

    const actTd = document.createElement('td');
    const wrap = document.createElement('div');
    wrap.className = 'row-actions';

    const chips = document.createElement('span');
    chips.className = 'chips';
    presetsOf(kind).forEach(pr => {
      const c = document.createElement('button');
      c.className = 'chip';
      c.textContent = pr.label;
      c.onclick = () => {
        Object.assign(ovOf(name), pr.values);
        renderList(listKey);
        touch(`${name} → ${pr.label}`);
      };
      chips.appendChild(c);
    });
    wrap.appendChild(chips);

    const b = document.createElement('button');
    b.textContent = '恢复默认';
    b.className = 'reset-btn';
    b.style.visibility = hasOv ? 'visible' : 'hidden';
    b.onclick = () => {
      if (!confirm(`把「${name}」的参数恢复成默认？`)) return;
      delete CFG.reply_overrides[name];
      renderList(listKey); touch(`${name} 已恢复默认`);
    };
    wrap.appendChild(b);
    const del = document.createElement('button');
    del.className = 'danger del-btn';
    del.innerHTML = '<span class="del-txt">删除</span><span class="del-x">×</span>';
    del.onclick = () => {
      if (!confirm(`从信任名单里删除「${name}」？`)) return;
      CFG[listKey].splice(idx, 1);
      if (CFG.reply_overrides) delete CFG.reply_overrides[name];
      renderList(listKey); touch(`已删除 ${name}`);
    };
    wrap.appendChild(del);
    actTd.appendChild(wrap);
    tr.appendChild(actTd);
    tbody.appendChild(tr);
  });
}

// 改值后只同步这一行的「恢复默认」按钮显隐（避免整表重建抖动）
function syncRow(listKey, name) {
  const tbody = document.getElementById(listKey === 'dm' ? 'dmBody' : 'groupBody');
  const hasOv = !!(CFG.reply_overrides || {})[name];
  tbody.querySelectorAll('tr').forEach(tr => {
    if (tr.dataset.name !== name) return;
    const btn = tr.querySelector('.reset-btn');
    if (btn) btn.style.visibility = hasOv ? 'visible' : 'hidden';
  });
}

function moveSlider() {
  const tabs = document.querySelector('.tabs');
  if (!tabs) return;
  const active = tabs.querySelector('.tab.active');
  const slider = tabs.querySelector('.slider');
  if (!active || !slider) return;
  slider.style.left = active.offsetLeft + 'px';
  slider.style.width = active.offsetWidth + 'px';
}

function bindTitleLongPress() {
  const h1 = document.querySelector('h1');
  if (!h1) return;
  let timer = null, fired = false, startPt = null;

  const fire = () => {
    fired = true;
    tailMode = !tailMode;
    try { localStorage.setItem('tailMode', tailMode ? '1' : '0'); } catch (e) {}
    renderLinks();
    toast(tailMode ? '外链已切到 Tailscale' : '外链已切回局域网');
  };
  const cancel = () => clearTimeout(timer);

  // 触摸和鼠标是两套事件：pointerdown 在手机上会被系统的
  // 「滚动/长按选词」打断成 pointercancel，所以这里分开绑。
  const start = (e) => {
    fired = false;
    const t = (e && e.touches && e.touches[0]) || e || {};
    startPt = {x: t.clientX || 0, y: t.clientY || 0};
    // preventDefault 挡住长按选词和系统菜单（只作用在这个小标题上）
    if (e && e.cancelable) e.preventDefault();
    const sel = window.getSelection && window.getSelection();
    if (sel && sel.rangeCount) sel.removeAllRanges();
    clearTimeout(timer);
    timer = setTimeout(fire, 600);
  };

  // 手指/鼠标动了才取消（给 12px 容差，避免手抖误判）
  const maybeCancel = (e) => {
    if (!startPt) { cancel(); return; }
    const t = (e && e.touches && e.touches[0]) || e || {};
    const dx = Math.abs((t.clientX || 0) - startPt.x);
    const dy = Math.abs((t.clientY || 0) - startPt.y);
    if (dx > 12 || dy > 12) cancel();
  };

  h1.addEventListener('touchstart', start, {passive: false});
  h1.addEventListener('touchmove', maybeCancel, {passive: true});
  h1.addEventListener('touchend', cancel);
  h1.addEventListener('touchcancel', cancel);

  h1.addEventListener('mousedown', start);
  h1.addEventListener('mousemove', maybeCancel);
  h1.addEventListener('mouseup', cancel);
  h1.addEventListener('mouseleave', cancel);

  h1.addEventListener('contextmenu', e => e.preventDefault());
  h1.addEventListener('click', e => { if (fired) e.preventDefault(); });
}

function bindTabs() {
  document.querySelectorAll('.tab').forEach(b => {
    b.onclick = () => {
      document.querySelectorAll('.tab').forEach(x =>
        x.classList.toggle('active', x === b));
      document.querySelectorAll('.panel').forEach(p => {
        p.style.display = (p.dataset.panel === b.dataset.tab) ? '' : 'none';
      });
      moveSlider();
    };
  });
  moveSlider();
  window.addEventListener('resize', moveSlider);
}

function render() {
  renderLinks();
  renderDefaults();
  renderList('dm');
  renderList('groups');
}

async function load() {
  const r = await (await fetch('/api/config')).json();
  if (!r.ok) { toast(r.message || '载入失败', true); return; }
  CFG = r.data;
  CFG.reply_overrides = CFG.reply_overrides || {};
  try { tailMode = localStorage.getItem('tailMode') === '1'; } catch (e) {}
  render();
  bindTabs();
  bindTitleLongPress();
}

function addItem(listKey) {
  const inp = document.getElementById(listKey === 'dm' ? 'dmNew' : 'groupNew');
  const v = (inp.value || '').trim();
  if (!v) return;
  CFG[listKey] = CFG[listKey] || [];
  if (!CFG[listKey].includes(v)) CFG[listKey].push(v);
  inp.value = '';
  renderList(listKey);
  touch(`已添加 ${v}`);
}

load();
</script>
</body></html>
"""


def _merge_save(patch: dict) -> dict:
    """只接受白名单、三档参数和 panel.links，其他字段保持原样。"""
    allowed = ("enabled", "dm", "groups", "reply_defaults", "reply_overrides")
    clean = {k: patch[k] for k in allowed if k in patch}
    if isinstance(patch.get("panel"), dict):
        old = load_reply_config().get("panel") or {}
        old = dict(old) if isinstance(old, dict) else {}
        # 只允许网页改 links（host/port 是本地文件的事）
        if "links" in patch["panel"]:
            old["links"] = patch["panel"]["links"]
        clean["panel"] = old
    return save_reply_config(clean)


def create_app():
    from flask import Flask, jsonify, request, Response

    app = Flask("wechat-reply-panel")
    app.config["JSON_AS_ASCII"] = False

    _NO_CACHE = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                 "Pragma": "no-cache", "Expires": "0"}

    @app.get("/")
    def index():
        r = Response(_PAGE, mimetype="text/html")
        r.headers.update(_NO_CACHE)
        return r

    @app.get("/icon.ico")
    @app.get("/favicon.ico")
    def favicon():
        # 两条路由都接：HTML 里写 /icon.ico，浏览器还会自己探 /favicon.ico
        r = Response(_ICO, mimetype="image/x-icon")
        r.headers["Cache-Control"] = "no-cache"
        return r

    @app.get("/api/config")
    def get_config():
        try:
            cfg = load_reply_config()
            # 预设表由后端给（唯一出处 code/reply/presets.py），前端不再硬编码
            cfg["presets"] = presets_mod.as_panel_payload()
            return jsonify({"ok": True, "data": cfg})
        except Exception as e:
            return jsonify({"ok": False, "message": f"{type(e).__name__}: {e}"})

    @app.post("/api/config")
    def post_config():
        patch = request.get_json(silent=True) or {}
        try:
            _merge_save(patch)
            log.info("控制台改了回复配置")
            return jsonify({"ok": True})
        except Exception as e:
            return jsonify({"ok": False, "message": f"{type(e).__name__}: {e}"})

    return app


def serve(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    """阻塞启动（werkzeug，够用了；threaded 防一个慢请求卡住页面）。"""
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
