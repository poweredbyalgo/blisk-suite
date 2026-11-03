"""blisk-viewer 的数据接收 + 静态服务（标准库，无第三方依赖）。

用法：
    py -3.11 blisk-viewer/server.py [--port 8123] [--open]

* `GET  /`                → 打开 index.html（三维展示页）
* `GET  /api/state`       → 当前累积的全部结果（前端每 2 s 拉一次）
* `POST /api/push`        → 技能把"消息"推过来（本文件只做内存累加 + 落盘）
* `GET  /api/health`      → 健康检查
* `GET  /data/<file>`     → data 目录里的落盘状态（无服务时也能事后加载）

消息格式（技能侧 fe_core/viewer.py 产出）：
    {"ts": "...", "payload": {"project": "strength"|"vibration",
                              "kind": "mesh"|"case"|"summary"|"chart"|"stage",
                              "data": {...}}}
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, unquote

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "text/javascript; charset=utf-8", ".json": "application/json",
        ".png": "image/png", ".svg": "image/svg+xml", ".ico": "image/x-icon",
        ".woff2": "font/woff2"}

_lock = threading.Lock()
_state = {}          # {project: {kind|case-key: data, "updated": ts}}
_rev = 0             # 每次合并自增，前端只轮询这个轻量接口


def _load_disk():
    """启动时把 data/state_*.json 里的历史消息回放一遍（无服务时的落盘兜底）。"""
    if not os.path.isdir(DATA):
        return
    for name in os.listdir(DATA):
        if not (name.startswith("state_") and name.endswith(".json")):
            continue
        try:
            with open(os.path.join(DATA, name), "r", encoding="utf-8") as fh:
                blob = json.load(fh)
            for msg in blob.get("messages", []):
                _merge(msg)
        except Exception:
            continue


def _merge(msg):
    global _rev
    p = msg.get("payload") or {}
    proj = p.get("project") or "strength"
    kind = p.get("kind") or "stage"
    slot = _state.setdefault(proj, {})
    if kind == "case":
        slot.setdefault("case", {})[(p.get("data") or {}).get("key", "?")] = p.get("data")
    else:
        slot[kind] = p.get("data")
    slot["updated"] = msg.get("ts") or time.strftime("%Y-%m-%d %H:%M:%S")
    slot["last_kind"] = kind
    _rev += 1


class Handler(BaseHTTPRequestHandler):
    server_version = "blisk-viewer/1.0"

    def _send(self, code, body=b"", ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_OPTIONS(self):                      # CORS 预检
        self._send(204)

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        if path == "/api/health":
            return self._send(200, b'{"ok": true}')
        if path == "/api/rev":
            with _lock:
                projs = dict((k, {"updated": v.get("updated"),
                                  "last_kind": v.get("last_kind")})
                             for k, v in _state.items())
                meta = {"rev": _rev, "projects": projs,
                        "updated": max([v.get("updated") or "" for v in projs.values()]
                                       or [""])}
            return self._send(200, json.dumps(meta, ensure_ascii=False).encode("utf-8"))
        if path == "/api/state":
            with _lock:
                body = json.dumps(_state, ensure_ascii=False).encode("utf-8")
            return self._send(200, body)
        if path in ("/", "/index.html"):
            path = "/index.html"
        rel = path.lstrip("/").replace("..", "")
        full = os.path.join(ROOT, rel)
        if not os.path.isfile(full):
            return self._send(404, b'{"error": "not found"}')
        ext = os.path.splitext(full)[1].lower()
        with open(full, "rb") as fh:
            data = fh.read()
        return self._send(200, data, MIME.get(ext, "application/octet-stream"))

    def do_POST(self):
        if urlparse(self.path).path != "/api/push":
            return self._send(404, b'{"error": "not found"}')
        try:
            n = int(self.headers.get("Content-Length") or 0)
            msg = json.loads(self.rfile.read(n) or b"{}")
            with _lock:
                _merge(msg)
            # 落盘（重启后 /api/state 仍可回放）
            proj = (msg.get("payload") or {}).get("project", "x")
            try:
                os.makedirs(DATA, exist_ok=True)
                path = os.path.join(DATA, "state_%s.json" % proj)
                blob = {"updated": msg.get("ts"), "messages": [msg]}
                if os.path.isfile(path):
                    with open(path, "r", encoding="utf-8") as fh:
                        old = json.load(fh)
                    blob["messages"] = old.get("messages", []) + [msg]
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(blob, fh, ensure_ascii=False)
            except Exception:
                pass
            return self._send(200, b'{"ok": true}')
        except Exception as exc:
            return self._send(400, json.dumps({"error": str(exc)}).encode())

    def log_message(self, fmt, *args):         # 静默访问日志，只看关键信息
        pass


def main():
    ap = argparse.ArgumentParser(description="blisk-viewer 结果接收与静态服务")
    ap.add_argument("--port", type=int, default=int(os.environ.get("BLISK_VIEWER_PORT", "8123")))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    args = ap.parse_args()

    _load_disk()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    url = "http://%s:%d/" % (args.host, args.port)
    print("blisk-viewer 已启动：%s" % url)
    print("技能推送：run.py analyze --viewer %s" % url.rstrip("/"))
    if args.open:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
