"""智能体编排：六层流水线，语言层只负责语义，数值全部由确定性代码完成。

第 2 版以**整盘叶轮**为主体：
  轮盘（轴对称实体 + 傅里叶节径）与叶片（展开面内的板）在同一扇区里耦合求解，
  输出伞形（0 节径）、各阶节径的整盘模态，以及盘-叶耦合模态。
  单叶片梁模型保留为**参考解**，用于与《开发总结报告》的基准值对照。
"""
from __future__ import annotations

import math
import time
import traceback

import numpy as np

from . import verify
from .blisk import BliskModel
from .geometry import ImpellerGeometry
from .model import BladeGeometry, BladeModel, MaterialProps
from .params import (DEFAULT_SOURCE, MATERIALS, MERIDIONAL_ORDER, SPEC_BY_KEY,
                     ParamSet, blocking, meridional_defaults, meridional_note,
                     validate)

DEFAULTS = {
    "n_modes": 5,
    "fsm_limit": 5.0,
    "n_scan": 9,
}


class Stage:
    def __init__(self, key: str, name: str, layer: str):
        self.key = key
        self.name = name
        self.layer = layer
        self.t0 = 0.0
        self.ms = 0.0
        self.status = "pending"
        self.note = ""

    def start(self):
        self.t0 = time.perf_counter()
        self.status = "running"

    def done(self, note: str = "", status: str = "ok"):
        self.ms = (time.perf_counter() - self.t0) * 1000.0
        self.status = status
        self.note = note
        return self

    def to_dict(self) -> dict:
        return {"key": self.key, "name": self.name, "layer": self.layer,
                "ms": round(self.ms, 1), "status": self.status, "note": self.note}


STAGE_DEFS = [
    ("input", "输入条件处理", "输入理解层"),
    ("model", "子午几何与网格", "建模层"),
    ("solve", "整盘模态求解", "求解层"),
    ("post", "共振与后处理", "后处理层"),
    ("verify", "结果验证", "验证层"),
    ("report", "报告生成", "交互层"),
]



def _fill_geometry(ps: ParamSet) -> list[str]:
    """子午型线缺省：按出口尺寸比例推算，逐项标注为「缺省」并触发提示。

    界面上这 6 项已按比例预填（见 preset_example），所以本函数主要兜两件事：
      * 用户清空了某一项 —— 重新补上
      * 用户改了叶根/叶尖半径、缺省项没跟着动 —— 按新半径重算，避免尺寸脱节
    用户手工填过（confidence 非「缺省」）的项一律不动。
    """
    notes: list[str] = []
    if not (ps.has("root_radius") and ps.has("tip_radius")):
        return notes
    vals = meridional_defaults(ps.si("root_radius"), ps.si("tip_radius"))
    for key in MERIDIONAL_ORDER:
        p = ps.items.get(key)
        if p is not None and p.value is not None and p.confidence != "缺省":
            continue
        ps.set(key, vals[key], "mm", DEFAULT_SOURCE, "缺省", note=meridional_note(key))
    # 统计口径：调用结束后仍标注为缺省的项（预置算例本就带着缺省值，也要计进去）
    notes = [SPEC_BY_KEY[k].label for k in MERIDIONAL_ORDER
             if ps.has(k) and ps.items[k].confidence == "缺省"]
    return notes


def _infer_defaults(ps: ParamSet) -> list[str]:
    """缺省推理：仅对阻尼类与求解设置启用，并标注为估计值。

    激励阶次（上下游静子叶片数）不在此列——它们是共振判据的输入，
    必须由用户按实际设计值给出，不允许按叶片数 + 1 之类经验估算。
    """
    notes = []
    if not ps.has("aero_damping"):
        ps.set("aero_damping", 0.002, "-", "经验推理（0.001~0.003 取中值）", "估计",
               note="缺气动阻尼数据，按经验区间取中值")
        notes.append("气动阻尼按经验区间估计")
    if not ps.has("damping"):
        ps.set("damping", 0.002, "-", "经验推理", "估计", note="结构阻尼按经验值取 0.002")
        notes.append("结构阻尼按经验值估计")
    if not ps.has("pressure_amp"):
        ps.set("pressure_amp", 5.0, "kPa", "经验推理（尾迹激励量级）", "估计",
               note="缺激励压力幅值，按尾迹激励经验量级取 5 kPa，动应力绝对值仅作量级参考")
        notes.append("激励压力幅值按经验量级估计")
    if not ps.has("nu"):
        mat = MATERIALS.get(ps.material_key or "", {})
        ps.set("nu", mat.get("nu", 0.3), "-", "材料库", "确定")
    if not ps.has("rpm_min"):
        ps.set("rpm_min", 0.0, "r/min", "缺省", "确定", note="扫描下限取 0，覆盖起动与慢车")
    if not ps.has("beta2"):
        ps.set("beta2", 90.0, "°", "缺省（径向出口）", "缺省",
               note="未给出口安装角，按 β₂ = 90°（径向出口）处理，"
                    "此时叶片展开面与子午投影重合，与旧版模型一致")
        notes.append("出口安装角按 90°（径向出口）缺省")
    for k, v in (("n_modes", DEFAULTS["n_modes"]), ("fsm_limit", DEFAULTS["fsm_limit"])):
        if not ps.has(k):
            ps.set(k, v, SPEC_BY_KEY[k].unit, "缺省", "确定")
    return notes


def analyze(payload: dict, options: dict | None = None) -> dict:
    options = options or {}
    stages = {k: Stage(k, n, l) for k, n, l in STAGE_DEFS}
    order = [k for k, _, _ in STAGE_DEFS]
    result: dict = {"ok": False, "stages": [], "issues": [], "warnings": []}

    try:
        # ---------------- 1. 输入条件处理 ----------------
        stages["input"].start()
        ps = ParamSet.from_payload(payload)
        geom_notes = _fill_geometry(ps)
        issues = validate(ps)
        hard = blocking(issues)
        inference_notes = _infer_defaults(ps) if not hard else []
        if not hard:
            issues = validate(ps)
            hard = blocking(issues)

        result["issues"] = [i.to_dict() for i in issues]
        result["checklist"] = ps.checklist()
        if hard:
            stages["input"].done(f"{len(hard)} 项校验未通过，流程终止", "blocked")
            result["stages"] = [stages[k].to_dict() for k in order]
            result["error"] = "输入条件校验未通过，计算已阻断"
            result["blocked_by"] = [i.to_dict() for i in hard]
            return result

        n_modes = int(ps.raw("n_modes"))
        fsm_limit = float(ps.raw("fsm_limit"))
        rpm_rated = ps.si("rpm_rated")
        rpm_min = ps.si("rpm_min")

        geo = ImpellerGeometry(
            blade_count=int(ps.raw("blade_count")),
            r_bore=ps.si("bore_radius"),
            r_hub_in=ps.si("hub_inlet_radius"),
            r_hub_out=ps.si("root_radius"),
            r_shroud_in=ps.si("shroud_inlet_radius"),
            r_shroud_out=ps.si("tip_radius"),
            axial_length=ps.si("axial_length"),
            thick_bore=ps.si("disc_thick_bore"),
            thick_rim=ps.si("disc_thick_rim"),
            chord_root=ps.si("chord_root"),
            chord_tip=ps.si("chord_tip"),
            thick_root=ps.si("thick_root"),
            thick_tip=ps.si("thick_tip"),
            beta2=ps.si("beta2", math.pi / 2),
        )
        mat = MaterialProps(E=ps.si("E"), rho=ps.si("rho"),
                            nu=ps.raw("nu"), damping=ps.raw("damping"))
        dwg = options.get("drawing") or {}
        dwg_no = (dwg.get("meta") or {}).get("drawing_no") or dwg.get("file")
        stages["input"].done(
            (f"图纸 {dwg_no}，" if dwg_no else "")
            + f"{len(ps.checklist())} 个字段通过校验，{len(inference_notes)} 项经验估计，"
              f"{len(geom_notes)} 项型线缺省")

        # ---------------- 2. 建模 ----------------
        stages["model"].start()
        n_r = int(options.get("n_r", 28))
        n_t = int(options.get("n_t", 4))
        n_xi = int(options.get("n_xi", 4))
        blisk = BliskModel(geo, mat, n_r=n_r, n_t=n_t, n_xi=n_xi)
        stages["model"].done(
            f"轮盘 {n_r}×{n_t} 网格 / 叶片 {len(blisk.root_r)}×{n_xi}，"
            f"叶根半径 {geo.r_hub_in*1e3:.0f}→{geo.r_hub_out*1e3:.0f} mm，"
            f"β₂={geo.beta2_deg:.0f}°（展开弦长 {geo.blade_developed_length*1e3:.0f} mm，"
            f"包角 {math.degrees(geo.blade_wrap_angle):.0f}°）")

        # ---------------- 3. 求解 ----------------
        stages["solve"].start()
        t0 = time.perf_counter()
        nd_max = blisk.n_nd_max
        rated = {n: blisk.solve_ritz(n, rpm_rated, n_modes) for n in range(nd_max + 1)}
        static = {n: blisk.solve_ritz(n, 0.0, n_modes) for n in range(nd_max + 1)}
        n_scan = int(options.get("n_scan", DEFAULTS["n_scan"]))
        rpm_list = np.linspace(max(rpm_min, 0.0), rpm_rated, n_scan)
        sweep = blisk.sweep(rpm_list, min(n_modes, 4))
        t_modal = (time.perf_counter() - t0) * 1000.0
        stages["solve"].done(
            f"{nd_max + 1} 个节径 × {n_modes} 阶，{n_scan} 个转速点，{len(rated[0]['freqs'])} 阶收敛")

        # ---------------- 4. 后处理 ----------------
        stages["post"].start()
        excitations = _excitation_orders(ps, int(ps.raw("blade_count")), rpm_rated)
        res = blisk.resonance(sweep, rpm_rated, excitations)
        fsm = _fsm_table(rated, rpm_rated, fsm_limit, nd_max, excitations)
        primary = _primary_disk_mode(rated, static, blisk)
        campbell = _campbell_payload(sweep, rpm_list, rpm_rated, excitations)
        stages["post"].done(
            f"{len(res)} 个共振交点，最小裕度 {fsm['worst']:.2f}%" if fsm["worst"] is not None
            else "裕度未计算")

        # ---------------- 5. 验证 ----------------
        stages["verify"].start()
        unit = verify.disk_unit_level(mat)
        blade_ref = _blade_reference(ps, geo, mat, rpm_rated)
        health = verify.blisk_health(blisk, rpm_rated, n_modes)
        verdict = verify.overall_v2(unit, health, blade_ref)
        stages["verify"].done(
            f"轮盘解析解偏差 {unit['max_dev']:.2f}%，正交残差 {health['residual']:.1e}")

        # ---------------- 6. 组装 ----------------
        stages["report"].start()
        rows = []
        for n in range(nd_max + 1):
            items = []
            for k in range(len(rated[n]["freqs"])):
                items.append({
                    "order": k + 1,
                    "f_static": float(static[n]["freqs"][k]),
                    "f_rated": float(rated[n]["freqs"][k]),
                    "lift": float((rated[n]["freqs"][k] / static[n]["freqs"][k] - 1) * 100),
                    "alpha": float(rated[n]["alpha_disc"][k]),
                    "type": blisk.mode_type(float(rated[n]["alpha_disc"][k])),
                })
            rows.append({"nd": n, "modes": items})

        # 全部节径 × 全部阶次的整盘振型（带叶片），供报告与前端逐阶查看。
        # 复用 rated[n] 的特征解，不重复求解。
        shapes = {}
        for n in range(nd_max + 1):
            shapes[str(n)] = [blisk.modal_shape(n, rpm_rated, k, precomputed=rated[n])
                              for k in range(len(rated[n]["freqs"]))]

        metrics = {
            "modal_ms": t_modal,
            "unit_max_dev": unit["max_dev"],
            "orth_residual": health["residual"],
            "n_dof": int(blisk.build_sector(0)["nd"]),
        }

        result.update({
            "ok": True,
            "checklist": ps.checklist(),
            "issues": [i.to_dict() for i in issues],
            "inference": inference_notes,
            "geometry": geo.summary(),
            "material": {"key": ps.material_key, "E": mat.E / 1e9,
                         "rho": mat.rho, "nu": mat.nu, "damping": mat.damping},
            "blisk": {
                "nd_max": nd_max,
                "sector_angle": float(np.degrees(geo.sector_angle)),
                "rows": rows,
                "primary": primary,
                "note": "轮盘按轴对称实体建模，叶片为展开面内的板，叶根沿轮毂型线与盘面协调",
            },
            "blade_ref": blade_ref,
            "campbell": campbell,
            "resonance": res,
            "fsm": fsm,
            "shapes": shapes,
            "verification": {"unit": unit, "health": health, "verdict": verdict},
            "metrics": metrics,
            "rpm_rated": rpm_rated,
            "drawing": options.get("drawing") or None,
        })
        stages["report"].done("标准产物已生成")
        result["stages"] = [stages[k].to_dict() for k in order]
        return result

    except Exception as exc:  # 任何异常都必须显式暴露，不允许静默降级
        for k in order:
            if stages[k].status in ("pending", "running"):
                stages[k].done(f"中断：{exc}", "error")
        result["ok"] = False
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["traceback"] = traceback.format_exc()
        result["stages"] = [stages[k].to_dict() for k in order]
        return result


# --------------------------------------------------------------------------
# 后处理辅助
# --------------------------------------------------------------------------

def _excitation_orders(ps: ParamSet, blade_count: int, rpm_rated: float) -> list[dict]:
    """激励阶次 = 低阶 {1,2,3} ∪ 上下游静子叶片数。

    行波共振的激励来源：低阶 1/2/3（不平衡、不对中等，固定）与上下游静子
    叶片数（必须由用户按实际设计给出）。每个激励阶次 EO 的激励频率为
    f_exc = EO·N/60；其周向波数经叶片数差拍混叠到有效节径
      nd = EO mod B，若 nd > B//2 则 nd = B - nd（B = 转子叶片数）。
    """
    b = int(blade_count)
    half = b // 2
    eos = {1, 2, 3}
    for key in ("upstream_blades", "downstream_blades"):
        if ps.has(key):
            eos.add(int(ps.raw(key)))
    out = []
    for eo in sorted(eos):
        nd = eo % b
        if nd > half:
            nd = b - nd
        out.append({"eo": int(eo), "nd": int(nd), "f_exc": eo * rpm_rated / 60.0})
    return out


def _fsm_table(rated, rpm_rated, limit, nd_max, excitations):
    rows = []
    for ex in excitations:
        eo, nd, f_exc = ex["eo"], ex["nd"], ex["f_exc"]
        if nd > nd_max or nd not in rated:
            continue
        for k in range(len(rated[nd]["freqs"])):
            f = float(rated[nd]["freqs"][k])
            fsm = abs(f - f_exc) / f * 100.0 if f > 0 else 0.0
            rows.append({"nd": nd, "mode": k + 1, "eo": eo, "f": f, "f_exc": f_exc,
                         "fsm": fsm, "pass": fsm >= limit})
    rows.sort(key=lambda d: d["fsm"])
    worst = rows[0]["fsm"] if rows else None
    return {"rows": rows[:14], "worst": worst, "limit": limit,
            "n_danger": sum(1 for r in rows if not r["pass"])}


def _primary_disk_mode(rated, static, blisk):
    """整盘振动的主指标：**最低阶的轮盘主导模态**。

    口径分两级：
      1) 存在 α_d ≥ 0.7 的纯轮盘模态时，取其中频率最低的一阶——
         这是工程上最先可能与低阶激励相交的模态；
      2) 若不存在（例如强后弯使叶片质量增加、盘-叶耦合把 α_d 压到 0.3~0.7），
         退化为取 α_d 最大的一阶，避免「按 0.7 过滤」退化成随便取到某个叶片模态。
    归属始终按同一判据标注（可能为「盘-叶耦合」）。
    """
    cands = []
    for n, r in rated.items():
        for k in range(len(r["freqs"])):
            cands.append((float(r["alpha_disc"][k]), float(r["freqs"][k]), n, k))
    if not cands:
        r = rated[0]
        return {"nd": 0, "mode": 1, "f": float(r["freqs"][0]),
                "f_static": float(static[0]["freqs"][0]),
                "alpha": float(r["alpha_disc"][0]),
                "type": blisk.mode_type(float(r["alpha_disc"][0]))}

    disc = [c for c in cands if c[0] >= 0.7]
    if disc:
        a, f, n, k = min(disc, key=lambda c: c[1])      # 最低阶的纯轮盘模态
    else:
        a, f, n, k = min(cands, key=lambda c: (-c[0], c[1]))   # α 最大，同 α 取低频
    return {"nd": n, "mode": k + 1, "f": f,
            "f_static": float(static[n]["freqs"][k]),
            "alpha": a, "type": blisk.mode_type(a)}


def _campbell_payload(sweep, rpm_list, rpm_rated, excitations):
    curves = []
    for i, n in enumerate(sweep["ns"]):
        for k in range(sweep["freqs"].shape[2]):
            f = sweep["freqs"][i, :, k]
            if np.any(~np.isfinite(f)):
                continue
            curves.append({"nd": int(n), "mode": k + 1,
                           "f": f.tolist(),
                           "alpha": sweep["alpha"][i, :, k].tolist()})
    # 激励阶次线：低阶 1/2/3 与上下游静子叶片数（EO 经差拍混叠到有效节径）
    eo_lines = [{"eo": ex["eo"], "nd": ex["nd"],
                 "f": (ex["eo"] * rpm_list / 60.0).tolist()} for ex in excitations]
    return {"rpm": rpm_list.tolist(), "curves": curves, "eo_lines": eo_lines,
            "rpm_rated": rpm_rated}


def _blade_reference(ps, geo, mat, rpm_rated):
    """单叶片梁模型参考解：与《开发总结报告》的基准值对照。"""
    try:
        bg = BladeGeometry(
            blade_count=geo.blade_count,
            root_radius=geo.r_hub_out,
            tip_radius=geo.r_shroud_out,
            chord_root=geo.chord_root, chord_tip=geo.chord_tip,
            thick_root=geo.thick_root, thick_tip=geo.thick_tip)
        bm = BladeModel(bg, mat, n_elem=80)
        st = bm.solve(0.0, 4)
        rt = bm.solve(rpm_rated, 4)
        rows = [{"order": k + 1, "f_static": float(st["freqs"][k]),
                 "f_rated": float(rt["freqs"][k]),
                 "lift": float((rt["freqs"][k] / st["freqs"][k] - 1) * 100),
                 "type": bm.mode_type(st["modes"][:, k])}
                for k in range(len(st["freqs"]))]
        return {"rows": rows, "force_kN": bm.axial_force(rpm_rated) / 1e3,
                "stress_MPa": bm.root_stress(rpm_rated) / 1e6,
                "note": "单叶片等截面悬臂梁，用于与总结报告 632.01 Hz 基准对照"}
    except Exception as exc:
        return {"rows": [], "error": str(exc)}


def preset_example() -> dict:
    """报告第 5 章的算例。

    几何分两类：出口尺寸（叶根/叶尖半径、弦长、厚度）来自图纸；
    子午型线 6 项（进口半径、轴孔、轴向长度、盘厚）没有图纸值，
    按出口尺寸比例预填，置信度标「缺省」，界面上与图纸值区分显示。
    """
    ps = ParamSet()
    ps.apply_material("TC4")
    ps.set("blade_count", 14, "-", "图纸", "确定")
    ps.set("root_radius", 140.0, "mm", "图纸", "确定")
    ps.set("tip_radius", 255.0, "mm", "图纸", "确定")
    ps.set("chord_root", 50.0, "mm", "图纸", "确定")
    ps.set("chord_tip", 32.0, "mm", "图纸", "确定")
    ps.set("thick_root", 8.0, "mm", "图纸", "确定")
    ps.set("thick_tip", 2.5, "mm", "图纸", "确定")
    ps.set("beta2", 32.0, "°", "图纸", "确定",
           note="出口安装角（后弯角）β₂ = 32°，叶片按展开面建模，"
                "展开弦长 = 叶根子午弧长 / sin β₂")
    for key, val in meridional_defaults(140e-3, 255e-3).items():
        ps.set(key, val, "mm", DEFAULT_SOURCE, "缺省", note=meridional_note(key))
    ps.set("rpm_rated", 12000.0, "r/min", "任务描述", "确定")
    ps.set("upstream_blades", 16, "-", "图纸", "确定")
    ps.set("downstream_blades", 20, "-", "图纸", "确定")
    ps.set("aero_damping", 0.002, "-", "经验估算", "估计",
           note="缺气动阻尼数据，按经验区间取中值")
    ps.set("pressure_amp", 5.0, "kPa", "经验推理", "估计")
    ps.set("n_modes", 5, "-", "缺省", "确定")
    ps.set("fsm_limit", 5.0, "%", "缺省", "确定")
    return ps.to_payload()
