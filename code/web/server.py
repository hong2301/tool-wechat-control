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
<title>微信控制器</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin:0; font:14px/1.5 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
         background:#14161a; color:#d7dae0; }
  header { padding:12px 16px; background:#1b1e24; border-bottom:1px solid #2a2f38;
           display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
  header h1 { font-size:15px; margin:0; }
  .pill { font-size:12px; padding:2px 8px; border-radius:999px; background:#2a2f38; }
  .pill.ok { background:#1f5135; color:#9be3b4; }
  .pill.bad { background:#5a2328; color:#f2a7ad; }
  main { max-width:1100px; margin:0 auto; padding:14px; display:flex;
         flex-direction:column; gap:18px; }
  .module { display:flex; flex-direction:column; gap:10px; }
  .module h3 { margin:0; font-size:13px; font-weight:600; color:#7f8b9c;
               letter-spacing:.3px; }
  .cards { display:grid; gap:12px;
           grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); }
  .card { background:#1b1e24; border:1px solid #2a2f38; border-radius:10px; padding:12px; }
  .card h2 { font-size:13px; margin:0 0 8px; color:#9aa4b2; }
  label { display:block; font-size:12px; color:#8b95a3; margin:6px 0 3px; }
  input, select { width:100%; padding:8px 9px; border-radius:7px; border:1px solid #333a45;
                  background:#11141a; color:#e6e9ee; font:inherit; }
  button { padding:8px 12px; border:0; border-radius:7px; background:#2f6fed; color:#fff;
           font:inherit; cursor:pointer; }
  button.ghost { background:#2a2f38; }
  button.danger { background:#b23b45; }
  .row { display:flex; gap:6px; flex-wrap:wrap; align-items:end; }
  .row > * { flex:1; }
  .row > button { flex:0 0 auto; }
  table { width:100%; border-collapse:collapse; font-size:13px; }
  th, td { text-align:left; padding:5px 6px; border-bottom:1px solid #262b33; }
  th { color:#8b95a3; font-weight:500; }
  pre { margin:8px 0 0; padding:9px; background:#0f1216; border-radius:7px;
        max-height:220px; overflow:auto; font-size:12px; white-space:pre-wrap;
        color:#a8b3c1; }
  .muted { color:#6f7987; font-size:12px; }
</style>
</head>
<body>
<header>
  <h1>微信控制器</h1>
  <span id="st" class="pill">…</span>
  <span class="muted" id="stDetail"></span>
</header>
<main>
  <section class="module">
    <h3>模块 1 · 发送（功能函数 + 原子函数）</h3>
    <div class="row" style="margin-bottom:2px">
      <button class="ghost" onclick="api('POST','/api/activate',{}).then(show)">强制激活窗口（闪一下）</button>
      <span class="muted" style="flex:2">当输入/点击没反应时点它；正常情况不需要</span>
    </div>
    <div class="cards">
      <section class="card">
        <h2>功能函数（按联系人，自动走完整流程）</h2>
        <label>联系人</label>
        <input id="contact" value="泰运长临">
        <label>文本</label>
        <input id="text" value="测试消息">
        <label>文件路径</label>
        <input id="file" value="D:\\Desktop\\wx_test.txt">
        <div class="row" style="margin-top:8px">
          <button onclick="api('POST','/api/send',{contact:$('contact').value,text:$('text').value}).then(show)">发送文本</button>
        </div>
        <div class="row" style="margin-top:6px">
          <button onclick="api('POST','/api/send',{contact:$('contact').value,file_path:$('file').value}).then(show)">发送文件</button>
          <button class="ghost" onclick="api('POST','/api/send',{contact:$('contact').value,text:$('text').value,file_path:$('file').value}).then(show)">文本+文件</button>
        </div>
        <div class="muted" style="margin-top:6px">内部顺序：窗口初始化 → 加载聊天 → 发送</div>
      </section>

      <section class="card">
        <h2>原子函数（单独调用，不自动初始化）</h2>
        <div class="row"><button onclick="atom('window_init')">窗口初始化</button></div>
        <label>联系人（加载聊天用）</label>
        <input id="aContact" value="泰运长临">
        <div class="row" style="margin-top:6px">
          <button onclick="atom('load_chat')">加载聊天</button>
        </div>
        <label>回复文本</label>
        <input id="aText" value="测试">
        <div class="row" style="margin-top:6px">
          <button onclick="atom('send_text')">发送文本</button>
        </div>
        <label>发送文件（path）</label>
        <input id="aPath" value="D:\\Desktop\\wx_test.txt">
        <div class="row" style="margin-top:6px">
          <button onclick="atom('send_file')">发送文件</button>
        </div>
        <label>点击 / 输入</label>
        <div class="row">
          <input id="aX" type="number" value="1082" placeholder="x">
          <input id="aY" type="number" value="85" placeholder="y">
          <button onclick="atom('click')">点击</button>
          <button class="ghost" onclick="atom('enter')">回车</button>
        </div>
        <div class="row" style="margin-top:6px">
          <input id="aType" value="测试">
          <button onclick="atom('type')">输入</button>
        </div>
      </section>
    </div>
  </section>

  <section class="module">
    <h3>模块 2 · 监听</h3>
    <div class="cards">
      <section class="card">
        <h2>监听</h2>
        <div class="row">
          <div><label>间隔(秒)</label><input id="mInterval" type="number" value="1"></div>
          <div><label>窗口(秒)</label><input id="mWindow" type="number" value="300"></div>
          <div><label>淘汰(秒)</label><input id="mTtl" type="number" value="600"></div>
        </div>
        <div class="row" style="margin-top:6px">
          <button onclick="monitor('start')">开始</button>
          <button class="danger" onclick="monitor('stop')">停止</button>
        </div>
        <div id="monitorBox" class="muted" style="margin-top:6px">未运行</div>
      </section>

      <section class="card">
        <h2>待回复</h2>
        <div id="pendingBox" class="muted">—</div>
        <div class="row" style="margin-top:6px">
          <button class="ghost" onclick="loadPending()">刷新</button>
        </div>
      </section>
    </div>
  </section>

  <section class="card">
    <h2>输出</h2>
    <pre id="out">—</pre>
  </section>
</main>
<script>
function $(id){ return document.getElementById(id); }
function show(v){ $('out').textContent = typeof v === 'string' ? v : JSON.stringify(v, null, 2); }
async function api(method, url, body){
  const opt = { method, headers: {'Content-Type':'application/json'} };
  if (body) opt.body = JSON.stringify(body);
  return await (await fetch(url, opt)).json();
}
async function atom(name){
  const body = {
    contact: $('aContact').value.trim(),
    text: (name === 'type') ? $('aType').value : $('aText').value,
    path: $('aPath') ? $('aPath').value.trim() : '',
    x: +$('aX').value, y: +$('aY').value,
  };
  show(await api('POST','/api/atom/'+name, body));
}
async function monitor(action){
  const body = action === 'start' ? {
    interval: +$('mInterval').value, window: +$('mWindow').value, ttl: +$('mTtl').value
  } : {};
  show(await api('POST','/api/monitor/'+action, body));
  loadMonitor();
}
async function loadStatus(){
  const r = await api('GET','/api/status'); const d = r.data || {};
  $('st').textContent = r.ok ? '已登录' : (d.running ? '未登录' : '未启动');
  $('st').className = 'pill ' + (r.ok ? 'ok' : 'bad');
  $('stDetail').textContent = d.wxid || '';
}
async function loadPending(){
  const r = await api('GET','/api/pending'); const rows = (r.data||{}).items || [];
  $('pendingBox').innerHTML = rows.length
    ? '<table><tr><th>会话</th><th>最后消息</th><th>状态</th></tr>' +
      rows.map(x=>`<tr><td>${x.chat_name||''}</td><td>${x.last_time||''}</td><td>${x.status||''}</td></tr>`).join('') + '</table>'
    : '<span class="muted">（空）</span>';
}
async function loadMonitor(){
  const r = await api('GET','/api/monitor'); const d = r.data || {};
  $('monitorBox').textContent = d.running
    ? `运行中 · ${(d.info||{}).round||0} 轮 · pending ${(d.info||{}).pending||0}`
    : '未运行';
}
loadStatus(); loadPending(); loadMonitor();
setInterval(()=>{ loadStatus(); loadPending(); loadMonitor(); }, 4000);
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

    @app.post("/api/activate")
    def api_activate():
        from ..atom import desk
        hwnd, _d = desk.find_wechat()
        if not hwnd:
            return jsonify({"ok": False, "code": "ERR_NO_MAIN_WINDOW",
                            "message": "找不到微信窗口", "data": None})
        desk.show(hwnd, restore=True)
        ok = desk.activate(hwnd)
        return jsonify({"ok": ok, "code": "OK" if ok else "ERR_INTERNAL",
                        "message": "已激活（屏幕会闪一下）" if ok else "激活失败",
                        "data": {"hwnd": hwnd}})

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
            # 页面上填的是**屏幕绝对坐标**，这里转成客户区再发消息
            pt = {"x": int(body.get("x") or 0), "y": int(body.get("y") or 0)}
            cx, cy = desk.point_to_client(hwnd, pt)
            ok = wx_input.click(hwnd, cx, cy)
            return jsonify({"ok": ok, "code": "OK" if ok else "ERR_INPUT",
                            "message": f"点击屏幕({pt['x']},{pt['y']}) -> 客户区({cx},{cy})"
                                       if ok else "点击失败",
                            "data": {"screen": pt, "client": [cx, cy]}})
        if name in ("type", "type_only"):
            if not hwnd:
                return jsonify({"ok": False, "code": "ERR_NO_MAIN_WINDOW",
                                "message": "找不到微信窗口", "data": None})
            text = body.get("text") or ""
            ok = wx_input.type_text(hwnd, text)
            return jsonify({"ok": ok, "code": "OK" if ok else "ERR_INPUT",
                            "message": "输入已发送" if ok else "输入失败",
                            "data": {"text": text}})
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

    @app.post("/api/send_test")
    def api_send_test():
        from ..func import send_test
        body = request.get_json(silent=True) or {}
        return jsonify(send_test(text=body.get("text"),
                                 contact=body.get("contact") or "文件传输助手"))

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
            self_name = body.get("self_name") or None   # None = monitor 自己读配置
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
