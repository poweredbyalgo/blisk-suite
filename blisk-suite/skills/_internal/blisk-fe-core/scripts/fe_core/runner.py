"""ccx 子进程封装：路径解析、运行、日志与退出码归类。

ccx 不可用时**直接抛错**，不做任何降级——三维结果必须来自三维求解。
Windows 下 ccx 依赖同目录 DLL，运行时把该目录临时并入 PATH。
"""
from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass


@dataclass
class RunResult:
    ok: bool
    returncode: int
    workdir: str
    job: str
    dat: str
    frd: str
    sta: str
    log: str
    seconds: float
    version: str
    message: str = ""


def _project_root() -> str:
    # scripts/fe_core/runner.py -> 项目根
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _ancestors(path: str, depth: int = 8) -> list:
    """从 path 逐级向上，最多 depth 层（用于在任意嵌套布局里找 ccx）。"""
    out, p = [], os.path.abspath(path)
    for _ in range(depth):
        out.append(p)
        up = os.path.dirname(p)
        if up == p:
            break
        p = up
    return out


def find_ccx() -> tuple:
    """返回 (ccx 可执行, DLL 目录)。

    优先级：BLISK_CCX → 逐级向上的 `<祖先>/env/ccx/bin`（交付包布局）
    → `<祖先>/_vendor/ccx/bin`（开发布局）→ PATH 里的 ccx。
    """
    env = os.environ.get("BLISK_CCX")
    cands = []
    if env:
        cands.append(env)
    for a in _ancestors(_project_root()):
        cands.append(os.path.join(a, "env", "ccx", "bin", "ccx.exe"))
        cands.append(os.path.join(a, "_vendor", "ccx", "bin", "ccx.exe"))
    for c in cands:
        c = os.path.abspath(c)
        if os.path.isfile(c):
            return c, os.path.dirname(c)
        for hit in glob.glob(c.replace("ccx.exe", "ccx_*.exe")):
            return hit, os.path.dirname(hit)
    if shutil.which("ccx"):
        exe = shutil.which("ccx")
        return exe, os.path.dirname(exe)
    raise FileNotFoundError(
        "未找到 CalculiX（ccx）。请设置环境变量 BLISK_CCX 指向 ccx.exe，"
        "或把 ccx.exe 及依赖 DLL 放到 <交付目录>/env/ccx/bin/（开发布局为 "
        "<项目根>/_vendor/ccx/bin/）。"
    )


def ccx_version(exe: str, bindir: str) -> str:
    """从 banner 里取版本号。

    ccx 无 `-v` 参数；不带参数运行只打印 `Usage: CalculiX.exe -i jobname`（退出码 201，
    不含版本）。只有带 `-i` 才会先打 banner，所以用一个不存在的算例名去探——
    banner 之后才会报"打不开 .inp"，版本号已经拿到了。
    """
    import tempfile

    try:
        env = dict(os.environ)
        env["PATH"] = bindir + os.pathsep + env.get("PATH", "")
        with tempfile.TemporaryDirectory() as tmp:
            p = subprocess.run([exe, "-i", "__version_probe__"], cwd=tmp,
                               capture_output=True, text=True, timeout=60, env=env)
        out = (p.stdout or "") + (p.stderr or "")
        m = re.search(r"CalculiX Version\s+([0-9.]+)", out)
        return m.group(1) if m else ""
    except Exception:
        return ""


def run(job_inp: str, timeout: float = 1800.0, keep_log: bool = True,
        require_dat: bool = True) -> RunResult:
    """在 .inp 所在目录运行 ccx -i <jobname>。

    require_dat=False 用于只取 .frd（位移/应力）的静力算例——这类算例若没写
    `*NODE PRINT`，.dat 本来就是空的，不能据此判失败。
    """
    exe, bindir = find_ccx()
    workdir = os.path.dirname(os.path.abspath(job_inp))
    base = os.path.basename(job_inp)
    job = base[:-4] if base.lower().endswith(".inp") else base

    env = dict(os.environ)
    env["PATH"] = bindir + os.pathsep + env.get("PATH", "")
    t0 = time.time()
    proc = subprocess.run(
        [exe, "-i", job], cwd=workdir, capture_output=True, text=True,
        timeout=timeout, env=env,
    )
    seconds = time.time() - t0
    out = (proc.stdout or "") + (proc.stderr or "")
    log_path = os.path.join(workdir, job + ".ccx.log")
    if keep_log:
        with open(log_path, "w", encoding="utf-8", errors="ignore") as fh:
            fh.write(out)

    dat = os.path.join(workdir, job + ".dat")
    frd = os.path.join(workdir, job + ".frd")
    sta = os.path.join(workdir, job + ".sta")
    finished = "Job finished" in out
    ver = ""
    m = re.search(r"CalculiX Version\s+([0-9.]+)", out)
    if m:
        ver = m.group(1)

    err = ""
    if proc.returncode != 0:
        err = "ccx 退出码 %d" % proc.returncode
    elif not finished:
        err = "日志中未见 'Job finished'，判为未正常结束"
    elif require_dat and (not os.path.isfile(dat) or os.path.getsize(dat) == 0):
        err = "结果文件 .dat 为空（本算例要求有文本输出）"

    return RunResult(
        ok=(proc.returncode == 0 and finished
            and (not require_dat or os.path.getsize(dat) > 0)),
        returncode=proc.returncode,
        workdir=workdir,
        job=job,
        dat=dat,
        frd=frd,
        sta=sta,
        log=log_path,
        seconds=seconds,
        version=ver,
        message=err,
    )
