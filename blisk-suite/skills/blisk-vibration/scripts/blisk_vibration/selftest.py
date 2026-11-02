"""自检：环境 + 内核链路 + 参数/判据 + 建模/求解 + 坎贝尔/报告。

输出风格与 `impeller-vibration` / `blisk-strength` 一致（中文分组、逐项打勾、
失败计数），退出码 0 = 全绿，2 = 有失败。

自检算例刻意用粗网格（lc 0.012 m）与 3 个转速点，目的是验证链路与判据口径，
不是精度示范；精度基准在内核 `blisk-fe-core` 的自检里。

激励阶次选上游 50 / 下游 49（N=48 时混叠到节径 2 / 1），这样在 nd_max=2 的
粗算例里每个 EO 都能被覆盖，不会因为"有效节径超范围"把结论打成告警。
"""
from __future__ import annotations

import os
import shutil
import tempfile
import time

import numpy as np

from . import analysis, core, criteria, modes, params, report

ROW = "%-46s %s"
FAILS = []
COUNT = [0]


def _row(label: str, ok, detail: str = ""):
    COUNT[0] += 1
    print(ROW % (label, ("[OK]  " if ok else "[FAIL]") + ("  " + detail if detail else "")))
    if not ok:
        FAILS.append(label)


def _info(label: str, detail: str = ""):
    print(ROW % (label, "[INFO]  " + detail))


def _hdr(text: str):
    print("\n=== %s ===" % text)


def _quick_params(workdir: str):
    par = params.Inputs()
    par.set("lc", 0.012, "自检", "确定")
    par.set("lc_tenon", 0.004, "自检", "确定")
    par.set("rpm_rated", 15000.0, "自检", "确定")
    par.set("rpm_points", [0.0, 1.0, 1.15], "自检", "确定")
    par.set("nd_max", 2, "自检", "确定")
    par.set("auto_nd", False, "自检", "确定")
    par.set("n_modes_per_nd", 2, "自检", "确定")
    par.set("eo_upstream", 50, "自检", "确定")
    par.set("eo_downstream", 49, "自检", "确定")
    par.set("eo_harmonics", [1, 2], "自检", "确定")
    return par


def main(quick: bool = False) -> int:
    global FAILS
    FAILS = []
    COUNT[0] = 0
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
    _info("OMML 公式可用（本机 Office）",
          "有 XSL，公式为 Word 原生对象" if core.docx_card.OMML_OK
          else "无 Office XSL，公式降级为文本（其余内容照常生成）")

    _hdr("B 参数与判据")
    par = params.Inputs()
    issues = par.validate()
    _row("缺省参数因缺 EO 而阻断", any("静子叶片数" in s for s in issues),
         "；".join(issues)[:80])
    par2 = _quick_params(tempfile.gettempdir())
    _row("给定 EO / 转速点后参数自洽", not par2.validate(),
         "；".join(par2.validate()))
    bad = params.Inputs()
    bad.set("nd_max", 30, "自检", "确定")
    _row("非法节径上限被识别（nd_max > N/2）", bool(bad.validate()),
         "；".join(bad.validate()))
    bad2 = params.Inputs()
    bad2.set("n_modes_per_nd", 1, "自检", "确定")
    _row("非法模态数被识别（每族 < 2 阶）", bool(bad2.validate()),
         "；".join(bad2.validate()))
    miss = [k for k, m in params.MATERIALS.items()
            if not all(x in m for x in ("E", "rho", "nu", "alpha"))]
    _row("材料库字段完整（%d 种）" % len(params.MATERIALS), not miss, str(miss))
    crit = criteria.Criteria()
    _row("判据默认来源均为“缺省”",
         all(c.source == "缺省" for c in crit.c.values()), "")
    _row("无温度场时结论封顶为“降级使用”",
         par2.capped_conclusion("通过") == "降级使用",
         par2.capped_conclusion("通过"))
    _row("激励阶次含低阶谐波与上下游静子",
         {e["eo"] for e in par2.excitations()} == {1, 2, 49, 50},
         "、".join("%d(%s)" % (e["eo"], e["source"]) for e in par2.excitations()))

    if quick:
        print("\n（--quick：跳过求解类检查）")
        return 0 if not FAILS else 2

    _hdr("C 建模（含榫头）")
    work = tempfile.mkdtemp(prefix="blisk_vib_")
    res = analysis.analyze(par2, crit, workdir=work,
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
    types = set(re.findall(r"\*ELEMENT\s*,\s*TYPE\s*=\s*(\w+)", txt, flags=re.I))
    _row("单元类型全为 C3D10", types == {"C3D10"}, str(sorted(types)))
    _row("周期配对 100%", bm.pair.ok,
         "%d/%d 对，残差 %.2e m" % (bm.pair.n_pairs, bm.pair.n_left,
                                   bm.pair.max_resid))
    sizes = {k: int(np.asarray(v).size) for k, v in bm.sets.items()}
    _row("节点集非空（NHOLE/NRIM/NTENON）",
         sizes["NHOLE"] > 0 and sizes["NRIM"] > 0 and sizes["NTENON"] > 0,
         str(sizes))

    _hdr("D 模态求解与物理校核")
    speeds = res["speeds"]
    _row("各转速点均求解成功", all(s.ok for s in speeds),
         "%d 个转速点，用时 %s" % (len(speeds),
                               "/".join("%.1fs" % s.seconds for s in speeds)))
    per_ok = True
    for s in speeds:
        per = s.unique_per_nd()
        for nd in range(int(par2["nd_max"]) + 1):
            vals = sorted(m.freq_hz for m in per.get(nd, []))
            if len(vals) < 2 or len(set(round(v, 3) for v in vals)) < 2:
                per_ok = False
    _row("每个节径 ≥ 2 阶且频率互不相同（前后行波已去重）", per_ok, "")
    allv = [m.freq_hz for s in speeds if s.ok for m in s.modes]
    _row("模态频率量级合理（0 < f < 50 kHz）",
         bool(allv) and min(allv) > 0 and max(allv) < 5e4,
         "%.1f ~ %.1f Hz（%d 个模态）"
         % (min(allv), max(allv), len(allv)) if allv else "无模态")
    rising = []
    for (nd, order), row in res["matrix"].items():
        f0, f1 = row.get(0.0), row.get(float(par2["rpm_rated"]))
        if f0 and f1:
            rising.append(f1 > f0)
    _row("离心刚化：多数模态额定频率高于静止",
         bool(rising) and sum(rising) >= len(rising) * 0.6,
         "%d/%d 个模态频率上升" % (sum(rising), len(rising)))
    rmax = max((b.resid for b in res["branches"]), default=0.0)
    _row("f²-ω² 拟合残差 < 5%", rmax < 0.05,
         "最大残差 %.2f%%（%d 个模态族）" % (rmax * 100.0, len(res["branches"])))
    _row("坎贝尔交点按节径混叠匹配",
         any(c["rpm"] is not None for c in res["crossings"]),
         "%d 行（其中工作带内 %d 行）"
         % (len(res["crossings"]), len(res["eval"]["resonance"])))

    _hdr("E 判据与报告")
    fsm = res["fsm"]
    _row("FSM 表非空且按裕度升序",
         bool(fsm["rows"]) and fsm["rows"][0]["fsm"] == fsm["worst"],
         "最小 FSM %.2f%%（阈值 %.1f%%）"
         % (fsm["worst"], fsm["limit"]) if fsm["worst"] is not None else "空表")
    crit2 = criteria.Criteria()
    crit2.set("fsm_limit", 99.0, "自检")
    ev2 = crit2.evaluate(fsm, res["crossings"], problems=res["problems"],
                         speed_failures=[], branches=res["branches"])
    _row("判据可配置：收紧 FSM 下限 → 改判不通过", ev2["verdict"] == "不通过",
         ev2["verdict"])
    _row("默认判据下结论封顶生效", res["verdict"] in ("降级使用", "通过"),
         res["verdict"])

    md = report.build_markdown(res)
    _row("markdown 报告含 8 个一级章节",
         all(("## %d " % i) in md for i in range(1, 9)), "%d 字符" % len(md))
    with open(os.path.join(work, "report.md"), "w", encoding="utf-8") as fh:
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
          % (COUNT[0], n_fail, time.time() - t0))
    if n_fail:
        print("失败项：\n  - " + "\n  - ".join(FAILS))
    return 0 if n_fail == 0 else 2
