"""分析主流程：参数校验 → 建模 → 工况求解 → 判据评定 → 返回结构化结果。

A 档（解析估算）与 B 档（三维 FE）在这里汇合：
  * B 档给出逐工况峰值应力、环向应力与径向位移（判据依据）；
  * A 档只给量级参照（薄环离心应力、总离心力、榫头平均拉应力），
    用于发现"结果差一个数量级"这类建模错误，**不参与评定**。
"""
from __future__ import annotations

import math
import os

from . import criteria as crit_mod, model as model_mod, params as params_mod

from .core import blisk, plots, require_core, results as res_mod, viewer


# ---------------------------------------------------------------- 数据集外发

def _export(bm, par, results, ev, conv, workdir, figdir, viewer_url, dump_dir, say):
    """把网格/场量推给独立前端（可选），并生成报告插图。

    只搬数据与画图，不改任何评定结果；前端没起时静默落盘。
    返回 `{"figures": {...}, "pushed": bool}`；无可用 .frd 时返回 None。
    """
    ok = [r for r in results if r.ok and r.frd and os.path.isfile(r.frd)]
    if not ok:
        say("数据外发：没有可用的 .frd，跳过")
        return None
    geo = par.geometry()
    def push(kind, data):
        msg = {"project": "strength", "kind": kind, "data": data}
        got = viewer.push(viewer_url, msg, dump_dir=dump_dir) if (viewer_url or dump_dir) else False
        return got

    ref = next((r for r in ok if r.case.key == "S3"), ok[-1])
    frd = res_mod.read_frd(ref.frd)
    mesh = viewer.mesh_payload(frd, geo.n_sectors, geo.angle_deg)
    pushed = push("mesh", mesh)

    rows = []
    for r in ok:
        v = res_mod.read_frd(r.frd)
        data = viewer.case_payload(v, r.case.key, r.case.name, r.case.rpm(par),
                                   {k: r.metrics.get(k) for k in
                                    ("vm_eval", "vm_all", "vm_junc", "vm_bore",
                                     "vm_rim", "sth_bore_max", "ur_tip")})
        push("case", data)
        rows.append({"key": r.case.key, "name": r.case.name,
                     "rpm": r.case.rpm(par),
                     "vm_eval": r.metrics.get("vm_eval", r.metrics.get("vm_all")),
                     "vm_junc": r.metrics.get("vm_junc"),
                     "sth_bore": r.metrics.get("sth_bore_max"),
                     "ur_tip": r.metrics.get("ur_tip")})
    push("summary", {"verdict": ev["verdict"], "rows": rows,
                     "conv": None if not conv else {
                         "lc_base": conv.get("lc_base"), "lc": conv.get("lc"),
                         "key": conv.get("key"), "vm_base": conv.get("vm_base"),
                         "vm_conv": conv.get("vm_conv"), "allow": conv.get("allow"),
                         "exceeds": conv.get("exceeds")},
                     "meta": {"n_node": bm.n_node, "n_elem": bm.n_elem,
                              "sectors": geo.n_sectors, "angle_deg": geo.angle_deg,
                              "material": par.material["name"],
                              "rpm_rated": float(par["rpm_rated"]),
                              "r_bore": geo.r_in, "r_rim": geo.r_out,
                              "r_tip": (getattr(bm, "step_meta", {}) or {}).get("r_tip")}})

    out = {"figures": {}, "pushed": bool(pushed) or bool(viewer_url)}
    if not figdir or not plots.available():
        return out
    os.makedirs(figdir, exist_ok=True)
    try:
        f = viewer.fields(frd)
        secs = 4 if len(mesh["tris"]) * 4 < 26000 else 2
        if "vm" in f:
            name = "stress_%s.png" % ref.case.key.lower()
            vals = viewer.align(f["vm"][2], f["vm"][1], frd.node_ids)
            # 色标上限取 P99：自动量程会被叶根奇异带拉到 3000+ MPa，整张云图
            # 压成一片紫红；用 P99 保住主要应力梯度的层次，超范围按饱和显示。
            sv = sorted(v for v in vals if v is not None)
            vmax = sv[max(0, int(0.99 * len(sv)) - 1)] if sv else None
            plots.mesh_png(os.path.join(figdir, name), mesh["nodes"], mesh["tris"],
                           vals, "", "MPa", vmin=0.0, vmax=vmax, gamma=0.45,
                           sectors=secs, angle_deg=geo.angle_deg, elev=20, azim=-62)
            out["figures"]["stress"] = os.path.join(figdir, name)
        if "ur" in f:
            name = "disp_%s.png" % ref.case.key.lower()
            plots.mesh_png(os.path.join(figdir, name), mesh["nodes"], mesh["tris"],
                           viewer.align(f["ur"][2], f["ur"][1], frd.node_ids),
                           "", "mm", cmap="RdBu_r", symmetric=True,
                           sectors=secs, angle_deg=geo.angle_deg,
                           elev=20, azim=-62)
            out["figures"]["disp"] = os.path.join(figdir, name)
        if conv and conv.get("key"):
            keys = sorted(conv["cases"])
            base = {r.case.key: r for r in results if r.ok}
            plots.bars_png(
                os.path.join(figdir, "conv.png"), keys,
                [("lc=%.3g mm（本报告）" % (conv["lc_base"] * 1e3),
                  [(base[k].metrics.get("vm_eval", base[k].metrics.get("vm_all")) / 1e6)
                   if k in base and base[k].metrics.get("vm_eval", base[k].metrics.get("vm_all"))
                   else 0.0 for k in keys], "#2e86c1"),
                 ("lc=%.3g mm（对照）" % (conv["lc"] * 1e3),
                  [conv["cases"][k].get("vm_eval") / 1e6 if conv["cases"][k].get("vm_eval") else 0.0
                   for k in keys], "#e67e22")],
                "σ_vm 评定峰值 / MPa", "网格敏感性：评定峰值随 lc 的变化",
                limit=None if conv.get("allow") is None else conv["allow"] / 1e6)
            out["figures"]["conv"] = os.path.join(figdir, "conv.png")
    except Exception as exc:                  # 插图失败不影响结论
        say("插图生成失败：%s" % exc)
    return out


# ---------------------------------------------------------------- A 档参照

def analytic(par) -> dict:
    """解析参照（只用初等公式，结果标 A 档）。"""
    geo = par.geometry()
    mat = par.material
    rho = float(mat["rho"])
    w = par.omega
    r_mid = 0.5 * (geo.r_in + geo.r_out)
    r_bar = (2.0 / 3.0) * (geo.r_out ** 3 - geo.r_in ** 3) \
        / (geo.r_out ** 2 - geo.r_in ** 2)
    vol = math.pi * (geo.r_out ** 2 - geo.r_in ** 2) * geo.height
    f_total = rho * w * w * r_bar * vol               # 整盘离心力（360°）
    sigma_ring = rho * w * w * r_mid ** 2              # 薄环均匀环向应力
    sigma_max_bound = rho * w * w * geo.r_out ** 2    # 自由薄环外缘环向应力上界

    tenon = par.tenon()
    out = {
        "r_mid": r_mid, "r_bar": r_bar, "volume": vol,
        "mass": rho * vol, "f_centrifugal": f_total,
        "sigma_ring": sigma_ring, "sigma_outer_bound": sigma_max_bound,
        "blade_force": par.blade_force(),
    }
    if tenon is not None:
        area = 0.5 * (tenon.w_base + tenon.w_top) * (tenon.r_top - tenon.r_base)
        area_side = 0.5 * (tenon.w_base + tenon.w_top) * tenon.height
        out["tenon_section_area"] = area
        out["tenon_side_area"] = area_side
        out["tenon_pull_stress"] = par.blade_force() / max(area, 1e-12)
    return out


# ---------------------------------------------------------------- 网格敏感性
def _conv_check(par, crit, mat, workdir: str, say) -> dict:
    """用第二套 `lc`（`par["conv_lc"]`）重跑同一工况矩阵，量化评定值随网格的变化。

    存在的理由：STEP 里叶身最低点与轮缘圆柱面**相切**（二面角≈0），交界线是几何
    应力奇异点，峰值应力不随网格收敛。报告里的"评定值"取奇异带以外，但奇异带
    之外仍是同一奇异场的衰减段，网格加密后评定值照样会往上走（实测 lc 3→2 mm
    由 645.5 涨到 930.4 MPa）。不给对照，读者会把"刚过 5%"当成真实裕度。

    返回 None 表示未启用；返回 dict 时含两套网格节点/单元/配对、逐工况评定峰值、
    变化率和是否越过许用。
    """
    lc2 = par["conv_lc"]
    if lc2 in (None, "", 0):
        return None
    lc2 = float(lc2)
    lc1 = float(par["lc"])
    if abs(lc2 - lc1) < 1e-9:
        say("网格敏感性校核：conv_lc 与 lc 相同，跳过")
        return None

    lc_param = par.p["lc"]
    src0, conf0 = lc_param.source, lc_param.confidence
    sub = os.path.join(workdir, "conv")
    say("网格敏感性校核：再建一套 lc=%.4g mm 的网格（基准 lc=%.4g mm）"
        % (lc2 * 1e3, lc1 * 1e3))
    par.set("lc", lc2, source="网格敏感性校核", confidence="确定")
    try:
        bm2 = model_mod.build_model(par, sub)
        say("  ✓ 网格：%d 节点 / %d 单元；周期配对 %d/%d（残差 %.2e m）"
            % (bm2.n_node, bm2.n_elem, bm2.pair.n_pairs, bm2.pair.n_left,
               bm2.pair.max_resid))
        got = {}
        for c in model_mod.cases(par):
            if c.skipped:
                continue
            r2 = model_mod.run_case(bm2, par, c, sub)
            if not r2.ok:
                say("  ✗ %s 失败：%s" % (c.key, r2.message))
                continue
            got[c.key] = {
                "vm_eval": r2.metrics.get("vm_eval", r2.metrics.get("vm_all")),
                "vm_junc": r2.metrics.get("vm_junc"),
                "vm_blade": r2.metrics.get("vm_blade_eval"),
            }
            v = got[c.key]["vm_eval"]
            say("  ✓ %s 评定峰值 %s（奇异带内 %s）"
                % (c.key, "—" if v is None else "%.1f MPa" % (v / 1e6),
                   "—" if got[c.key]["vm_junc"] is None
                   else "%.1f MPa" % (got[c.key]["vm_junc"] / 1e6)))
    finally:
        par.set("lc", lc1, source=src0, confidence=conf0)

    return {"lc": lc2, "lc_base": lc1, "n_node": bm2.n_node,
            "n_elem": bm2.n_elem, "pairs": bm2.pair.n_pairs,
            "n_left": bm2.pair.n_left, "resid": bm2.pair.max_resid,
            "cases": got}


# ---------------------------------------------------------------- 主流程

def analyze(par, crit=None, workdir: str = ".", log=None,
            figdir: str = None, viewer_url: str = None, dump_dir: str = None) -> dict:
    """完整分析。返回可直接交给 report 的结构化结果。

    `figdir`    给了就生成报告插图（PNG）；`viewer_url`/`dump_dir` 给了就把网格与
    场量推给独立前端 `blisk-viewer`（前端没起时静默落盘，绝不影响求解）。
    """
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

    mat = par.material
    mat["sigma_y"] = par["sigma_y"]
    mat["sigma_b"] = par["sigma_b"]

    say("建模：扇区 %.3g°（%d 叶），带榫头=%s"
        % (par.geometry().angle_deg, int(par["n_blades"]),
           bool(par["has_tenon"])))
    bm = model_mod.build_model(par, workdir)
    say("网格：%d 节点 / %d 单元；周期配对 %d/%d（残差 %.2e m）"
        % (bm.n_node, bm.n_elem, bm.pair.n_pairs, bm.pair.n_left,
           bm.pair.max_resid))

    results = []
    for c in model_mod.cases(par):
        if c.skipped:
            results.append(model_mod.CaseResult(case=c, message="跳过：%s" % c.skip_reason))
            say("%s %s → %s" % (c.key, c.name, c.skip_reason))
            continue
        say("%s %s → 求解中（%g r/min）" % (c.key, c.name, c.rpm(par)))
        r = model_mod.run_case(bm, par, c, workdir)
        if not r.ok:
            say("  ✗ 失败：%s" % r.message)
        else:
            say("  ✓ σ_vm,max=%.1f MPa，%.1f s"
                % (r.metrics.get("vm_all", float("nan")) / 1e6, r.seconds))
        results.append(r)

    ev = crit.evaluate([r for r in results], mat)

    # ---- 网格敏感性（可选）：第二套 lc 上重跑同一工况矩阵 ----
    conv = _conv_check(par, crit, mat, workdir, say)
    if conv and conv["cases"]:
        main = {r.case.key: r for r in results if r.ok}
        keys = [k for k in conv["cases"] if k in main
                and main[k].metrics.get("vm_eval") is not None]
        if keys:
            worst = max(keys, key=lambda k: conv["cases"][k]["vm_eval"])
            v0 = main[worst].metrics.get("vm_eval")
            v1 = conv["cases"][worst]["vm_eval"]
            allow, _, _ = crit.allowable(mat, worst)
            conv.update({
                "key": worst,
                "vm_base": float(v0), "vm_conv": float(v1),
                "ratio": float(v1) / float(v0) if v0 else None,
                "allow": allow,
                "exceeds": bool(allow is not None and v1 > allow),
            })
            r100 = (conv["ratio"] - 1.0) * 100.0 if conv["ratio"] else 0.0
            ev["warns"].append(
                "网格敏感性：%s 的评定峰值在 lc=%.4g mm 下为 %.1f MPa，"
                "相对本报告网格（lc=%.4g mm）的 %.1f MPa 变化 %+.1f%%"
                % (worst, conv["lc"] * 1e3, v1 / 1e6, conv["lc_base"] * 1e3,
                   v0 / 1e6, r100))
            if conv["exceeds"]:
                ev["warns"].append(
                    "网格敏感性：加密后 %s 的评定峰值 %.1f MPa **已超许用 %.1f MPa**，"
                    "说明评定值不是网格无关值（叶根-轮缘相切线附近应力不收敛），"
                    "本报告结论不能作为最终判定" % (worst, v1 / 1e6, allow / 1e6))
                ev["conv_downgraded"] = True
        ev["conv"] = conv

    if ev.get("conv_downgraded") and ev["verdict"] == "通过":
        ev["capped_from"] = "通过"
        ev["capped"] = True
        ev["verdict"] = "降级使用"
    verdict = par.capped_conclusion(ev["verdict"])
    if verdict != ev["verdict"]:
        ev["capped"] = True
        ev.setdefault("capped_from", ev["verdict"])
        ev["verdict"] = verdict

    exp = _export(bm, par, results, ev, conv, workdir, figdir, viewer_url, dump_dir, say)

    return {
        "ok": True, "stage": "完成", "model": bm, "cases": results,
        "eval": ev, "verdict": verdict, "params": par, "criteria": crit,
        "material": mat, "analytic": analytic(par),
        "problems": list(bm.problems),
        "conv": conv,
        "figures": (exp or {}).get("figures", {}),
        "viewer": bool((exp or {}).get("pushed")),
        "thermal": par.has_thermal(),
    }
