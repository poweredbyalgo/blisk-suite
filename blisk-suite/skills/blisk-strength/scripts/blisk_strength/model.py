"""建模与求解：扇区 FE 模型 → 工况静力解 → 指标提取。

工况矩阵（S 系列）按"载荷组合"定义，不按"结果"定义：

| 代号 | 转速 | 叶片拉力 | 温度场 | 用途                         |
|------|------|----------|--------|------------------------------|
| S1   | 0    | 否       | 否     | 零载参考（只校验装卡与网格）   |
| S2   | 额定 | 否       | 否     | 纯离心（盘体基本工况）         |
| S3   | 超转 | 否       | 否     | 超转（考核轮缘/榫头塑性风险）  |
| S4   | 额定 | 是       | 否     | 离心 + 叶片离心拉力（榫头承载）|
| S5   | 额定 | 是       | 是     | 工作工况全载荷（无温度场则降级）|
| S6   | 超转 | 是       | 是     | 最恶劣组合（无温度场则跳过温度）|

每个算例都是一次独立的 ccx 静力分析；周期对称由 `*TIE` + `*CYCLIC
SYMMETRY MODEL` 承担，轴孔按固支处理。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import numpy as np

from .core import blisk, deck, require_core, results, runner


@dataclass
class Case:
    key: str
    name: str
    speed_k: float          # 转速倍数（1.0 = 额定）
    blade_pull: bool
    thermal: bool
    note: str = ""
    skipped: bool = False
    skip_reason: str = ""

    def rpm(self, par) -> float:
        return float(par["rpm_rated"]) * self.speed_k


@dataclass
class CaseResult:
    case: Case
    ok: bool = False
    metrics: dict = field(default_factory=dict)
    message: str = ""
    seconds: float = 0.0
    inp: str = ""
    dat: str = ""
    frd: str = ""


def cases(par) -> list:
    """按输入条件生成工况矩阵（温度场缺失时温度工况标记跳过）。

    STEP 模式（叶身实体参与求解）下离心载荷已直接作用在叶身上，不需要
    "榫头顶面等效拉力"，因此 S4 与 S2 等价，标为跳过；S5/S6 仍只加热载荷。
    """
    k = float(par["overspeed_factor"])
    step = bool(par["step_file"])
    pull = not step
    out = [
        Case("S1", "零载参考", 0.0, False, False,
             "只校验装卡与网格，位移应接近 0"),
        Case("S2", "额定离心", 1.0, False, False, "盘体基本工况"),
        Case("S3", "超转离心", k, False, False, "考核轮缘/榫头塑性风险"),
        Case("S4", "额定离心 + 叶片拉力", 1.0, pull, False,
             "榫头承载与轮缘局部弯曲"),
    ]
    if step:
        out[-1].skipped = True
        out[-1].skip_reason = ("STEP 模式下叶身已实体建模，离心载荷直接作用在叶身"
                               "（与 S2 等价，不需要等效叶片拉力）")
    if par.has_thermal():
        out.append(Case("S5", "工作工况（离心+拉力+温度）", 1.0, pull, True,
                        "热应力与热变形"))
        out.append(Case("S6", "超转 + 拉力 + 温度", k, pull, True,
                        "最恶劣组合"))
    else:
        s5 = Case("S5", "工作工况（离心+拉力+温度）", 1.0, pull, True,
                  "热应力与热变形")
        s5.skipped, s5.skip_reason = True, "未提供温度场（--temp-bore/--temp-rim）"
        out.append(s5)
    return out


def build_model(par, workdir: str):
    """建扇区模型（带榫头时一并建）。返回 fe_core.blisk.BliskModel。

    给了 `step_file` 时走 STEP 分支：实测整圈尺寸 + 切单扇区 + 叶身实体参与，
    此时 `tenon()` 已被 `params._ensure_step()` 强制为 None。
    """
    require_core()
    step = par["step_file"] or None
    return blisk.build(
        par.geometry(), tenon=par.tenon(),
        lc=float(par["lc"]), lc_tenon=float(par["lc_tenon"]),
        workdir=workdir, name="blisk",
        step_file=step, step_info=(par.step if step else None),
    )


def _thermal(par, model):
    """节点温度场：按半径线性插值（轮毂温度 → 轮缘温度）。"""
    t = par.temperature()
    if t is None:
        return None
    t_ref, profile = t
    coords = model.mesh.coords
    r = np.hypot(coords[:, 0], coords[:, 1])
    temps = {int(tag): float(profile(float(ri)))
             for tag, ri in zip(model.mesh.tags, r)}
    return deck.Thermal(alpha=float(par.material["alpha"]), t_ref=t_ref, temps=temps)


def _fix_set(model) -> dict:
    """固定集 = 轴孔面扣除周期从面节点（手册 7.133：TIE 从面节点不能再被 SPC）。"""
    return blisk.nsets_for_deck(model)


def run_case(model, par, case: Case, workdir: str, timeout: int = 1800) -> CaseResult:
    """求解一个工况并提取指标。"""
    require_core()
    res = CaseResult(case=case)
    if case.skipped:
        res.message = "跳过：%s" % case.skip_reason
        return res

    mat_m = par.material
    mat = deck.Material(E=float(mat_m["E"]), nu=float(mat_m["nu"]),
                        rho=float(mat_m["rho"]))
    sets = _fix_set(model)

    rpm = float(par["rpm_rated"]) * case.speed_k
    w2 = blisk.omega2(rpm) if rpm > 0 else 0.0
    cload = []
    if case.blade_pull and model.tenon is not None:
        tags = np.asarray(sets["NTENON"], dtype=np.int64)
        if tags.size:
            from fe_core import parts
            # 必须按 tags 的顺序取坐标，不能用 np.isin（它按网格顺序返回，
            # 与 tags 的顺序可能不同，错位后径向方向会整体偏转）
            idx = {int(t): i for i, t in enumerate(model.mesh.tags)}
            coords = np.array([model.mesh.coords[idx[int(t)]] for t in tags])
            cload = parts.radial_loads(coords, tags, par.blade_force(rpm))

    thermal = _thermal(par, model) if case.thermal else None
    static = deck.StaticCase(
        fix=[("NHOLE", 1, 3)],
        centrif=(w2, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)) if w2 > 0 else None,
        cload=cload, node_file=("U",), el_file=("S",), thermal=thermal,
    )
    out = os.path.join(workdir, "%s.inp" % case.key.lower())
    deck.write_job(out, model.mesh.inp_path, mat, sets=sets, static=static,
                   cyclic=deck.Cyclic(n=model.geo.n_sectors, pos_tol=2e-5),
                   title="blisk-strength %s" % case.key)
    rr = runner.run(out, timeout=timeout, require_dat=False)
    res.inp, res.dat, res.frd = out, rr.dat, rr.frd
    res.seconds = rr.seconds
    if not rr.ok:
        res.message = rr.message
        return res
    res.metrics = extract(model, par, rr.frd)
    res.ok = True
    return res


def extract(model, par, frd_path: str) -> dict:
    """从 frd 提取强度指标：等效应力分区峰值、环向应力、径向位移。"""
    frd = results.read_frd(frd_path)
    ids, pts, sig, mises = results.frd_stress(frd)
    _, pts_u, u, u_mag = results.frd_displacements(frd)
    r = np.hypot(pts[:, 0], pts[:, 1])

    geo = model.geo
    band = geo.r_out - geo.r_in
    masks = {
        "all": np.ones(pts.shape[0], dtype=bool),
        "bore": r <= geo.r_in + 0.15 * band,
        "rim": (r >= geo.r_out - 0.15 * band) & (r <= geo.r_out + 1e-9),
    }
    if model.tenon is not None:
        masks["tenon"] = r >= geo.r_out + 1e-9
    if model.has_blades:
        # STEP 模式：叶身是实体，单独统计叶身（含叶尖）的应力峰值
        masks["blade"] = r >= geo.r_out - 1e-9

    out = {"n_node": int(ids.size)}
    for name, mask in masks.items():
        pk = results.peak(mises, pts, mask)
        if pk is not None:
            v, loc, _ = pk
            out["vm_%s" % name] = v
            out["vm_%s_loc" % name] = [float(x) for x in loc]

    sth = results.hoop_stress(sig, pts)
    bore = masks["bore"]
    if np.isfinite(sth[bore]).any():
        out["sth_bore_max"] = float(np.nanmax(sth[bore]))
        out["sth_bore_mean"] = float(np.nanmean(sth[bore]))

    # 径向位移（取位移数据集与应力数据集的交集节点顺序一致的假设由 frd 保证）
    rr = np.hypot(pts_u[:, 0], pts_u[:, 1])
    ur = np.where(rr > 1e-12, (u[:, 0] * pts_u[:, 0] + u[:, 1] * pts_u[:, 1]) / rr, 0.0)
    if model.tenon is not None:
        ten = rr >= model.geo.r_out + 1e-9
        if ten.any():
            out["ur_tenon"] = float(np.abs(ur[ten]).max())
    if model.has_blades:
        bl = rr >= model.geo.r_out - 1e-9
        if bl.any():
            out["ur_blade"] = float(np.abs(ur[bl]).max())
            # 叶尖径向位移：取叶身区最大半径处 5% 带宽
            r_tip = float(model.step_meta.get("r_tip", rr[bl].max()))
            tip = rr >= r_tip - 0.05 * (r_tip - model.geo.r_out)
            if tip.any():
                out["ur_tip"] = float(np.abs(ur[tip]).max())
    rim = (rr >= model.geo.r_out - 0.15 * band) & (rr <= model.geo.r_out + 1e-9)
    if rim.any():
        out["ur_rim"] = float(np.abs(ur[rim]).max())
    out["u_max"] = float(u_mag.max())

    # ---- 叶根尖角：网格相关奇异，单列出来不参与评定 --------------------
    # STEP 模型的叶身根部与轮缘圆柱面相切（实测叶身最低点恰好 r = r_rim，
    # 与轮缘的夹角≈0）。这条交界线是**几何奇异点**：σ_vm 随网格加密单调
    # 增大、不收敛（实测 lc 3 mm → 2 mm，峰值 2171 → 3631 MPa（1.67×），
    # 而盘体 p99 仅 53 MPa）。按行业惯例，奇异点附近的峰值不能进判据，
    # 评定值取"叶根带以外"的峰值，奇异峰值单独列出供参考。
    if model.has_blades:
        lc = float(model.mesh.meta.get("lc", 0.003))
        band = 0.6 * lc
        r_tip = float(model.step_meta.get("r_tip", float(r.max())))
        tip_bl = r >= r_tip - 0.02 * max(r_tip - geo.r_out, 1e-9)
        if tip_bl.any():
            th = np.arctan2(pts[:, 1], pts[:, 0])
            th_c = float(np.median(th[tip_bl]))
            th_half = float(np.max(np.abs(th[tip_bl] - th_c))) + band / geo.r_out
            z = pts[:, 2]
            z0, z1 = float(z[tip_bl].min()), float(z[tip_bl].max())
            dth = np.abs((th - th_c + np.pi) % (2.0 * np.pi) - np.pi)
            junc = ((np.abs(r - geo.r_out) <= band) & (dth <= th_half)
                    & (z >= z0 - band) & (z <= z1 + band))
            out["junc_band"] = band
            pk = results.peak(mises, pts, junc)
            if pk is not None:
                out["vm_junc"] = float(pk[0])
                out["vm_junc_loc"] = [float(x) for x in pk[1]]
            pk = results.peak(mises, pts, ~junc)
            if pk is not None:
                out["vm_eval"] = float(pk[0])
                out["vm_eval_loc"] = [float(x) for x in pk[1]]
            # 叶身评定峰值（叶身区扣除奇异带）：报告里"叶身"一栏用它
            bl = r >= geo.r_out - 1e-9
            pk = results.peak(mises, pts, bl & ~junc)
            if pk is not None:
                out["vm_blade_eval"] = float(pk[0])
                out["vm_blade_eval_loc"] = [float(x) for x in pk[1]]
            # 轮缘带峰值同样扣除奇异带：不扣的话这一栏就是奇异峰值（S2 实测
            # 2125 MPa），读者会误当成轮缘真实应力；奇异峰值已单列在 vm_junc
            pk = results.peak(mises, pts, masks["rim"] & ~junc)
            if pk is not None:
                out["vm_rim"] = float(pk[0])
                out["vm_rim_loc"] = [float(x) for x in pk[1]]
    return out
