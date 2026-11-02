"""分析主流程：参数校验 → 建模 → 各转速点模态求解 → 坎贝尔/FSM → 判据评定。

A 档（解析估算）只做量级参照，**不参与评定**：

    f_nd = (1/2π) · [nd(nd²−1)/√(nd²+1)] · (t/r_m²) · √(E/(12ρ))

这是薄环面外弯曲（inextensional）近似，t 为径向厚度、r_m 为中径、nd ≥ 2。
本模型的盘体是厚盘（t/r 不小），实测频率会比该式低，故只用于发现
"结果差一个数量级"这类错误，报告里必须写明"仅量级参照"。
"""
from __future__ import annotations

import math
import os

from . import campbell, criteria as crit_mod, modes as modes_mod, params as params_mod

from .core import require_core


def analytic(par, nd_max: int = None) -> dict:
    """A 档薄环近似（nd ≥ 2，仅量级参照）。

    薄环公式 `f ∝ (t/r_m²)·√(E/12ρ)` 只在 `t/r_m` 小（薄环）时成立。轮盘是厚盘时
    （本例 r_in 8 mm / r_out 58 mm → t/r_m ≈ 0.61），该式给出的频率高出一个数量级以上
    （实测 ND8 ≈ 65 万 Hz），故这里给出 `thin` 标志；报告在 `thin=False` 时只写
    "A 档不适用"，不摆具体数字，避免把无效估计当成参照。
    """
    geo = par.geometry()
    mat = par.material
    e, rho = float(mat["E"]), float(mat["rho"])
    r_m = 0.5 * (geo.r_in + geo.r_out)
    t = geo.r_out - geo.r_in
    nd_max = int(par["nd_max"]) if nd_max is None else int(nd_max)
    t_over_rm = t / r_m if r_m > 0 else float("inf")
    out = {"r_mid": r_m, "thickness": t, "t_over_rm": t_over_rm,
           "thin": bool(t_over_rm <= 0.25), "ring": {}}
    if not out["thin"]:
        return out
    for nd in range(2, nd_max + 1):
        shape = nd * (nd * nd - 1.0) / math.sqrt(nd * nd + 1.0)
        f = (1.0 / (2.0 * math.pi)) * shape * (t / r_m ** 2) \
            * math.sqrt(e / (12.0 * rho))
        out["ring"][nd] = float(f)
    return out


def analyze(par, crit=None, workdir: str = ".", log=None) -> dict:
    """完整振动分析。返回可直接交给 report 的结构化结果。"""
    require_core()
    crit = crit or crit_mod.Criteria()
    os.makedirs(workdir, exist_ok=True)

    def say(msg):
        if log:
            log(msg)

    problems = par.validate()
    if problems:
        return {"ok": False, "stage": "参数校验", "problems": problems,
                "params": par, "criteria": crit}

    geo = par.geometry()
    n_orders = int(par["n_modes_per_nd"])
    rated = float(par["rpm_rated"])
    excitations = par.excitations()

    # ---- 节径上限：默认自动扩展到覆盖全部激励阶次（否则 FSM/坎贝尔会漏项）----
    nd_param = int(par["nd_max"])
    alias_max = max((campbell.alias_nd(e["eo"], int(par["n_blades"]))
                     for e in excitations), default=0)
    uncovered = []
    if bool(par["auto_nd"]):
        nd_used = max(nd_param, min(alias_max, par.nd_limit))
    else:
        nd_used = nd_param
        if alias_max > nd_used:
            uncovered = [e for e in excitations
                         if campbell.alias_nd(e["eo"], int(par["n_blades"])) > nd_used]

    say("建模：扇区 %.3g°（%d 叶），带榫头=%s，节径 0..%d，每族 %d 阶"
        % (geo.angle_deg, int(par["n_blades"]), bool(par["has_tenon"]),
           nd_used, n_orders))
    if nd_used != nd_param:
        say("节径上限由 %d 自动扩展到 %d（覆盖激励阶次的有效节径 %d）"
            % (nd_param, nd_used, alias_max))
    for e in uncovered:
        say("⚠ EO=%d（%s）的有效节径 %d 超出范围，本次未评定"
            % (e["eo"], e["source"],
               campbell.alias_nd(e["eo"], int(par["n_blades"]))))
    bm = modes_mod.build_model(par, workdir)
    say("网格：%d 节点 / %d 单元；周期配对 %d/%d（残差 %.2e m）"
        % (bm.n_node, bm.n_elem, bm.pair.n_pairs, bm.pair.n_left,
           bm.pair.max_resid))

    speeds, failures = [], []
    for rpm in par.speeds():
        say("转速 %g r/min（%.3g× 额定）→ 求解 %d 个节径"
            % (rpm, rpm / rated, nd_used + 1))
        s = modes_mod.run_speed(bm, par, rpm, workdir, nd_max=nd_used)
        if s.ok:
            say("  ✓ %d 个模态（去重前 %d 行），%.1f s%s"
                % (len(s.modes), s.n_raw, s.seconds,
                   "；" + s.message if s.message else ""))
        else:
            say("  ✗ 失败：%s" % s.message)
            failures.append(("%g r/min" % rpm, s.message))
        speeds.append(s)

    matrix = modes_mod.mode_matrix(speeds, nd_used, n_orders)
    branches = campbell.make_branches(matrix, rated)
    band = par.op_band()
    crossings = campbell.crossings(branches, excitations,
                                   int(par["n_blades"]), rated, band)
    fsm = campbell.fsm_table(branches, excitations,
                             int(par["n_blades"]), rated,
                             float(crit["fsm_limit"]))

    ev = crit.evaluate(fsm, crossings, problems=list(bm.problems),
                       speed_failures=failures, branches=branches)
    if uncovered:
        ev["warns"].append(
            "以下激励阶次的有效节径超出节径上限 %d，未参与评定：%s"
            % (nd_used, "、".join("EO=%d（%s）" % (e["eo"], e["source"])
                                 for e in uncovered)))
    verdict = par.capped_conclusion(ev["verdict"])
    if verdict != ev["verdict"]:
        ev["capped"] = True
        ev["capped_from"] = ev["verdict"]
        ev["verdict"] = verdict

    say("结论等级：%s；最小 FSM %.2f%%（下限 %.1f%%），工作带内共振交点 %d 个"
        % (verdict, fsm["worst"] if fsm["worst"] is not None else float("nan"),
           fsm["limit"], len(ev["resonance"])))

    return {
        "ok": True, "stage": "完成", "model": bm, "speeds": speeds,
        "matrix": matrix, "branches": branches, "excitations": excitations,
        "crossings": crossings, "fsm": fsm, "eval": ev, "verdict": verdict,
        "params": par, "criteria": crit, "material": par.material,
        "analytic": analytic(par, nd_used), "problems": list(bm.problems),
        "thermal": par.has_thermal(), "band": band,
        "nd_used": nd_used, "nd_param": nd_param, "uncovered": uncovered,
        "alias_max": alias_max,
    }
