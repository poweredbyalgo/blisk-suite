# -*- coding: utf-8 -*-
"""盘体尺寸读取：Siemens NX ``.prt`` / Parasolid ``.x_t`` / ``.x_b``。

设计依据（均为实测，不是记忆）：

* NX ``.prt`` 是 OLE2 复合容器，几何以内嵌的 Parasolid 传输段存放。
  该段的 ``FORMAT`` 决定能否纯 Python 解析：
    - ``FORMAT=text``  → 坐标是明文浮点，可解析；
    - ``FORMAT=binary`` → 变长二进制编码（实测扫 double / float 均为噪声，
      精确值命中数为 0），纯 Python 无法解析尺寸，只能读元数据。
* Parasolid 文本（``.x_t``）的 body 是连续的数值 token 流，坐标以
  ``x y z`` 三元组出现（回转体子午面点满足 y≈0）。据此可提取回转体
  （草图旋转盘体）的半径与轴向范围。
* 该提取对**圆柱面/平面**（精确几何）可靠；对 B-spline 曲面会混入控制点
  （控制点半径偏大），故结果标注为“候选值”，需人工核对。

对外只暴露 :func:`read_part` 与 :func:`to_param_patch`。
"""
from __future__ import annotations

import io
import json
import os
import re

_MAGIC_OLE2 = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_PS_MAGIC = b"**ABCDEFGHIJKLMNOPQRSTUVWXYZ"

# 非整数浮点 token：坐标/半径/参数，排除纯整数（节点类型号与索引）。
# 注意不能写成 (\d+[eE][-+]?\d+)(?:[eE][-+]?\d+)? —— 那样十六进制残片
# "83490e5e04" 会被当成双指数浮点，float() 直接抛 ValueError。
_NUM_RE = re.compile(
    r"[-+]?(?:\d+\.\d*|\.\d+)(?:[eE][-+]?\d+)?|[-+]?\d+[eE][-+]?\d+")

# NX 导出的 x_t 附带属性块（owner / mesh / polyline / SDL 等），其 id 是
# 32 位十六进制 GUID（含 a-f 字母）。纯数字片段会被上面的正则误当坐标，
# 故先把"含字母且长度 ≥16"的十六进制串整段抹掉。
_HEX_ID_RE = re.compile(r"\b(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{16,}\b")

# 头部的 KEY=VALUE; 字段
_HDR_RE = re.compile(r"^([A-Z_]+)=([^;\r\n]*);", re.M)


def _header_fields(text):
    """从 Parasolid 头部提取 KEY=VALUE 元数据。"""
    out = {}
    for k, v in _HDR_RE.findall(text):
        out[k] = v.strip()
    return out


def read_part(path, use_nx=True):
    """读取盘体文件，返回统一结构。

    Parameters
    ----------
    path : str
        NX ``.prt`` 或 Parasolid ``.x_t`` / ``.x_b``。
    use_nx : bool
        仅对 ``.prt`` 有效。为 True 且本机装有 NX 时，调用 ``run_journal``
        让 NX 打开部件、直接读 B-rep 并顺带导出 Parasolid 文本（.x_t）。
        设 False 或环境变量 ``IMPELLER_NO_NX=1`` 可跳过（离线/无 NX 环境）。

    Returns
    -------
    dict
        ``source`` / ``kind`` / ``meta`` / ``disk`` / ``candidates`` / ``warnings``

        kind 取值：
          * ``nx_prt_via_nx``     经本机 NX 读出的 prt（几何与 x_t 均可用）
          * ``nx_prt_text``       NX prt，内嵌 Parasolid 为文本（可解析几何）
          * ``nx_prt_binary``     NX prt，内嵌 Parasolid 为二进制（只能读元数据）
          * ``x_t_text``          Parasolid 文本文件
          * ``x_b_binary``        Parasolid 二进制文件
          * ``unknown``           无法识别
    """
    path = os.path.abspath(path)
    if not os.path.isfile(path):
        raise FileNotFoundError(path)

    with open(path, "rb") as fh:
        head = fh.read(8)

    if head[:8] == _MAGIC_OLE2:
        allow_nx = use_nx and os.environ.get("IMPELLER_NO_NX") != "1"
        return _read_nx_prt(path, use_nx=allow_nx)
    return _read_plain_parasolid(path)


# ---------------------------------------------------------------- NX .prt ---

def _read_nx_prt(path, use_nx=True):
    out = {
        "source": path,
        "kind": "nx_prt_binary",
        "meta": {},
        "disk": None,
        "candidates": [],
        "warnings": [],
    }
    try:
        import olefile
    except ImportError:  # pragma: no cover - 离线环境兜底
        out["kind"] = "unknown"
        out["warnings"].append(
            "缺少 olefile，无法读取 NX prt。请先安装：pip install olefile")
        return out

    with olefile.OleFileIO(path) as ole:
        out["meta"]["streams"] = sorted(
            "/".join(e) for e in ole.listdir(streams=True, storages=True))
        # 零件属性（XML）与外部引用里的原名
        if ole.exists("part/attrs"):
            xml = ole.openstream("part/attrs").read().decode("utf-8", "ignore")
            out["meta"]["attributes"] = xml
        if ole.exists("UG_PART/ExternalReferences"):
            ref = ole.openstream("UG_PART/ExternalReferences").read().decode("latin1", "ignore")
            names = [s for s in ref.split("\x00") if s.lower().endswith(".prt")]
            if names:
                out["meta"]["original_name"] = names[0]

        if not ole.exists("UG_PART/UG_PART"):
            out["kind"] = "unknown"
            out["warnings"].append("prt 内未找到 UG_PART 主数据流，无法继续。")
            return out

        data = ole.openstream("UG_PART/UG_PART").read()

    pos = data.find(_PS_MAGIC)
    if pos < 0:
        out["kind"] = "unknown"
        out["warnings"].append("主数据流内未找到 Parasolid 段（**ABCDEFG 标记缺失）。")
        return out

    seg = data[pos:]
    end = seg.find(b"**END_OF_HEADER")
    header = seg[: end if end > 0 else 4096].decode("latin1", "ignore")
    hf = _header_fields(header)
    for k in ("APPL", "FORMAT", "SCH", "KEY", "DATE", "USER", "MC"):
        if k in hf:
            out["meta"][k] = hf[k]
    fmt = hf.get("FORMAT", "").strip().lower()
    out["meta"]["parasolid_format"] = fmt

    if fmt == "text" and end > 0:
        out["kind"] = "nx_prt_text"
        body = seg[end + len(b"**END_OF_HEADER"):].decode("latin1", "ignore")
        _fill_geometry(out, body)
    elif use_nx and _via_nx(path, out):
        pass                                  # 已由 NX 读出几何
    else:
        out["warnings"].append(
            "该 prt 的 Parasolid 段为 FORMAT=%s：几何是二进制编码，"
            "纯 Python 无法解析尺寸（实测 double/float 精确值命中 0 个）。"
            "本机未找到可用的 Siemens NX，无法自动转换。"
            "请在 NX 里 文件→导出→Parasolid，格式选【文本 Text】，"
            "导出 .x_t 后再用 --prt 读取。" % (fmt or "未知"))
    return out


def _via_nx(path, out):
    """让本机 NX 打开 prt，读 B-rep 并导出 .x_t（原地写入同目录）。

    成功时填充 ``out["disk"]`` / ``out["meta"]`` / ``out["xt_file"]`` 并返回 True。
    """
    try:
        try:
            from . import nx_bridge
        except (ImportError, ValueError):
            import nx_bridge
    except ImportError:
        return False

    nx = nx_bridge.find_nx()
    if nx is None:
        return False

    # x_t 落在 prt 同目录同名；目录不可写时放弃保留（几何已拿到）
    xt_out = os.path.splitext(path)[0] + ".x_t"
    try:
        res = nx_bridge.extract_geometry(path, xt_out=xt_out)
    except Exception as ex:                    # 目录只读 / 权限不足
        try:
            res = nx_bridge.extract_geometry(path, xt_out=None)
            xt_out = None
        except Exception:
            out["warnings"].append("NX 读取异常: %s" % ex)
            return False

    if not res.get("ok"):
        out["warnings"].append("NX（%s）读取失败：%s" % (nx["version"], res.get("error")))
        return False

    g = res["geometry"]
    out["kind"] = "nx_prt_via_nx"
    out["meta"]["nx_version"] = nx["version"]
    out["meta"]["rotational_axis"] = g.get("rotational_axis")
    out["meta"]["bbox_mm"] = g.get("bbox_mm")
    out["meta"]["cylinder_radii_mm"] = g.get("cylinder_radii_mm")
    out["disk"] = {
        "bore_radius_mm": g.get("bore_radius_mm"),
        "outer_radius_mm": g.get("outer_radius_mm"),
        "axial_length_mm": g.get("axial_length_mm"),
        "radius_count": len(g.get("cylinder_radii_mm") or []),
        "unit_scale": 1.0,
        "rotational_axis": g.get("rotational_axis"),
        "bbox_mm": g.get("bbox_mm"),
    }
    out["candidates"] = [
        {"radius_mm": r, "hits": 0, "on_axis": r in (g.get("on_axis_cylinder_radii_mm") or [])}
        for r in (g.get("cylinder_radii_mm") or [])
    ]
    out["xt_file"] = res.get("xt_file")
    msg = "几何由本机 %s 直接读取 B-rep（轴 %s，%d 个圆柱面），精度高于文本反推。" % (
        nx["version"], g.get("rotational_axis"), len(g.get("cylinder_radii_mm") or []))
    if res.get("xt_file"):
        msg += " Parasolid 文本已同时导出：%s" % os.path.basename(res["xt_file"])
    out["warnings"].append(msg)
    return True


# ------------------------------------------------------- Parasolid 文本 ---

def _read_plain_parasolid(path):
    out = {
        "source": path,
        "kind": "unknown",
        "meta": {},
        "disk": None,
        "candidates": [],
        "warnings": [],
    }
    with io.open(path, "rb") as fh:
        raw = fh.read()
    if raw[:2] in (b"B\x00", b"B ", b"BB"):
        out["kind"] = "x_b_binary"
        out["warnings"].append(
            "该文件是 Parasolid 二进制（.x_b），几何不可纯 Python 解析。"
            "请导出为 Parasolid 文本（.x_t）后再读。")
        return out

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin1", "ignore")

    hf = _header_fields(text[:4096])
    for k in ("APPL", "FORMAT", "SCH", "KEY", "DATE"):
        if k in hf:
            out["meta"][k] = hf[k]

    if "**END_OF_HEADER" not in text:
        out["warnings"].append("未找到 **END_OF_HEADER，不是有效的 Parasolid 文本文件。")
        return out

    out["kind"] = "x_t_text"

    # 旁注优先：NX 导出 x_t 时会写一份 <x_t>.json（B-rep 直读结果）。
    # 拿着 x_t 到没装 NX 的机器上时，直接读旁注即可拿到精确尺寸，
    # 不必做文本反推（对非 Y 轴向的盘体，反推会失败）。
    side = path + ".json"
    if os.path.isfile(side):
        try:
            g = json.loads(io.open(side, encoding="utf-8").read())
        except ValueError:
            g = None
        if g and g.get("ok") and g.get("outer_radius_mm"):
            out["kind"] = "x_t_text_with_sidecar"
            out["meta"]["sidecar"] = os.path.basename(side)
            out["meta"]["rotational_axis"] = g.get("rotational_axis")
            out["meta"]["bbox_mm"] = g.get("bbox_mm")
            out["disk"] = {
                "bore_radius_mm": g.get("bore_radius_mm"),
                "outer_radius_mm": g.get("outer_radius_mm"),
                "axial_length_mm": g.get("axial_length_mm"),
                "radius_count": len(g.get("cylinder_radii_mm") or []),
                "unit_scale": 1.0,
                "rotational_axis": g.get("rotational_axis"),
                "bbox_mm": g.get("bbox_mm"),
            }
            out["candidates"] = [
                {"radius_mm": r, "hits": 0,
                 "on_axis": r in (g.get("on_axis_cylinder_radii_mm") or [])}
                for r in (g.get("cylinder_radii_mm") or [])
            ]
            out["warnings"].append(
                "几何取自同名旁注 JSON（%s），该值是 NX 直读 B-rep 的结果，"
                "不是从文本反推的近似值。" % os.path.basename(side))
            return out

    body = text.split("**END_OF_HEADER", 1)[1]
    _fill_geometry(out, body)
    return out


def _fill_geometry(out, body):
    """从 Parasolid 文本 body 提取回转体候选尺寸（写入 out）。"""
    body = body.split("**END_OF_DATA", 1)[0]
    body = _HEX_ID_RE.sub(" ", body)          # 抹掉属性 GUID，避免误判为坐标
    toks = _NUM_RE.findall(body)
    if len(toks) < 9:
        out["warnings"].append("body 中数值 token 过少（%d 个），无法提取尺寸。" % len(toks))
        return

    vals = []
    for t in toks:
        try:
            vals.append(float(t))
        except ValueError:
            continue

    # 子午面点：连续三元组中间分量≈0  →  (r=|x|, z)
    pts = []
    n = len(vals)
    for i in range(n - 2):
        a, b, c = vals[i], vals[i + 1], vals[i + 2]
        if abs(b) < 1e-15 and (abs(a) > 1e-12 or abs(c) > 1e-12):
            pts.append((abs(a), c))
    if len(pts) < 3:
        out["warnings"].append("未提取到有效的子午面坐标点，可能不是回转体或坐标轴不在 Y 向。")
        return

    # 量纲判定：所有坐标绝对值 < 2 视为米，换算成毫米
    scale = 1.0
    vmax = max(max(abs(a), abs(c)) for a, c in pts)
    if vmax > 0 and vmax < 2.0:
        scale = 1000.0
        out["warnings"].append("坐标量级偏小（max=%.4g），按米制处理并换算为毫米。" % vmax)

    radii = [r * scale for r, _ in pts]
    zvals = [z * scale for _, z in pts]

    # 聚类：同半径在 x_t 中会反复出现
    def _cluster(vals_, tol=0.05, min_hits=2):
        buckets = {}
        for v in vals_:
            if v <= 1e-6:
                continue
            key = round(v / tol) * tol
            buckets.setdefault(key, []).append(v)
        out_ = []
        for k, arr in buckets.items():
            if len(arr) >= min_hits:
                out_.append((sum(arr) / len(arr), len(arr)))
        out_.sort(key=lambda t: t[0])
        return out_

    rc = _cluster(radii)
    out["candidates"] = [
        {"radius_mm": round(r, 3), "hits": h} for r, h in rc
    ]

    if len(rc) >= 2:
        # 频次门限：圆柱/平面类的顶点会在同一半径上反复出现（高频），
        # B-spline 控制点则每个只出现一两次。以最高频次的 30 % 为门限，
        # 滤掉控制点，避免外缘半径被 1.15 倍的控制点带偏。
        hmax = max(h for _, h in rc)
        thr = max(2, int(round(hmax * 0.3)))
        solid = [(r, h) for r, h in rc if h >= thr]
        if len(solid) < 2:
            solid = rc
        r_min = min(r for r, _ in solid)
        r_max = max(r for r, _ in solid)
        # 轴向范围：只保留与已确认半径配对的 z，并排除 |z| 离谱的噪声
        z_ok = [z for r, z in zip(radii, zvals) if abs(z) <= 1.5 * r_max]
        z_span = (max(z_ok) - min(z_ok)) if z_ok else 0.0
        out["disk"] = {
            "bore_radius_mm": round(r_min, 3),
            "outer_radius_mm": round(r_max, 3),
            "axial_length_mm": round(z_span, 3),
            "radius_count": len(solid),
            "unit_scale": scale,
        }
        out["warnings"].append(
            "尺寸为从 Parasolid 文本点云提取的候选值：圆柱面/平面精确，"
            "B-spline 曲面会混入控制点（偏大），请与图纸或 NX 核对后使用。")
    else:
        out["warnings"].append("显著半径不足 2 个，无法确定轴孔/外缘，仅输出候选表。")


# ------------------------------------------------------------- 参数映射 ---

def to_param_patch(result):
    """把读取结果转成可合并进参数 JSON 的补丁（只含盘体几何）。

    仅当能确定盘体尺寸时返回非空；否则返回 ``{}``，由调用方保持原参数。
    """
    disk = (result or {}).get("disk")
    if not disk:
        return {}
    patch = {
        "bore_radius": {"value": disk["bore_radius_mm"], "unit": "mm",
                        "source": "prt", "confidence": "估计"},
        "tip_radius": {"value": disk["outer_radius_mm"], "unit": "mm",
                       "source": "prt", "confidence": "估计"},
        "axial_length": {"value": disk["axial_length_mm"], "unit": "mm",
                         "source": "prt", "confidence": "估计"},
    }
    return patch
