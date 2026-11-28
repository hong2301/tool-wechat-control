# -*- coding: utf-8 -*-
"""局域网可访问的测试页面（Flask）。

用途：不开终端也能点按钮测试——状态、发消息、发文件、待回复列表、监听开关、点位。

    python code/cli.py serve --port 8765
    浏览器打开 http://<本机IP>:8765

页面只调用本项目已有的功能函数，不额外实现业务逻辑。
"""

from __future__ import annotations

import os
import threading

from ..atom import wx_window
from ..common import config
from ..common.logs import get_logger
from ..func import f_monitor, f_status, send_file_to, send_text_to, send_to

log = get_logger(__name__)

_monitor_state = {"thread": None, "stop": None, "info": {}}
_lock = threading.Lock()


PAGE = """<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>微信控制器 · 测试台</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin:0; font:14px/1.5 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
         background:#14161a; color:#d7dae0; }
  header { padding:14px 18px; background:#1b1e24; border-bottom:1px solid #2a2f38;
           display:flex; align-items:center; gap:12px; flex-wrap:wrap; }
  header h1 { font-size:16px; margin:0; font-weight:600; }
  .pill { font-size:12px; padding:2px 8px; border-radius:999px; background:#2a2f38; }
  .pill.ok { background:#1f5135; color:#9be3b4; }
  .pill.bad { background:#5a2328; color:#f2a7ad; }
  main { max-width:1100px; margin:0 auto; padding:18px; display:grid; gap:16px;
         grid-template-columns:repeat(auto-fit,minmax(340px,1fr)); }
  .card { background:#1b1e24; border:1px solid #2a2f38; border-radius:12px; padding:14px; }
  .card h2 { font-size:14px; margin:0 0 10px; color:#9aa4b2; font-weight:600; }
  label { display:block; font-size:12px; color:#8b95a3; margin:8px 0 4px; }
  input, textarea, select { width:100%; padding:9px 10px; border-radius:8px;
    border:1px solid #333a45; background:#11141a; color:#e6e9ee; font:inherit; }
  textarea { min-height:76px; resize:vertical; }
  button { margin-top:10px; padding:9px 14px; border:0; border-radius:8px;
    background:#2f6fed; color:#fff; font:inherit; cursor:pointer; }
  button.ghost { background:#2a2f38; }
  button.danger { background:#b23b45; }
  button:disabled { opacity:.5; cursor:default; }
  .row { display:flex; gap:8px; flex-wrap:wrap; }
  .row > * { flex:1; }
  table { width:100%; border-collapse:collapse; font-size:13px; }
  th, td { text-align:left; padding:6px 8px; border-bottom:1px solid #262b33; }
  th { color:#8b95a3; font-weight:500; }
  pre { margin:10px 0 0; padding:10px; background:#0f1216; border-radius:8px;
        max-height:260px; overflow:auto; font-size:12px; white-space:pre-wrap;
        color:#a8b3c1; }
  .muted { color:#6f7987; font-size:12px; }
</style>
</head>
<body>
<header>
  <h1>微信控制器 · 测试台</h1>
  <span id="st" class="pill">检查中…</span>
  <span class="muted" id="stDetail"></span>
</header>

<main>
  <section class="card">
    <h2>状态</h2>
    <div id="statusBox" class="muted">—</div>
    <div class="row">
      <button class="ghost" onclick="refreshAll()">刷新</button>
      <button class="ghost" onclick="api('POST','/api/init',{}).then(show)">窗口初始化</button>
    </div>
  </section>

  <section class="card">
    <h2>发送</h2>
    <label>联系人 / 群聊</label>
    <input id="contact" value="文件传输助手">
    <label>文本</label>
    <textarea id="text" placeholder="要发送的文字"></textarea>
    <label>文件绝对路径（可选）</label>
    <input id="file" placeholder="D:/path/a.pdf">
    <div class="row">
      <button onclick="send('text')">发文本</button>
      <button onclick="send('file')">发文件</button>
      <button class="ghost" onclick="send('both')">两个都发</button>
    </div>
  </section>

  <section class="card">
    <h2>原子函数（单独测试）</h2>
    <div class="row"><button onclick="atom('window_init')">窗口初始化</button></div>
    <label>加载聊天（contact）</label>
    <div class="row">
      <input id="aContact" value="文件传输助手">
      <button onclick="atom('load_chat')">加载聊天</button>
    </div>
    <label>回复文本（text）</label>
    <div class="row">
      <input id="aText" placeholder="要发送的文字">
      <button onclick="atom('send_text')">回复文本</button>
    </div>
    <label>发送文件（path）</label>
    <div class="row">
      <input id="aPath" placeholder="D:/path/a.pdf">
      <button onclick="atom('send_file')">发送文件</button>
    </div>
    <label>点击坐标（客户区）</label>
    <div class="row">
      <input id="aX" type="number" placeholder="x">
      <input id="aY" type="number" placeholder="y">
      <button onclick="atom('click')">点击</button>
    </div>
    <label>输入文字（当前焦点）</label>
    <div class="row">
      <input id="aType" placeholder="abc">
      <button onclick="atom('type')">输入</button>
      <button class="ghost" onclick="atom('enter')">回车</button>
    </div>
    <div class="row">
      <button class="ghost" onclick="atom('switch_hidden')">切到隐藏桌面</button>
      <button class="ghost" onclick="atom('switch_main')">切回主桌面</button>
    </div>
  </section>

  <section class="card">
    <h2>待回复列表</h2>
    <div id="pendingBox" class="muted">—</div>
    <div class="row">
      <button class="ghost" onclick="loadPending()">刷新</button>
    </div>
  </section>

  <section class="card">
    <h2>监听</h2>
    <div class="row">
      <div><label>间隔(秒)</label><input id="mInterval" type="number" value="1"></div>
      <div><label>窗口(秒)</label><input id="mWindow" type="number" value="300"></div>
    </div>
    <div class="row">
      <div><label>我的微信名</label><input id="mSelf" value="salingo"></div>
      <div><label>淘汰(秒)</label><input id="mTtl" type="number" value="600"></div>
    </div>
    <div class="row">
      <button onclick="monitor('start')">开始监听</button>
      <button class="danger" onclick="monitor('stop')">停止</button>
    </div>
    <div id="monitorBox" class="muted" style="margin-top:8px">—</div>
  </section>

  <section class="card">
    <h2>点位（客户区坐标）</h2>
    <div id="pointsBox"></div>
    <div class="row">
      <button class="ghost" onclick="loadPoints()">刷新</button>
      <button onclick="savePoints()">保存</button>
    </div>
  </section>

  <section class="card" style="grid-column:1/-1">
    <h2>输出</h2>
    <pre id="out">—</pre>
  </section>
</main>

<script>
const $ = id => document.getElementById(id);
function show(v){ $('out').textContent = typeof v === 'string' ? v : JSON.stringify(v, null, 2); }

async function api(method, url, body){
  const opt = { method, headers: {'Content-Type':'application/json'} };
  if (body) opt.body = JSON.stringify(body);
  const r = await fetch(url, opt);
  return await r.json();
}

async function refreshAll(){ await Promise.all([loadStatus(), loadPending(), loadPoints(), loadMonitor()]); }

async function loadStatus(){
  const r = await api('GET','/api/status');
  const d = r.data || {};
  $('st').textContent = r.ok ? '已登录' : (d.running ? '未登录' : '未启动');
  $('st').className = 'pill ' + (r.ok ? 'ok' : 'bad');
  $('stDetail').textContent = d.wxid || '';
  $('statusBox').innerHTML =
    `running: <b>${d.running}</b> · logged_in: <b>${d.logged_in}</b><br>` +
    `wxid: ${d.wxid||'-'}<br>data: ${d.active_db_dir||'-'}`;
}

async function send(kind){
  const contact = $('contact').value.trim();
  const text = $('text').value;
  const file = $('file').value.trim();
  let r;
  if (kind === 'text') r = await api('POST','/api/send',{contact,text});
  else if (kind === 'file') r = await api('POST','/api/send',{contact,file_path:file});
  else r = await api('POST','/api/send',{contact,text,file_path:file});
  show(r);
  loadPending();
}

async function atom(name){
  const body = {
    contact: $('aContact') ? $('aContact').value.trim() : '',
    text: $('aText') ? $('aText').value : '',
    path: $('aPath') ? $('aPath').value.trim() : '',
    x: $('aX') ? +$('aX').value : null,
    y: $('aY') ? +$('aY').value : null,
  };
  if (name === 'type') body.text = $('aType').value;
  show(await api('POST','/api/atom/'+name, body));
}

async function loadPending(){
  const r = await api('GET','/api/pending');
  const d = r.data || {};
  const rows = d.items || [];
  $('pendingBox').innerHTML = rows.length
    ? `<table><tr><th>会话</th><th>最后消息</th><th>状态</th></tr>` +
      rows.map(x=>`<tr><td>${x.chat_name||''}</td><td>${x.last_time||''}</td><td>${x.status||''}</td></tr>`).join('') +
      `</table>`
    : '<span class="muted">（空）</span>';
}

async function monitor(action){
  const body = action === 'start' ? {
    interval: +$('mInterval').value, window: +$('mWindow').value,
    self_name: $('mSelf').value, ttl: +$('mTtl').value
  } : {};
  const r = await api('POST','/api/monitor/'+action, body);
  show(r);
  loadMonitor();
}

async function loadMonitor(){
  const r = await api('GET','/api/monitor');
  const d = r.data || {};
  $('monitorBox').textContent = d.running
    ? `运行中 · ${d.info.round||0} 轮 · pending ${d.info.pending||0} · replying ${d.info.replying||0}`
    : '未运行';
}

async function loadPoints(){
  const r = await api('GET','/api/points');
  const p = r.data || {};
  const keys = Object.keys(p).filter(k=>!k.startsWith('_'));
  $('pointsBox').innerHTML = keys.map(k=>`
    <div class="row" style="align-items:end;margin-bottom:6px">
      <div style="flex:2"><label>${k}</label></div>
      <div><label>x</label><input data-pk="${k}" data-axis="x" type="number" value="${p[k].x}"></div>
      <div><label>y</label><input data-pk="${k}" data-axis="y" type="number" value="${p[k].y}"></div>
    </div>`).join('');
}

async function savePoints(){
  const p = {};
  document.querySelectorAll('[data-pk]').forEach(el=>{
    const k = el.dataset.pk;
    p[k] = p[k] || {};
    p[k][el.dataset.axis] = +el.value;
  });
  show(await api('POST','/api/points', p));
}

refreshAll();
setInterval(() => { loadStatus(); loadMonitor(); loadPending(); }, 4000);
</script>
</body>
</html>
"""


def _pending_rows() -> list:
    return [
        {"chat_id": x.get("chat_id"), "chat_name": x.get("chat_name"),
         "last_time": x.get("last_time"), "status": "pending"}
        for x in f_monitor.list_pending()
    ]


def create_app():
    from flask import Flask, jsonify, request

    app = Flask(__name__)

    @app.get("/")
    def index():
        return PAGE

    @app.get("/api/status")
    def api_status():
        return jsonify(f_status.status())

    @app.post("/api/init")
    def api_init():
        return jsonify(wx_window.init_window())

    @app.post("/api/atom/<name>")
    def api_atom(name):
        from ..atom import desk, wx_chat, wx_file, wx_input, wx_reply, wx_window
        body = request.get_json(silent=True) or {}
        hwnd, _desk_name = desk.find_wechat()

        if name == "window_init":
            return jsonify(wx_window.init_window())
        if name == "load_chat":
            return jsonify(wx_chat.load_chat(body.get("contact") or "", hwnd=hwnd or None))
        if name == "send_text":
            return jsonify(wx_reply.send_text(body.get("text") or "", hwnd=hwnd or None))
        if name == "send_file":
            return jsonify(wx_file.send_file(body.get("path") or "", hwnd=hwnd or None))
        if name == "click":
            if not hwnd:
                return jsonify({"ok": False, "code": "ERR_NO_MAIN_WINDOW",
                                "message": "找不到微信窗口", "data": None})
            ok = wx_input.click(hwnd, int(body.get("x") or 0), int(body.get("y") or 0))
            return jsonify({"ok": ok, "code": "OK" if ok else "ERR_INPUT",
                            "message": "点击已发送" if ok else "点击失败",
                            "data": {"x": body.get("x"), "y": body.get("y")}})
        if name == "type":
            if not hwnd:
                return jsonify({"ok": False, "code": "ERR_NO_MAIN_WINDOW",
                                "message": "找不到微信窗口", "data": None})
            ok = wx_input.type_text(hwnd, body.get("text") or "")
            return jsonify({"ok": ok, "code": "OK" if ok else "ERR_INPUT",
                            "message": "输入已发送" if ok else "输入失败", "data": None})
        if name == "enter":
            if not hwnd:
                return jsonify({"ok": False, "code": "ERR_NO_MAIN_WINDOW",
                                "message": "找不到微信窗口", "data": None})
            ok = wx_input.press_enter(hwnd)
            return jsonify({"ok": ok, "code": "OK" if ok else "ERR_INPUT",
                            "message": "回车已发送" if ok else "回车失败", "data": None})
        if name in ("switch_hidden", "switch_main"):
            target = desk.HIDDEN if name == "switch_hidden" else desk.MAIN
            ok = desk.switch(target)
            return jsonify({"ok": ok, "code": "OK" if ok else "ERR_INTERNAL",
                            "message": f"切换到 {target}", "data": {"desktop": target}})
        return jsonify({"ok": False, "code": "ERR_UNSUPPORTED",
                        "message": f"未知原子: {name}", "data": None})

    @app.post("/api/send")
    def api_send():
        body = request.get_json(silent=True) or {}
        contact = (body.get("contact") or "").strip()
        text = body.get("text")
        file_path = (body.get("file_path") or "").strip() or None
        if text and file_path:
            return jsonify(send_to(contact, text=text, file_path=file_path))
        if text:
            return jsonify(send_text_to(contact, text))
        if file_path:
            return jsonify(send_file_to(contact, file_path))
        return jsonify({"ok": False, "code": "ERR_UNSUPPORTED",
                        "message": "至少提供 text 或 file_path", "data": None})

    @app.get("/api/pending")
    def api_pending():
        items = _pending_rows()
        return jsonify({"ok": True, "code": "OK",
                        "message": f"{len(items)} 个待回复会话",
                        "data": {"items": items}})

    @app.post("/api/monitor/start")
    def api_monitor_start():
        body = request.get_json(silent=True) or {}
        with _lock:
            th = _monitor_state["thread"]
            if th and th.is_alive():
                return jsonify({"ok": True, "code": "OK",
                                "message": "监听已在运行", "data": {"running": True}})
            stop = threading.Event()
            interval = int(body.get("interval") or 1)
            window = int(body.get("window") or 300)
            self_name = body.get("self_name") or "salingo"
            ttl = int(body.get("ttl") or 600)

            def _run():
                try:
                    f_monitor.monitor(interval=interval, window=window,
                                      self_name=self_name, pending_ttl=ttl,
                                      stop_event=stop,
                                      on_progress=lambda info:
                                      _monitor_state.update(info=info))
                except Exception:
                    log.exception("监听线程异常")

            th = threading.Thread(target=_run, daemon=True)
            _monitor_state["thread"] = th
            _monitor_state["stop"] = stop
            th.start()
        return jsonify({"ok": True, "code": "OK", "message": "监听已启动",
                        "data": {"running": True}})

    @app.post("/api/monitor/stop")
    def api_monitor_stop():
        with _lock:
            stop = _monitor_state.get("stop")
            if stop:
                stop.set()
            _monitor_state["thread"] = None
            _monitor_state["stop"] = None
        return jsonify({"ok": True, "code": "OK", "message": "监听已停止",
                        "data": {"running": False}})

    @app.get("/api/monitor")
    def api_monitor():
        th = _monitor_state.get("thread")
        running = bool(th and th.is_alive())
        return jsonify({"ok": True, "code": "OK", "message": "监听状态",
                        "data": {"running": running,
                                 "info": _monitor_state.get("info") or {}}})

    @app.get("/api/points")
    def api_points_get():
        return jsonify({"ok": True, "code": "OK", "message": "点位",
                        "data": config.load_points()})

    @app.post("/api/points")
    def api_points_set():
        body = request.get_json(silent=True) or {}
        pts = config.load_points()
        for k, v in body.items():
            if isinstance(v, dict) and "x" in v and "y" in v:
                pts[k] = {"x": int(v["x"]), "y": int(v["y"])}
        config.save_points(pts)
        return jsonify({"ok": True, "code": "OK", "message": "点位已保存",
                        "data": pts})

    return app


def serve(host: str = "0.0.0.0", port: int = 8765, debug: bool = False) -> dict:
    """启动测试页面（阻塞）。"""
    from flask import Flask  # noqa: F401  (缺依赖时给明确错误)
    app = create_app()
    log.info("测试台启动: http://%s:%s", host, port)
    app.run(host=host, port=port, threaded=True, debug=debug, use_reloader=False)
    return {"ok": True, "code": "OK", "message": "已停止", "data": {}}
