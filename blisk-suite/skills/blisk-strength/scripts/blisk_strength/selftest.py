"""自检：环境 + 内核链路 + 参数/判据 + 建模/求解 + 报告。

输出风格与 `impeller-vibration` 一致（中文分组、逐项打勾、失败计数），
退出码 0 = 全绿，2 = 有失败。

自检算例刻意用粗网格（lc 0.012 m），目的是验证链路与判据口径，
不是精度示范；精度基准在内核 `blisk-fe-core` 的自检里。
"""
from __future__ import annotations

import os
import shutil
import tempfile
import time

import numpy as np

from . import analysis, core, criteria, model, params, report

ROW = "%-46s %s"
FAILS = []


def _row(label: str, ok, detail: str = ""):
    print(ROW % (label, ("[OK]  " if ok else "[FAIL]") + ("  " + detail if detail else "")))
    if not ok:
        FAILS.append(label)


def _hdr(text: str):
    print("\n=== %s ===" % text)


def _quick_params(workdir: str):
    par = params.Inputs()
    par.set("lc", 0.012, "自检", "确定")
    par.set("lc_tenon", 0.004, "自检", "确定")
    par.set("rpm_rated", 15000.0, "自检", "确定")
    return par


def main(quick: bool = False) -> int:
    global FAILS
    FAILS = []
    t0 = time.time()

    _hdr("A 环境与内核")
    _row("共享内核目录", bool(core.CORE_OK), core.CORE_DIR)
    ok, info = core.ccx_available()
    _row("CalculiX 可执行", ok, info)
    try:
        import docx, gmsh, numpy  # noqa: F401
        _row("依赖 numpy / gmsh / python-docx", True, "已导入")
    except Exception as e:
        _row("依赖 numpy / gmsh / python-docx", False, str(e))
    print(ROW % ("OMML 公式可用（本机 Office）",
                 "[INFO]  " + ("有 XSL，公式为 Word 原生对象"
                               if core.docx_card.OMML_OK
                               else "无 Office XSL，公式降级为文本（其余内容照常生成）")))

    _hdr("B 参数与判据")
    par = params.Inputs()
    issues = par.validate()
    _row("缺省参数自洽（无阻断项）", not issues, "；".join(issues))
    bad = params.Inputs()
    bad.set("r_rim", bad["r_bore"], "自检", "确定")
    _row("非法几何被识别（r_rim ≤ r_bore）", bool(bad.validate()),
         "；".join(bad.validate()))
    bad2 = params.Inputs()
    bad2.set("tenon_w_top", 0.05, "自检", "确定")
    _row("榫头超宽被识别（顶部宽 > 扇区弧长）", bool(bad2.validate()),
         "；".join(bad2.validate()))
    miss = [k for k, m in params.MATERIALS.items()
            if not all(x in m for x in ("E", "rho", "nu", "alpha", "allow"))]
    _row("材料库字段完整（%d 种）" % len(params.MATERIALS), not miss, str(miss))
    crit = criteria.Criteria()
    _row("判据默认来源均为“缺省”",
         all(c.source == "缺省" for c in crit.c.values()), "")
    _row("无温度场时结论封顶为“降级使用”",
         par.capped_conclusion("通过") == "降级使用",
         par.capped_conclusion("通过"))

    if quick:
        print("\n（--quick：跳过求解类检查）")
        return 0 if not FAILS else 2

    _hdr("C 建模（含榫头）")
    work = tempfile.mkdtemp(prefix="blisk_str_")
    try:
        par = _quick_params(work)
        res = analysis.analyze(par, crit, workdir=work,
                               log=lambda m: print("    " + m))
        if not res.get("ok"):
            _row("分析主流程", False, "；".join(res.get("problems", [])))
            return 2
        bm = res["model"]

        _row("网格规模", bm.n_node > 0 and bm.n_elem > 0,
             "%d 节点 / %d 单元" % (bm.n_node, bm.n_elem))
        import re
        with open(bm.mesh.inp_path, "r", encoding="utf-8", errors="ignore") as fh:
            txt = fh.read()
        types = set(re.findall(r"\*ELEMENT\s*,\s*TYPE\s*=\s*(\w+)",
                              txt, flags=re.I))
        _row("单元类型全为 C3D10", types == {"C3D10"}, str(sorted(types)))
        _row("周期配对 100%", bm.pair.ok,
             "%d/%d 对，残差 %.2e m" % (bm.pair.n_pairs, bm.pair.n_left,
                                       bm.pair.max_resid))
        sizes = {k: int(np.asarray(v).size) for k, v in bm.sets.items()}
        _row("节点集非空（NHOLE/NRIM/NTENON）",
             sizes["NHOLE"] > 0 and sizes["NRIM"] > 0 and sizes["NTENON"] > 0,
             str(sizes))
        ten = par.tenon()
        idx = {int(t): i for i, t in enumerate(bm.mesh.tags)}
        coords_ten = np.array([bm.mesh.coords[idx[int(t)]] for t in bm.sets["NTENON"]])
        mid = 0.5 * bm.geo.angle
        # 榫头顶面是 x=r_top 的平面（随扇区中位角旋转），用平面距离精确校核
        dist = coords_ten[:, 0] * np.cos(mid) + coords_ten[:, 1] * np.sin(mid)
        _row("榫头顶面节点到顶面平面的距离 = r_top",
             np.allclose(dist, ten.r_top, atol=1e-9), "max|Δ| = %.2e m"
             % float(np.max(np.abs(dist - ten.r_top))))
        sets = core.blisk.nsets_for_deck(bm)
        _row("固定集已剔除周期从面节点",
             np.intersect1d(sets["NHOLE"], bm.pair.left_tags).size == 0,
             "%d 个固定节点" % np.asarray(sets["NHOLE"]).size)

    finally:
        pass

    _hdr("D 求解与物理校核")
    by_key = {r.case.key: r for r in res["cases"]}
    s1 = by_key["S1"]
    _row("S1 零载位移≈0", s1.ok and s1.metrics.get("u_max", 1) < 1e-9,
         "u_max = %.2e m" % s1.metrics.get("u_max", float("nan")))
    s2 = by_key["S2"]
    bound = par.material["rho"] * par.omega2 * par["r_rim"] ** 2
    sth = s2.metrics.get("sth_bore_max", 0.0)
    _row("S2 轴孔环向应力在 (0, ρω²r_out²]",
         s2.ok and 0 < sth <= 1.05 * bound,
         "σθ = %.1f MPa，上界 %.1f MPa" % (sth / 1e6, bound / 1e6))
    s3 = by_key["S3"]
    k = float(par["overspeed_factor"])
    ratio = s3.metrics.get("vm_all", 0) / max(s2.metrics.get("vm_all", 1e-12), 1e-12)
    _row("S3/S2 峰值应力比 ≈ k²", s3.ok and abs(ratio - k * k) / (k * k) < 0.05,
         "实测 %.3f / 理论 %.3f" % (ratio, k * k))
    s4 = by_key["S4"]
    _row("S4 榫头顶径向位移 > 0（拉力已施加）",
         s4.ok and s4.metrics.get("ur_tenon", 0) > 0,
         "u_r = %.3e m" % s4.metrics.get("ur_tenon", float("nan")))

    # 载荷分配：合力大小 = F_blade，方向沿径向
    tags = np.asarray(bm.sets["NTENON"], dtype=np.int64)
    coords = np.array([bm.mesh.coords[{int(t): i for i, t in enumerate(bm.mesh.tags)}[int(t)]]
                       for t in tags])
    loads = core.parts.radial_loads(coords, tags, par.blade_force())
    fx, fy = loads[0].values.sum(), loads[1].values.sum()
    _row("榫头径向合力 = F_blade",
         abs(np.hypot(fx, fy) - par.blade_force()) / par.blade_force() < 1e-9,
         "合力 %.4g N / 目标 %.4g N" % (np.hypot(fx, fy), par.blade_force()))

    _hdr("E 判据与报告")
    crit2 = criteria.Criteria()
    crit2.set("sf_allow", 0.01, "自检")
    mat2 = dict(par.material)
    mat2["sigma_y"] = None
    mat2["sigma_b"] = None
    ev2 = crit2.evaluate(res["cases"], mat2)
    _row("判据可配置：收紧许用 → 改判不通过", ev2["verdict"] == "不通过",
         ev2["verdict"])
    _row("默认判据下结论封顶生效", res["verdict"] in ("降级使用", "不通过"),
         res["verdict"])

    md = report.build_markdown(res)
    _row("markdown 报告含 8 个一级章节",
         all(("## %d " % i) in md for i in range(1, 9)), "%d 字符" % len(md))
    md_path = os.path.join(work, "report.md")
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(md)
    docx_path = os.path.join(work, "report.docx")
    try:
        report.build_docx(res, docx_path)
        from docx import Document
        d = Document(docx_path)
        styles = {p.style.name for p in d.paragraphs}
        _row("Word 报告生成且套用模板样式",
             ("Title" in styles) and ("正文文" in styles) and len(d.tables) >= 6,
             "%d 段 / %d 表" % (len(d.paragraphs), len(d.tables)))
    except Exception as e:
        _row("Word 报告生成且套用模板样式", False, repr(e))

    shutil.rmtree(work, ignore_errors=True)
    n_fail = len(FAILS)
    print("\n共 %d 项检查，失败 %d 项，用时 %.1f s。"
          % (21, n_fail, time.time() - t0))
    if n_fail:
        print("失败项：\n  - " + "\n  - ".join(FAILS))
    return 0 if n_fail == 0 else 2
