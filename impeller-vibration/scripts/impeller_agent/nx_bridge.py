# -*- coding: utf-8 -*-
"""NX 桥：调用本机 Siemens NX 的 run_journal 读取 .prt 几何。

背景
----
NX 的 ``.prt`` 是 OLE2 容器，内嵌的 Parasolid 段在 NX 里是 ``FORMAT=binary``
（变长编码），纯 Python 无法解析 —— 这一点已实测定案，不要再去尝试扫数值。

唯一可靠的办法是让 NX 自己把几何交出来。本模块做三件事：

1. 在机器上找 NX（环境变量 ``UGII_BASE_DIR`` 优先，其次常见安装目录）；
2. 把 .prt 复制到纯 ASCII 临时目录（NX 的 Python 2.7 对中文路径不稳），
   用 ``assets/nx/extract_geom.py`` 模板生成 journal，交给 ``run_journal.exe`` 执行；
3. 取回 journal 写出的 JSON（包围盒 / 圆柱面半径 / 平面）和 Parasolid 文本 (.x_t)。

journal 里的 API 全部在 NX 11.0.0.33 上实测过，见模板文件顶部注释。
"""
import os
import io
import re
import json
import glob
import shutil
import tempfile
import subprocess

_HERE = os.path.dirname(os.path.abspath(__file__))
_TEMPLATE = os.path.abspath(os.path.join(
    _HERE, "..", "..", "assets", "nx", "extract_geom.py"))

_SIEMENS_ROOTS = [
    r"C:\Program Files\Siemens",
    r"C:\Program Files (x86)\Siemens",
]
for _d in "CDEFGH":
    _SIEMENS_ROOTS.append("%s:\\Program Files\\Siemens" % _d)
    _SIEMENS_ROOTS.append("%s:\\Siemens" % _d)


def _ver_key(name):
    """"NX 12.0" -> (12, 0)；取不到数字时排最后。"""
    m = re.search(r"(\d+)\.(\d+)", name)
    if not m:
        return (0, 0)
    return (int(m.group(1)), int(m.group(2)))


def find_nx():
    """返回可用的 NX 信息 ``{"base","run_journal","version","source"}``，找不到返回 None。"""
    cands = []

    env = os.environ.get("UGII_BASE_DIR")
    if env:
        rj = os.path.join(env, "NXBIN", "run_journal.exe")
        if os.path.isfile(rj):
            cands.append({"base": env, "run_journal": rj,
                          "version": os.path.basename(env.rstrip("\\/")),
                          "source": "UGII_BASE_DIR"})

    for root in _SIEMENS_ROOTS:
        for rj in glob.glob(os.path.join(root, "NX *", "NXBIN", "run_journal.exe")):
            base = os.path.dirname(os.path.dirname(rj))
            cands.append({"base": base, "run_journal": rj,
                          "version": os.path.basename(base), "source": root})

    if not cands:
        return None
    # 去重后取最高版本
    seen, uniq = set(), []
    for c in cands:
        key = os.path.normcase(os.path.abspath(c["run_journal"]))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(c)
    uniq.sort(key=lambda c: _ver_key(c["version"]), reverse=True)
    return uniq[0]


def available():
    """本机是否具备 NX 读取能力。"""
    return find_nx() is not None


def _render(tpl, prt, xt, js, log):
    s = io.open(tpl, encoding="utf-8").read()
    s = s.replace("__PRT__", prt).replace("__XTOUT__", xt)
    s = s.replace("__JSONOUT__", js).replace("__LOGFILE__", log)
    return s


def extract_geometry(prt_path, xt_out=None, timeout=300, keep_temp=False):
    """用 NX 打开 prt，返回几何信息。

    Parameters
    ----------
    prt_path : str
        NX 零件文件（.prt）。可以是中文路径 —— 内部会先复制到 ASCII 临时目录。
    xt_out : str, optional
        若给出，把 NX 导出的 Parasolid 文本(.x_t)另存到该路径。
    timeout : int
        run_journal 超时（秒）。NX 冷启动通常 15~40 s，给足余量。
    keep_temp : bool
        保留临时目录（调试用）。

    Returns
    -------
    dict
        ``{"ok": bool, "geometry": dict|None, "xt_file": str|None,
           "log": str, "nx": dict, "error": str|None}``
    """
    nx = find_nx()
    if nx is None:
        return {"ok": False, "geometry": None, "xt_file": None, "log": "",
                "nx": None,
                "error": "未找到 Siemens NX（run_journal.exe）。"
                         "请安装 NX 或改用 Parasolid 文本 .x_t。"}

    prt_path = os.path.abspath(prt_path)
    if not os.path.isfile(prt_path):
        return {"ok": False, "geometry": None, "xt_file": None, "log": "",
                "nx": nx, "error": "文件不存在: %s" % prt_path}

    tmp = tempfile.mkdtemp(prefix="nxprt_")
    try:
        local_prt = os.path.join(tmp, "part.prt")
        shutil.copy2(prt_path, local_prt)
        xt_path = os.path.join(tmp, "geom.x_t")
        js_path = os.path.join(tmp, "geom.json")
        log_path = os.path.join(tmp, "job.log")
        job_path = os.path.join(tmp, "job.py")

        tpl = _TEMPLATE
        if not os.path.isfile(tpl):
            return {"ok": False, "geometry": None, "xt_file": None, "log": "",
                    "nx": nx, "error": "缺少 journal 模板: %s" % tpl}

        with io.open(job_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(_render(tpl, local_prt, xt_path, js_path, log_path))

        try:
            proc = subprocess.run(
                [nx["run_journal"], job_path],
                cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=timeout)
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            return {"ok": False, "geometry": None, "xt_file": None, "log": "",
                    "nx": nx, "error": "NX 执行超时（%d s）" % timeout}

        log = ""
        if os.path.isfile(log_path):
            log = io.open(log_path, encoding="utf-8", errors="replace").read()

        geom = None
        if os.path.isfile(js_path):
            try:
                geom = json.loads(io.open(js_path, encoding="utf-8").read())
            except ValueError:
                geom = None

        if not geom or not geom.get("ok"):
            err = (geom or {}).get("error") or "NX 未返回几何数据（rc=%s）" % rc
            return {"ok": False, "geometry": geom, "xt_file": None,
                    "log": log, "nx": nx, "error": err}

        xt_final = None
        if os.path.isfile(xt_path) and xt_out:
            xt_final = os.path.abspath(xt_out)
            d = os.path.dirname(xt_final)
            if d and not os.path.isdir(d):
                os.makedirs(d)
            shutil.copy2(xt_path, xt_final)
            # 旁注：把 NX 读到的几何参数写进 <x_t>.json。
            # 几何本体在 x_t 里是二进制编码/难反推的，但带着这份旁注，
            # 没有 NX 的机器也能直接拿到精确尺寸。
            try:
                shutil.copy2(js_path, xt_final + ".json")
            except Exception:
                pass

        return {"ok": True, "geometry": geom,
                "xt_file": xt_final, "log": log, "nx": nx, "error": None}
    finally:
        if not keep_temp:
            shutil.rmtree(tmp, ignore_errors=True)
