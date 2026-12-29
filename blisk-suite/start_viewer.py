"""一键启动结果前端 `blisk-viewer`（只用 Python 标准库，不需要 node/npm）。

    python start_viewer.py                  # 后台启动 + 自动开浏览器，打印 URL 后返回
    python start_viewer.py --foreground     # 前台运行（Ctrl+C 停止）
    python start_viewer.py --status         # 只检查 8123 上是否已有前端
    python start_viewer.py --no-open        # 不自动开浏览器（服务器/无人值守场景）

启动后技能不写 `--viewer` 也会自动探测本机 8123（见技能侧 `fe_core.viewer.resolve_url`），
所以典型顺序是：`python start_viewer.py` → `python skills\\blisk-strength\\scripts\\run.py analyze ...`。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))


def find_viewer() -> str:
    """交付包内 `<包>/blisk-viewer`；开发布局允许与 `<工作区>/blisk-suite` 平级。"""
    cands = [os.path.join(HERE, "blisk-viewer"),
             os.path.join(os.path.dirname(HERE), "blisk-viewer")]
    for c in cands:
        if os.path.isfile(os.path.join(c, "server.py")) and \
                os.path.isfile(os.path.join(c, "index.html")):
            return os.path.abspath(c)
    raise FileNotFoundError(
        "找不到 blisk-viewer/server.py。请保持交付包布局 "
        "<包>/blisk-viewer/ 与 <包>/skills/ 并列，或把 blisk-viewer 放到本文件同级。")


def health(url: str, timeout: float = 0.6) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/health", timeout=timeout) as r:
            return 200 <= r.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _open(url: str) -> None:
    try:
        webbrowser.open(url)
    except Exception:
        pass


def _tail(path: str, n: int = 2000) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()[-n:]
    except OSError:
        return ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="启动 blisk-viewer 结果前端")
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("BLISK_VIEWER_PORT") or 8123))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--open", dest="open_browser", action="store_true", default=True,
                    help="启动后自动打开浏览器（缺省开启）")
    ap.add_argument("--no-open", dest="open_browser", action="store_false",
                    help="不自动打开浏览器")
    ap.add_argument("--foreground", action="store_true", help="前台运行（阻塞）")
    ap.add_argument("--wait", type=float, default=8.0,
                    help="后台启动后等待健康检查的秒数（缺省 8）")
    ap.add_argument("--status", action="store_true", help="只检查是否已启动")
    args = ap.parse_args(argv)

    viewer = find_viewer()
    local = "http://127.0.0.1:%d" % args.port
    url = "http://%s:%d" % (args.host, args.port)

    if args.status:
        ok = health(local)
        print(("已在运行：%s" if ok else "未启动：%s") % local)
        return 0 if ok else 1

    if health(local):
        print("前端已在运行：%s" % local)
        print("技能推送：run.py analyze --viewer %s（不写 --viewer 也会自动探测）" % local)
        if args.open_browser:
            _open(local)
        return 0

    cmd = [sys.executable, os.path.join(viewer, "server.py"),
           "--host", args.host, "--port", str(args.port)]
    if args.open_browser:
        cmd.append("--open")

    if args.foreground:
        print("前台运行：%s（Ctrl+C 停止）" % local)
        try:
            return subprocess.call(cmd, cwd=viewer)
        except KeyboardInterrupt:
            return 0

    log_path = os.path.join(viewer, "viewer.log")
    log = open(log_path, "ab")
    flags = 0
    if os.name == "nt":                      # 脱离父进程，关闭终端也不退出
        flags = 0x00000008 | 0x00000200      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(cmd, cwd=viewer, stdin=subprocess.DEVNULL,
                            stdout=log, stderr=subprocess.STDOUT,
                            creationflags=flags, close_fds=True)
    deadline = time.time() + max(1.0, args.wait)
    while time.time() < deadline:
        if health(local):
            print("前端已启动：%s（后台 pid=%d）" % (local, proc.pid))
            print("日志：%s" % log_path)
            print("技能推送：run.py analyze --viewer %s（不写 --viewer 也会自动探测）" % local)
            if args.open_browser and args.host not in ("127.0.0.1", "localhost"):
                _open(local)
            return 0
        if proc.poll() is not None:
            break
        time.sleep(0.25)

    print("启动失败或超时（%.1f s）。服务日志：%s" % (args.wait, log_path), file=sys.stderr)
    tail = _tail(log_path)
    if tail:
        print(tail, file=sys.stderr)
    if proc.poll() is None:
        proc.terminate()
    return 2


if __name__ == "__main__":
    sys.exit(main())
