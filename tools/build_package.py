"""可重复构建 blisk-suite 单包交付 zip（技能 + 零依赖前端 + ccx + 样例）。

在仓库根执行：

    python tools\\build_package.py                 # → dist\\blisk-suite-<VERSION>.zip
    python tools\\build_package.py --verify        # 构建后解压验证（结构/前端/快速自检）
    python tools\\build_package.py --repro         # 连续构建两次，比对 SHA256
    python tools\\build_package.py --version 1.0.1 # 覆盖 VERSION 文件里的版本号

打包内容：
    blisk-suite\\            ← 仓库里的 blisk-suite（技能/内核/ccx/样例/文档/启动脚本）
    blisk-viewer\\           ← 平级的零依赖前端，放进包根（技能侧自动定位）
    examples\\reports\\      ← 仓库 reports/ 的样例输出（参考，不进报告输出路径）

排除所有运行产物：__pycache__、*.pyc、*.log、_selftest\\、blisk-viewer\\data\\、
reports\\_work\\、reports\\_work 等。zip 条目按路径排序、时间戳固定、压缩级别固定，
同一份源码重复构建得到相同字节（同一 Python/zlib 工具链内）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SUITE = os.path.join(REPO, "blisk-suite")
VIEWER = os.path.join(REPO, "blisk-viewer")
EXAMPLES = os.path.join(REPO, "reports")
ROOT_NAME = "blisk-suite"
FIXED_DATE = (1980, 1, 1, 0, 0, 0)

EXCLUDE_DIR_NAMES = {"__pycache__", "_selftest", ".git", ".idea", ".vscode", ".pytest_cache"}
EXCLUDE_FILE_SUFFIX = (".pyc", ".pyo", ".log", ".tmp", ".bak", ".swp")
EXCLUDE_FILE_NAMES = {"Thumbs.db", "desktop.ini", ".DS_Store"}

REQUIRED = [
    "SKILL.md", "AGENTS.md", "README.md", "install_deps.py", "start_viewer.py",
    "requirements.txt", "VERSION",
    "skills/blisk-strength/SKILL.md",
    "skills/blisk-vibration/SKILL.md",
    "skills/_internal/blisk-fe-core/scripts/fe_core/viewer.py",
    "blisk-viewer/index.html", "blisk-viewer/server.py",
    "env/ccx/bin/ccx.exe", "samples/turbine_blisk.step",
]


def read_version(explicit: str = None) -> str:
    if explicit:
        return explicit.strip()
    path = os.path.join(SUITE, "VERSION")
    with open(path, "r", encoding="utf-8") as fh:
        v = fh.read().strip()
    if not v:
        raise SystemExit("VERSION 文件为空：%s" % path)
    return v


def _skip_file(name: str) -> bool:
    return (name in EXCLUDE_FILE_NAMES or name.startswith("~$")
            or name.endswith(EXCLUDE_FILE_SUFFIX))


def copy_tree(src: str, dst: str, excluded_rel_dirs=()) -> None:
    """按稳定顺序复制，跳过缓存/运行产物；保留空目录（zip 里也会出现）。"""
    src = os.path.abspath(src)
    excluded = {d.strip("/\\").replace("\\", "/") for d in excluded_rel_dirs}
    for dirpath, dirnames, filenames in os.walk(src, topdown=True):
        rel_dir = os.path.relpath(dirpath, src).replace(os.sep, "/")
        keep = []
        for d in sorted(dirnames):
            if d in EXCLUDE_DIR_NAMES:
                continue
            rel_d = d if rel_dir == "." else rel_dir + "/" + d
            if rel_d in excluded or d in ("_work", "viewer_data"):
                continue
            keep.append(d)
        dirnames[:] = keep
        target = dst if rel_dir == "." else os.path.join(dst, *rel_dir.split("/"))
        os.makedirs(target, exist_ok=True)
        for name in sorted(filenames):
            if _skip_file(name):
                continue
            shutil.copyfile(os.path.join(dirpath, name), os.path.join(target, name))


def stage_package(stage_root: str, version: str) -> None:
    suite_dst = os.path.join(stage_root, ROOT_NAME)
    copy_tree(SUITE, suite_dst)
    copy_tree(VIEWER, os.path.join(suite_dst, "blisk-viewer"), excluded_rel_dirs=("data",))
    copy_tree(EXAMPLES, os.path.join(suite_dst, "examples", "reports"),
              excluded_rel_dirs=("_work",))

    # 包内 reports\ 只保留说明：防止开发时误写进包里的报告/中间文件混进交付物
    rep = os.path.join(suite_dst, "reports")
    os.makedirs(rep, exist_ok=True)
    for name in os.listdir(rep):
        if name == "README.md":
            continue
        full = os.path.join(rep, name)
        if os.path.isdir(full):
            shutil.rmtree(full, ignore_errors=True)
        else:
            try:
                os.remove(full)
            except OSError:
                pass

    note = (
        "# 样例输出（只读参考）\n\n"
        "这里是从开发仓库复制过来的既有报告（md/docx/json/figs），用于对照格式与数字。\n"
        "实际分析请写到 `reports\`，不要覆盖本目录。\n"
    )
    with open(os.path.join(suite_dst, "examples", "reports", "README.md"),
              "w", encoding="utf-8", newline="\n") as fh:
        fh.write(note)

    write_manifest(suite_dst, version)


def _collect(stage_root: str):
    rows = []
    for dirpath, dirnames, filenames in os.walk(stage_root, topdown=True):
        dirnames.sort()
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, stage_root).replace(os.sep, "/")
            if rel == "manifest.json":
                continue
            with open(full, "rb") as fh:
                data = fh.read()
            rows.append((rel, data))
    rows.sort(key=lambda r: r[0])
    return rows


def write_manifest(stage_root: str, version: str) -> None:
    rows = _collect(stage_root)
    files = [{"path": rel, "bytes": len(data),
              "sha256": hashlib.sha256(data).hexdigest()} for rel, data in rows]
    manifest = {"name": ROOT_NAME, "version": version,
                "file_count": len(files),
                "total_bytes": sum(f["bytes"] for f in files),
                "files": files}
    text = json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    with open(os.path.join(stage_root, "manifest.json"), "w",
              encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def build_zip(stage_root: str, out_path: str) -> None:
    """确定性 zip：排序 + 固定 mtime + 固定权限位 + 固定压缩级别。"""
    pkg_root = os.path.join(stage_root, ROOT_NAME)
    entries = []
    for dirpath, dirnames, filenames in os.walk(pkg_root, topdown=True):
        dirnames.sort()
        rel_dir = os.path.relpath(dirpath, pkg_root).replace(os.sep, "/")
        arc_dir = ROOT_NAME if rel_dir == "." else ROOT_NAME + "/" + rel_dir
        entries.append((arc_dir + "/", None))
        for name in sorted(filenames):
            entries.append((arc_dir + "/" + name, os.path.join(dirpath, name)))
    entries.sort(key=lambda e: e[0])

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for arc, full in entries:
            zi = zipfile.ZipInfo(arc, date_time=FIXED_DATE)
            zi.create_system = 3
            if full is None:                       # 目录条目
                zi.external_attr = (0o40755 << 16) | 0x10
                zi.compress_type = zipfile.ZIP_STORED
                zf.writestr(zi, b"")
            else:
                zi.external_attr = 0o100644 << 16
                zi.compress_type = zipfile.ZIP_DEFLATED
                with open(full, "rb") as fh:
                    data = fh.read()
                zf.writestr(zi, data, compresslevel=9)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _health(url: str, timeout: float = 0.5) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/health", timeout=timeout) as r:
            return 200 <= r.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def verify_zip(zip_path: str, version: str) -> bool:
    """解压到临时目录：结构 / manifest / 前端服务 / 技能快速自检。"""
    tmp = tempfile.mkdtemp(prefix="blisk_verify_")
    ok = True
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
            bad = [n for n in names if "__pycache__" in n or n.endswith((".pyc", ".pyo"))
                   or "/_selftest/" in n or n.endswith(".log") or "/viewer_data/" in n
                   or "/blisk-viewer/data/" in n]
            if bad:
                ok = False
                print("  [FAIL] zip 含运行产物：%s" % ", ".join(bad[:5]))
            else:
                print("  [OK]   zip 无缓存/日志/运行数据（%d 个条目）" % len(names))
            zf.extractall(tmp)

        root = os.path.join(tmp, ROOT_NAME)
        missing = [p for p in REQUIRED if not os.path.isfile(os.path.join(root, *p.split("/")))]
        if missing:
            ok = False
            print("  [FAIL] 缺少必需文件：%s" % ", ".join(missing))
        else:
            print("  [OK]   必备文件齐全（技能 / 内核 / 前端 / ccx / 样例）")

        # manifest 自校验：路径与 SHA256 必须与解压结果一致
        mpath = os.path.join(root, "manifest.json")
        with open(mpath, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
        if manifest.get("version") != version:
            ok = False
            print("  [FAIL] manifest 版本 %r != %r" % (manifest.get("version"), version))
        bad_hash = []
        for row in manifest["files"]:
            full = os.path.join(root, *row["path"].split("/"))
            if not os.path.isfile(full):
                bad_hash.append(row["path"] + "（缺失）")
            elif sha256_file(full) != row["sha256"]:
                bad_hash.append(row["path"])
        if bad_hash:
            ok = False
            print("  [FAIL] manifest 校验失败：%s" % ", ".join(bad_hash[:5]))
        else:
            print("  [OK]   manifest %d 个文件校验一致" % manifest["file_count"])

        # 前端：起临时端口，确认 /api/health 与首页都可用
        port = _free_port()
        proc = subprocess.Popen([sys.executable, os.path.join(root, "blisk-viewer", "server.py"),
                                 "--port", str(port)],
                                cwd=os.path.join(root, "blisk-viewer"),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            url = "http://127.0.0.1:%d" % port
            deadline = time.time() + 8
            alive = False
            while time.time() < deadline:
                if _health(url):
                    alive = True
                    break
                if proc.poll() is not None:
                    break
                time.sleep(0.2)
            if not alive:
                ok = False
                print("  [FAIL] 前端未能在临时端口启动")
            else:
                with urllib.request.urlopen(url + "/", timeout=3) as r:
                    page_ok = r.status == 200 and b"blisk-viewer" in r.read(4096)
                if page_ok:
                    print("  [OK]   前端零依赖服务可启动（/api/health + 首页）")
                else:
                    ok = False
                    print("  [FAIL] 前端首页内容异常")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

        # 两个技能的快速自检（不求解；验证内核相对定位与依赖导入）
        for label, rel in (("强度", "skills/blisk-strength/scripts/run.py"),
                           ("振动", "skills/blisk-vibration/scripts/run.py")):
            try:
                r = subprocess.run([sys.executable, rel, "selftest", "--quick"], cwd=root,
                                   capture_output=True, text=True, timeout=180)
                if r.returncode == 0:
                    print("  [OK]   %s技能 --quick 自检通过" % label)
                else:
                    ok = False
                    print("  [FAIL] %s技能 --quick 自检退出码 %d" % (label, r.returncode))
                    print((r.stdout or r.stderr or "")[-1500:])
            except subprocess.TimeoutExpired:
                ok = False
                print("  [FAIL] %s技能 --quick 自检超时" % label)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return ok


def build(version: str, out_path: str) -> str:
    tmp = tempfile.mkdtemp(prefix="blisk_stage_")
    try:
        stage_package(tmp, version)
        build_zip(tmp, out_path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out_path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="构建 blisk-suite 单包交付 zip")
    ap.add_argument("--version", help="版本号（缺省读 blisk-suite/VERSION）")
    ap.add_argument("--out", help="输出 zip 路径（缺省 dist/blisk-suite-<version>.zip）")
    ap.add_argument("--verify", action="store_true", help="构建后解压验证")
    ap.add_argument("--repro", action="store_true", help="连续构建两次并比对 SHA256")
    args = ap.parse_args(argv)

    for p in (SUITE, VIEWER):
        if not os.path.isdir(p):
            print("缺少目录：%s" % p, file=sys.stderr)
            return 2

    version = read_version(args.version)
    out = os.path.abspath(args.out or os.path.join(REPO, "dist",
                                                   "blisk-suite-%s.zip" % version))

    t0 = time.time()
    build(version, out)
    size = os.path.getsize(out)
    digest = sha256_file(out)
    print("已生成：%s" % out)
    print("  版本 %s · %.2f MB · SHA256 %s · 用时 %.1f s"
          % (version, size / (1 << 20), digest, time.time() - t0))

    ok = True
    if args.repro:
        alt = out + ".repro"
        build(version, alt)
        digest2 = sha256_file(alt)
        os.remove(alt)
        if digest2 == digest:
            print("  [OK]   可重复构建：两次 SHA256 一致")
        else:
            ok = False
            print("  [FAIL] 可重复构建：%s != %s" % (digest, digest2))

    if args.verify:
        print("验证解压包：")
        ok = verify_zip(out, version) and ok

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
