"""安装/检查 blisk-suite 的 Python 依赖（前端不需要 node/npm）。

    python install_deps.py              # 安装 requirements.txt（清华源，已装则很快）
    python install_deps.py --check      # 只检查，不安装；缺必需依赖时退出码 2
    python install_deps.py --mirror https://pypi.org/simple

必需：numpy / scipy / gmsh；Word 报告：python-docx / lxml；插图：matplotlib（可选）。
CalculiX `ccx` 不是 pip 包，随包在 env/ccx/bin/，这里只做存在性检查。
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REQ = os.path.join(HERE, "requirements.txt")
REQUIRED = [("numpy", "numpy"), ("scipy", "scipy"), ("gmsh", "gmsh")]
OPTIONAL = [("python-docx", "docx"), ("lxml", "lxml"), ("matplotlib", "matplotlib")]


def have(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def report() -> list:
    missing = []
    for pkg, mod in REQUIRED + OPTIONAL:
        ok = have(mod)
        tag = "[OK]  " if ok else ("[缺少]" if (pkg, mod) in REQUIRED else "[可选未装]")
        print("  %-14s %-10s %s" % (pkg, mod, tag))
        if not ok and (pkg, mod) in REQUIRED:
            missing.append(pkg)
    return missing


def check_ccx() -> bool:
    scripts = os.path.join(HERE, "skills", "_internal", "blisk-fe-core", "scripts")
    if not os.path.isdir(scripts):
        scripts = os.path.join(os.path.dirname(HERE), "skills", "_internal",
                               "blisk-fe-core", "scripts")
    if os.path.isdir(scripts) and scripts not in sys.path:
        sys.path.insert(0, scripts)
    try:
        from fe_core import runner
        exe, bindir = runner.find_ccx()
        print("  CalculiX       %s" % exe)
        print("  DLL 目录       %s" % bindir)
        return True
    except Exception as e:
        print("  CalculiX       [缺少] %s" % e)
        return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="安装/检查 blisk-suite 的 Python 依赖")
    ap.add_argument("--check", action="store_true", help="只检查，不安装")
    ap.add_argument("--mirror", default="https://pypi.tuna.tsinghua.edu.cn/simple",
                    help="pip 索引地址（缺省清华源）")
    args = ap.parse_args(argv)

    print("Python %s（需要 3.8+）" % sys.version.split()[0])
    print("解释器：%s" % sys.executable)
    print("\n依赖状态：")
    missing = report()
    print("\n求解器：")
    ccx_ok = check_ccx()

    if missing:
        if args.check:
            print("\n缺少必需依赖：%s" % ", ".join(missing), file=sys.stderr)
            print("处置：python install_deps.py（或 pip install -r requirements.txt）",
                  file=sys.stderr)
            return 2
        if not os.path.isfile(REQ):
            print("找不到 requirements.txt：%s" % REQ, file=sys.stderr)
            return 2
        print("\n开始安装（%s）…" % args.mirror)
        rc = subprocess.call([sys.executable, "-m", "pip", "install",
                              "-r", REQ, "-i", args.mirror])
        if rc != 0:
            print("\npip 安装失败（退出码 %d）。可换镜像："
                  "python install_deps.py --mirror https://pypi.org/simple" % rc,
                  file=sys.stderr)
            return 2
        print("\n安装后复查：")
        missing = report()

    if missing:
        return 2
    if not ccx_ok:
        print("\n注意：Python 依赖已就绪，但没找到 ccx；检查 env/ccx/bin/ccx.exe "
              "或设置 BLISK_CCX。", file=sys.stderr)
        return 2
    print("\n环境就绪。下一步：python start_viewer.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
