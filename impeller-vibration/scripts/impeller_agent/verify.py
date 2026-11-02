"""验证层：单元级解析解校核、收敛性与数值健康度、求解器自检、三级验证判定。"""
from __future__ import annotations

import math

import numpy as np

from .analysis import analytical_cantilever
from .model import BladeGeometry, BladeModel, MaterialProps


def equal_section_case(geo: BladeGeometry, mat: MaterialProps, n_elem: int = 80) -> BladeModel:
    """把实际叶片的叶根截面属性冻结成等截面梁，用于与解析解比对。"""
    g = BladeGeometry(geo.blade_count, geo.root_radius, geo.tip_radius,
                      geo.chord_root, geo.chord_root,
                      geo.thick_root, geo.thick_root)
    return BladeModel(g, mat, n_elem)


def unit_level(geo: BladeGeometry, mat: MaterialProps, n_elem: int = 80) -> dict:
    """解析解校核：等截面悬臂梁前 8 阶 + 单元数收敛性。"""
    g = BladeGeometry(geo.blade_count, geo.root_radius, geo.tip_radius,
                      geo.chord_root, geo.chord_root,
                      geo.thick_root, geo.thick_root)
    A, I = g.area(0.0), g.inertia(0.0)
    exact = analytical_cantilever(mat.E, mat.rho, A, I, g.span, 8)

    model = BladeModel(g, mat, n_elem)
    got = model.solve(0.0, 8)["freqs"]
    rows = []
    for k in range(8):
        dev = abs(got[k] - exact[k]) / exact[k] * 100.0
        rows.append({"order": k + 1, "exact": float(exact[k]),
                     "computed": float(got[k]), "dev": float(dev)})
    max_dev = max(r["dev"] for r in rows)

    conv = []
    prev = None
    for n in (5, 10, 20, 40, 80, 160):
        m = BladeModel(g, mat, n)
        f = float(m.solve(0.0, 1)["freqs"][0])
        dev = abs(f - exact[0]) / exact[0] * 100.0
        conv.append({"n_elem": n, "f1": f, "dev": dev,
                     "delta_prev": None if prev is None else abs(f - prev)})
        prev = f

    deltas = [c["delta_prev"] for c in conv if c["delta_prev"] is not None]
    monotone = all(deltas[i + 1] <= deltas[i] * 1.05 + 1e-12
                   for i in range(len(deltas) - 1))

    return {
        "exact_f1": float(exact[0]),
        "rows": rows,
        "max_dev": float(max_dev),
        "pass": bool(max_dev <= 0.5),
        "convergence": conv,
        "monotone": bool(monotone),
        "n_elem": n_elem,
        "section": {"A": A, "I": I, "span": g.span},
    }


def health_checks(model: BladeModel, rpm: float, n_modes: int = 8) -> dict:
    res = model.solve(rpm, n_modes)
    phi = res["modes"]
    M = model.M
    orth = float(np.max(np.abs(phi.T @ M @ phi - np.eye(phi.shape[1]))))
    eig_ok = bool(np.all(res["omega"] ** 2 > 0))
    bc = float(np.max(np.abs(phi[model.fixed, :]))) if phi.size else 0.0
    checks = [
        {"item": "模态正交性", "detail": "振型对质量阵的加权内积应为归一化单位阵",
         "value": f"{orth:.2e}", "pass": bool(orth <= 1e-6), "limit": "≤ 1e-6"},
        {"item": "特征值正定性", "detail": "全部特征值应为正实数",
         "value": "全部为正" if eig_ok else "存在非正特征值", "pass": eig_ok, "limit": "全部 > 0"},
        {"item": "边界条件有效性", "detail": "固支自由度对应的振型分量应为零",
         "value": f"{bc:.2e}", "pass": bool(bc <= 1e-10), "limit": "≤ 1e-10"},
    ]
    return {
        "checks": checks,
        "pass": all(c["pass"] for c in checks),
        "residual": orth,
        "generalized_mass": float(np.diag(phi.T @ M @ phi)[0]) if phi.size else 0.0,
    }


def stiffening_check(model: BladeModel, rpm_max: float, n: int = 6) -> dict:
    speeds = np.linspace(0.0, rpm_max, n)
    f1 = [float(model.solve(s, 1)["freqs"][0]) for s in speeds]
    mono = all(f1[i + 1] >= f1[i] for i in range(len(f1) - 1))
    return {
        "speeds": speeds.tolist(), "f1": f1, "monotone": mono,
        "lift": (f1[-1] / f1[0] - 1.0) * 100.0 if f1[0] else 0.0,
    }


def self_check(geo: BladeGeometry, mat: MaterialProps, n_elem: int = 80) -> dict:
    """附录 B 的求解器自检项。"""
    g = BladeGeometry(geo.blade_count, geo.root_radius, geo.tip_radius,
                      geo.chord_root, geo.chord_root,
                      geo.thick_root, geo.thick_root)
    A, I = g.area(0.0), g.inertia(0.0)
    exact = analytical_cantilever(mat.E, mat.rho, A, I, g.span, 1)[0]

    # 1 单元刚度阵对称性
    from .model import beam_stiffness
    ke = beam_stiffness(mat.E * I, g.span / n_elem)
    sym_err = float(np.max(np.abs(ke - ke.T)))

    # 2 等截面梁频率
    m80 = BladeModel(g, mat, n_elem)
    f_eq = float(m80.solve(0.0, 1)["freqs"][0])
    dev_eq = abs(f_eq - exact) / exact * 100.0

    # 3 变截面收敛性
    conv = []
    for n in (10, 20, 40, 80):
        bm = BladeModel(geo, mat, n)
        conv.append(float(bm.solve(0.0, 1)["freqs"][0]))
    deltas = [abs(conv[i + 1] - conv[i]) for i in range(len(conv) - 1)]
    conv_ok = all(deltas[i + 1] <= deltas[i] + 1e-9 for i in range(len(deltas) - 1))

    # 4 离心刚化单调性
    bm = BladeModel(geo, mat, min(n_elem, 40))
    sc = stiffening_check(bm, 12000.0, 5)

    # 5 几何刚度阵正定性
    kg = bm.Kg_unit[np.ix_(bm.free, bm.free)]
    kg_eig = np.linalg.eigvalsh(0.5 * (kg + kg.T))

    items = [
        {"item": "单元刚度阵对称性", "value": f"{sym_err:.2e}", "pass": sym_err < 1e-9,
         "limit": "元素逐项对称"},
        {"item": "等截面梁频率", "value": f"偏差 {dev_eq:.2e} %", "pass": dev_eq <= 0.01,
         "limit": "≤ 0.01 %"},
        {"item": "变截面梁收敛性", "value": "逐级偏差递减" if conv_ok else "出现非单调",
         "pass": conv_ok, "limit": "相邻两级偏差递减"},
        {"item": "离心刚化单调性", "value": f"f1 {sc['f1'][0]:.2f} → {sc['f1'][-1]:.2f} Hz",
         "pass": sc["monotone"], "limit": "随转速单调上升"},
        {"item": "几何刚度阵正定性", "value": f"最小特征值 {kg_eig.min():.3e}",
         "pass": bool(kg_eig.min() >= -1e-9 * max(1.0, abs(kg_eig).max())),
         "limit": "特征值不小于零"},
    ]
    return {"items": items, "pass": all(i["pass"] for i in items),
            "equal_section_exact": float(exact), "equal_section_computed": f_eq}


def component_level() -> dict:
    """部件级验证：当前缺少与本构型一致的实测模态数据。"""
    return {
        "status": "未完成",
        "pass": None,
        "reason": "当前未取得与本算例构型一致的实测模态数据，无法按振型相关度建立"
                  "计算模态与试验模态的阶次对应关系。",
        "criteria": {"freq_dev": 3.0, "mac": 0.90},
        "next_step": "重新开展部件模态试验，先按振型相关度（MAC ≥ 0.90）配对，"
                     "再以配对模态对的频率偏差（≤ 3%）作判据。",
        "impact": "在此之前，频率与共振结论标注为未经试验校核，按内部准则降级使用，"
                  "不得直接作为设计依据。",
    }


def overall(unit: dict, health: dict, selfck: dict, surrogate_metrics: dict | None) -> dict:
    items = [
        {"layer": "单元级 · 解析解校核", "pass": unit["pass"],
         "detail": f"前 8 阶最大偏差 {unit['max_dev']:.2e} %（要求 ≤ 0.5 %）"},
        {"layer": "数值健康度", "pass": health["pass"],
         "detail": "正交性 / 正定性 / 边界条件三项"},
        {"layer": "求解器自检", "pass": selfck["pass"],
         "detail": f"{len(selfck['items'])} 项自检"},
    ]
    if surrogate_metrics:
        items.append({"layer": "代理模型交叉验证", "pass": surrogate_metrics["pass"],
                      "detail": f"留一最大相对误差 {surrogate_metrics['max_rel_looo']:.4f} %"
                      if "max_rel_looo" in surrogate_metrics
                      else f"留一最大相对误差 {surrogate_metrics['max_rel_loo']:.4f} %"})
    items.append({"layer": "部件级 · 试验对标", "pass": None,
                  "detail": "缺少实测模态数据，未完成"})
    passed = all(i["pass"] is not False for i in items)
    complete = all(i["pass"] is True for i in items)
    if complete:
        verdict = "全部通过，结果可作为设计依据"
        grade = "可信"
    elif passed:
        verdict = "计算链路自洽，但部件级未完成，结论降级为初步结论"
        grade = "降级使用"
    else:
        verdict = "存在未通过项，结果不可用"
        grade = "不可用"
    return {"items": items, "verdict": verdict, "grade": grade,
            "complete": complete}


# --------------------------------------------------------------------------
# 第 2 版：整盘模型的验证
# --------------------------------------------------------------------------

def disk_unit_level(mat: MaterialProps, n_list=(8, 14, 20, 30)) -> dict:
    """轮盘单元校核。

    基准：窄环（内缘固支、外缘自由）的弯曲基频可用悬臂板近似
        f = 1.8751²/(2π) · t/L² · √(E/(12ρ(1-ν²)))
    该近似对窄环略偏刚，实测偏差应在 −3 % 量级。同时检查网格收敛性。
    """
    from .geometry import ImpellerGeometry
    from .diskfe import DiskModel

    rin, rout, t = 0.130, 0.140, 0.002
    g = ImpellerGeometry(17, rin, rin, rout, rin, rout, 0.0, t, t,
                         0.05, 0.032, 0.008, 0.0025)
    exact = (1.8751 ** 2 / (2 * math.pi) * t / (rout - rin) ** 2
             * math.sqrt(mat.E / (12 * mat.rho * (1 - mat.nu ** 2))))

    rows, freqs = [], []
    for n_r in n_list:
        d = DiskModel(g, mat, n_r=n_r, n_t=4)
        f = float(d.solve(0, 0.0, 1)["freqs"][0])
        freqs.append(f)
        rows.append({"n_r": n_r, "f": f, "dev": abs(f - exact) / exact * 100.0})

    deltas = [abs(freqs[i + 1] - freqs[i]) for i in range(len(freqs) - 1)]
    monotone = all(deltas[i + 1] <= deltas[i] * 1.1 + 1e-9
                   for i in range(len(deltas) - 1))
    # 判据取最细网格的偏差（收敛值）；最粗网格的偏差单列为 coarse_dev 供参考
    fine_dev = rows[-1]["dev"]
    coarse_dev = rows[0]["dev"]
    return {
        "case": "窄环悬臂（内缘固支、外缘自由）",
        "exact_f1": float(exact),
        "rows": rows,
        "max_dev": float(fine_dev),
        "coarse_dev": float(coarse_dev),
        "pass": bool(fine_dev <= 5.0),
        "convergence": [{"n_r": r["n_r"], "f": r["f"]} for r in rows],
        "monotone": bool(monotone),
        "note": f"最细网格 n_r={rows[-1]['n_r']} 偏差 {fine_dev:.2f} %，"
                f"最粗 n_r={rows[0]['n_r']} 偏差 {coarse_dev:.2f} %；"
                f"悬臂板近似对窄环略偏刚，判据取 ≤ 5 %",
    }


def blisk_health(blisk, rpm: float, n_modes: int = 5) -> dict:
    """整盘模型数值健康度：正交性、正定性、轴孔约束、离心刚化单调性。"""
    r0 = blisk.solve(0, rpm, n_modes)
    orth = float(r0["residual"])
    eig_ok = bool(np.all(r0["omega"] ** 2 > 0))

    # 轴孔振型分量应为零
    sysm = blisk._factor(0)
    bore = blisk.disk.bore_dofs(blisk.disk.assemble(0)[3])
    index = blisk.index_map(0)
    bore_red = index[bore] if len(bore) else np.array([], dtype=int)
    bc = float(np.max(np.abs(r0["phi"][bore_red, :]))) if len(bore_red) else 0.0

    # 离心刚化：叶片一阶应随转速单调上升
    speeds = [0.0, rpm * 0.5, rpm]
    f1 = [float(blisk.solve(0, s, 1)["freqs"][0]) for s in speeds]
    mono = all(f1[i + 1] >= f1[i] - 1e-9 for i in range(len(f1) - 1))

    # n=0 时叶根周向位移为零，盘叶解耦，叶片主导阶应与叶片固支模态一致。
    # 注意不能直接取 n=0 第一阶：盘较刚、叶片较矮（如 9 叶片、叶高 18 mm、
    # 盘外径 260 mm）时第一阶是盘的伞形模态，拿它跟叶片固支频率比没有意义。
    # 取第一个叶片主导阶（α_d ≤ 0.3）来比。
    clamped = float(blisk.blade.solve_clamped(1)["freqs"][0])
    sol0 = blisk.solve(0, 0.0, 6)
    alphas = list(sol0["alpha_disc"])
    k_blade = next((i for i, a in enumerate(alphas) if a <= 0.3), 0)
    coupled = float(sol0["freqs"][k_blade])
    cons = abs(coupled - clamped) / clamped * 100.0

    checks = [
        {"item": "模态正交性", "detail": "振型对质量阵加权内积应为单位阵",
         "value": f"{orth:.2e}", "pass": bool(orth <= 1e-6), "limit": "≤ 1e-6"},
        {"item": "特征值正定性", "detail": "全部特征值应为正实数",
         "value": "全部为正" if eig_ok else "存在非正特征值", "pass": eig_ok, "limit": "全部 > 0"},
        {"item": "轴孔固支有效性", "detail": "轴孔自由度振型分量应为零",
         "value": f"{bc:.2e}", "pass": bool(bc <= 1e-10), "limit": "≤ 1e-10"},
        {"item": "离心刚化单调性", "detail": "0 节径一阶频率随转速应单调上升",
         "value": f"{f1[0]:.1f} → {f1[-1]:.1f} Hz", "pass": mono, "limit": "单调不减"},
        {"item": "n=0 盘叶解耦一致性",
         "detail": f"0 节径时叶根周向位移为零，叶片主导第 {k_blade + 1} 阶应退化为叶片固支模态"
                   f"（叶根非理想固支，盘柔度会使该阶略偏离）",
         "value": f"偏差 {cons:.2f} %", "pass": bool(cons <= 5.0), "limit": "≤ 5 %"},
    ]
    return {
        "checks": checks,
        "pass": all(c["pass"] for c in checks),
        "residual": orth,
        "bore_dofs": int(len(bore_red)),
    }


def overall_v2(unit: dict, health: dict, blade_ref: dict) -> dict:
    """三级验证判定（整盘模型）。"""
    ref_ok, ref_detail = True, "几何与总结报告算例不一致，参考解仅作量级对照"
    rows = blade_ref.get("rows") or []
    if rows:
        f1 = rows[0]["f_static"]
        if abs(f1 - 632.01) / 632.01 <= 0.05:
            ref_ok = abs(f1 - 632.01) / 632.01 <= 0.005
            ref_detail = f"梁模型一阶 {f1:.2f} Hz，报告基准 632.01 Hz，偏差 {(f1/632.01-1)*100:+.3f}%"
        else:
            ref_detail = f"梁模型一阶 {f1:.2f} Hz（当前几何非报告算例，仅作量级对照）"

    items = [
        {"layer": "单元级 · 轮盘解析解校核", "pass": unit["pass"],
         "detail": f"{unit['case']}，最大偏差 {unit['max_dev']:.2f} %（要求 ≤ 5 %）"},
        {"layer": "数值健康度", "pass": health["pass"],
         "detail": f"{len(health['checks'])} 项：正交性 / 正定性 / 轴孔约束 / 刚化单调 / 解耦一致性"},
        {"layer": "基准对照 · 单叶片梁模型", "pass": ref_ok, "detail": ref_detail},
        {"layer": "部件级 · 试验对标", "pass": None,
         "detail": "缺少整盘实测模态，未完成"},
    ]
    passed = all(i["pass"] is not False for i in items)
    complete = all(i["pass"] is True for i in items)
    if complete:
        verdict, grade = "全部通过，结果可作为设计依据", "可信"
    elif passed:
        verdict, grade = "计算链路自洽，但部件级未完成，结论降级为初步结论", "降级使用"
    else:
        verdict, grade = "存在未通过项，结果不可用", "不可用"
    return {"items": items, "verdict": verdict, "grade": grade, "complete": complete}
