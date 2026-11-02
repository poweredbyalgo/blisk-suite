"""模态求解：一个 job = 静力预应力步 + 每个节径一个 `*STEP,PERTURBATION` 频率步。

关键口径（全部实测，见 `blisk-fe-core/references/ccx_keywords.md`）：

1. **必须有前序静力步**，频率步才带 `PERTURBATION` 吃上预应力；而且即便转速为
   0（无离心载荷），也**要写一个只有约束的空静力步**——实测"无静力步 + 频率步"
   会输出近零频率的假模态（0.001 Hz 量级），静力步存在时结果正常。
2. 每个节径单独一步：`*SELECT CYCLIC SYMMETRY MODES,NMIN=nd,NMAX=nd`。
   一个 job 连续写多个频率步是可行的（实测 3 步与 3 个独立 job 的频率一致）。
3. ccx 对每个模态输出**前后行波一对**（同频），所以 `*FREQUENCY` 请求数
   必须是目标模态数的 2 倍；结果用 `results.dedupe_modes` 去重。
4. 频率步不写 `*NODE FILE` 也照样在 .dat 里输出 `E I G E N V A L U E OUTPUT`
   （实测），所以默认不写振型，避免 .frd 膨胀。
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field

import numpy as np

from .core import blisk, deck, require_core, results, runner


@dataclass
class SpeedModes:
    """某一转速下的模态结果（已按节径去重）。"""

    rpm: float
    ok: bool = False
    modes: list = field(default_factory=list)   # [results.EigenMode]
    seconds: float = 0.0
    inp: str = ""
    dat: str = ""
    message: str = ""
    n_raw: int = 0                              # 去重前的行数

    def unique_per_nd(self) -> dict:
        out = {}
        for m in self.modes:
            out.setdefault(m.nd, []).append(m)
        return out


def build_model(par, workdir: str):
    """建扇区模型（带榫头时一并建）。返回 fe_core.blisk.BliskModel。

    给了 `step_file` 时走 STEP 分支：叶身实体参与模态求解（含离心刚化）。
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
    t = par.temperature()
    if t is None:
        return None
    t_ref, profile = t
    r = np.hypot(model.mesh.coords[:, 0], model.mesh.coords[:, 1])
    temps = {int(tag): float(profile(float(ri)))
             for tag, ri in zip(model.mesh.tags, r)}
    return deck.Thermal(alpha=float(par.material["alpha"]), t_ref=t_ref, temps=temps)


def _blade_pull(par, model, sets, rpm):
    """叶片离心拉力（径向，施加在榫头顶面）；无榫头/STEP 实体叶身时返回空列表。"""
    if model.has_blades:
        return []           # STEP 模式：叶身实体，离心已由 CENTRIF 直接作用
    if not bool(par["include_blade_pull"]) or model.tenon is None:
        return []
    tags = np.asarray(sets["NTENON"], dtype=np.int64)
    if tags.size == 0:
        return []
    from fe_core import parts
    idx = {int(t): i for i, t in enumerate(model.mesh.tags)}
    coords = np.array([model.mesh.coords[idx[int(t)]] for t in tags])
    return parts.radial_loads(coords, tags, par.blade_force(rpm))


def modal_cases(par, nd_max: int = None) -> list:
    """每个节径一个频率步；请求模态数 = 2×目标（ccx 会输出前后行波对）。"""
    nd_max = int(par["nd_max"]) if nd_max is None else int(nd_max)
    n_req = int(par["n_modes_per_nd"]) * 2
    node_file = ("U",) if bool(par["write_mode_shapes"]) else ()
    return [deck.ModalCase(n_modes=n_req, nd=(nd, nd), node_file=node_file)
            for nd in range(nd_max + 1)]


def run_speed(model, par, rpm: float, workdir: str, timeout: int = 3600,
              nd_max: int = None) -> SpeedModes:
    """求解某一转速下的全部节径模态。"""
    require_core()
    nd_max = int(par["nd_max"]) if nd_max is None else int(nd_max)
    res = SpeedModes(rpm=float(rpm))
    mat_m = par.material
    mat = deck.Material(E=float(mat_m["E"]), nu=float(mat_m["nu"]),
                        rho=float(mat_m["rho"]))
    sets = blisk.nsets_for_deck(model)

    w2 = blisk.omega2(rpm) if rpm > 0 else 0.0
    thermal = _thermal(par, model) if par.has_thermal() else None
    static = deck.StaticCase(
        fix=[("NHOLE", 1, 3)],
        centrif=(w2, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)) if w2 > 0 else None,
        cload=_blade_pull(par, model, sets, rpm),
        node_file=(), el_file=(), thermal=thermal,
    )
    out = os.path.join(workdir, "vib_%06d.inp" % int(round(rpm)))
    deck.write_job(out, model.mesh.inp_path, mat, sets=sets, static=static,
                   modal=modal_cases(par, nd_max),
                   cyclic=deck.Cyclic(n=model.geo.n_sectors, pos_tol=2e-5),
                   title="blisk-vibration %g rpm" % rpm)
    rr = runner.run(out, timeout=timeout, require_dat=True)
    res.inp, res.dat, res.seconds = out, rr.dat, rr.seconds
    if not rr.ok:
        res.message = rr.message
        return res

    raw = results.parse_eigen(rr.dat)
    res.n_raw = len(raw)
    res.modes = [m for m in results.dedupe_modes(raw)
                 if m.nd is not None and m.nd <= nd_max]
    res.ok = True
    # 目标模态数不足时只记录，不判失败（高阶模态本身可能落在求解范围外）
    want = int(par["n_modes_per_nd"])
    per = res.unique_per_nd()
    short = {nd: len(v) for nd, v in per.items() if len(v) < want}
    if short or len(per) < nd_max + 1:
        res.message = ("模态数不足：%s；请求每节径 %d 阶"
                       % (short or "缺节径", want))
    return res


def freq_at(modes, nd: int, order: int) -> float:
    """取某节径第 order 阶（按频率升序，1 起）。"""
    vals = sorted(m.freq_hz for m in modes if m.nd == nd)
    if order < 1 or order > len(vals):
        return None
    return float(vals[order - 1])


def mode_matrix(speeds: list, nd_max: int, n_orders: int) -> dict:
    """整理成 {(nd, order): {rpm: f}}，缺失值为 None。"""
    out = {}
    for nd in range(nd_max + 1):
        for order in range(1, n_orders + 1):
            row = {}
            for s in speeds:
                row[s.rpm] = freq_at(s.modes, nd, order) if s.ok else None
            out[(nd, order)] = row
    return out


def omega(rpm: float) -> float:
    return 2.0 * math.pi * float(rpm) / 60.0
