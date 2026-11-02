"""回归自检：整盘模型（轮盘轴对称实体 + 子午面叶片板）的固定算例复算。

用法：python -m impeller_agent.selftest

覆盖四类检查：
  1. 单元级解析解 —— 轮盘窄环悬臂、叶片板固支，网格加密须单调收敛到解析值
  2. 整盘数值健康度 —— 正交性 / 正定性 / 轴孔约束 / 离心刚化单调 / n=0 盘叶解耦
  3. 求解器一致性 —— Rayleigh–Ritz 加速解与全特征值解必须一致
  4. 基准对照 —— 单叶片梁参考解与《开发总结报告》基准值逐项比对
"""
from __future__ import annotations

import sys
import unicodedata

import numpy as np

from .agent import _fill_geometry, _infer_defaults, analyze, preset_example
from .geometry import ImpellerGeometry
from .blisk import BliskModel
from .model import MaterialProps
from .params import ParamSet
from . import verify


def _w(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def _pad(text: str, width: int, right: bool = False) -> str:
    gap = max(0, width - _w(text))
    return " " * gap + text if right else text + " " * gap


def _row(name: str, expect: str, got: str, ok: bool, note: str = ""):
    print(_pad(name, 34) + _pad(expect, 20, True) + _pad(got, 24, True)
          + "  " + ("通过" if ok else "不通过") + (f"  {note}" if note else ""))


def _build():
    ps = ParamSet.from_payload(preset_example())
    _fill_geometry(ps)
    _infer_defaults(ps)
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
    )
    mat = MaterialProps(E=ps.si("E"), rho=ps.si("rho"),
                        nu=ps.raw("nu"), damping=ps.raw("damping"))
    return ps, geo, mat


def _check_drawing() -> int:
    """工程图解析回归：图纸给的值必须一个不差，推导量必须落在合理区间。"""
    import os
    from .drawing import parse_pdf, to_payload

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # 开发期图纸在项目根（root 即项目根）；分发包内是 skill/scripts，
    # 示例图纸在 skill/assets，故再向上一级找。两者为同一份文件。
    cands = [os.path.join(root, "离心叶轮工程图1.pdf"),
             os.path.join(root, "assets", "sample_drawings", "YLT-260-01-00.pdf"),
             os.path.join(root, os.pardir, "assets", "sample_drawings",
                          "YLT-260-01-00.pdf")]
    cands = [os.path.normpath(p) for p in cands]
    pdf = next((p for p in cands if os.path.isfile(p)), None)
    if pdf is None:
        print("  未找到测试图纸（根目录或 assets/sample_drawings），跳过")
        return 0

    res = parse_pdf(pdf)
    if not res.get("ok"):
        _row("图纸解析", "ok", str(res.get("error"))[:24], False)
        return 1

    got = {p["key"]: p["value"] for p in res["params"]}
    # 参数表原值：D₂=260、b₂=18、D₁ₛ=150、D₁ₕ=70、L=130、Z₁=9、φ30H7
    expect = [
        ("出口叶尖半径", "tip_radius", 130.0),
        ("出口叶根半径 D₂/2−b₂", "root_radius", 112.0),
        ("进口轮盖半径", "shroud_inlet_radius", 75.0),
        ("进口轮毂半径", "hub_inlet_radius", 35.0),
        ("轴向长度", "axial_length", 130.0),
        ("主叶片数", "blade_count", 9.0),
        ("轴孔半径 φ30H7", "bore_radius", 15.0),
    ]
    fails = 0
    for name, key, val in expect:
        have = got.get(key)
        ok = have is not None and abs(have - val) < 1e-6
        fails += 0 if ok else 1
        _row(name, f"{val:g}", "—" if have is None else f"{have:g}", ok)

    # 推导量：弦长应大于轴向长度（型线是斜的），厚度应在 1~15 mm
    cr, tt = got.get("chord_root", 0), got.get("thick_tip", 0)
    ok = cr > 130.0 and 1.0 <= tt <= 3.0
    fails += 0 if ok else 1
    _row("弦长/厚度推导量级", "弦长>L，厚度 1~3",
         f"{cr:.1f} / {tt:.2f} mm", ok)

    # 应用后必须能直接进入求解（不缺材料参数）
    from .params import ParamSet
    payload = to_payload(res)
    payload["rpm_rated"] = {"value": 12000.0, "unit": "r/min", "source": "自检", "confidence": "确定"}
    ps = ParamSet.from_payload(payload)
    ok = all(ps.has(k) for k in ("E", "rho", "nu", "damping", "blade_count", "tip_radius"))
    fails += 0 if ok else 1
    _row("图纸参数可直接求解", "材料/几何齐全", "是" if ok else "缺项", ok)
    return fails



def main() -> int:
    fails = 0
    print("=" * 78)
    print("离心叶轮振动智能体 · 回归自检（整盘模型）")
    print("=" * 78)

    ps, geo, mat = _build()

    # ---------------- 1. 单元级 ----------------
    print("\n[1] 单元级解析解校核")
    print("-" * 78)
    unit = verify.disk_unit_level(mat)
    ok = unit["max_dev"] <= 5.0
    fails += 0 if ok else 1
    _row("轮盘窄环悬臂解析解", "≤ 5.00 %", f"{unit['max_dev']:.2f} %", ok, unit["case"])

    conv = []
    for n_xi in (2, 3, 4, 6, 8):
        bl = BliskModel(geo, mat, n_r=10, n_t=3, n_xi=n_xi)
        conv.append(float(bl.blade.solve_clamped(1)["freqs"][0]))
    mono = all(conv[i + 1] >= conv[i] - 1e-6 for i in range(len(conv) - 1))
    drift = abs(conv[-1] - conv[-2]) / conv[-1] * 100
    ok = mono and drift <= 2.0
    fails += 0 if ok else 1
    _row("叶片板固支收敛（n_xi 2→8）", "单调且末段 ≤ 2 %",
         f"{conv[0]:.1f} → {conv[-1]:.1f} Hz", ok, f"末段 {drift:.2f} %")

    # ---------------- 2. 数值健康度 ----------------
    print("\n[2] 整盘数值健康度")
    print("-" * 78)
    blisk = BliskModel(geo, mat, n_r=28, n_t=4, n_xi=4)
    health = verify.blisk_health(blisk, ps.si("rpm_rated"), 5)
    for c in health["checks"]:
        fails += 0 if c["pass"] else 1
        _row(c["item"], c["limit"], c["value"], c["pass"], c["detail"])

    # ---------------- 3. 求解器一致性 ----------------
    print("\n[3] 求解器一致性（Rayleigh–Ritz vs 全特征值）")
    print("-" * 78)
    devs = []
    for n in (0, 1, 3):
        full = blisk.solve(n, ps.si("rpm_rated"), 4)["freqs"]
        ritz = blisk.solve_ritz(n, ps.si("rpm_rated"), 4)["freqs"]
        devs.append(float(np.max(np.abs(ritz - full) / full)) * 100)
    dev = max(devs)
    ok = dev <= 0.05
    fails += 0 if ok else 1
    _row("加速解与全解最大偏差", "≤ 0.05 %", f"{dev:.4f} %", ok, "ND 0 / 1 / 3")

    # ---------------- 4. 基准对照 ----------------
    print("\n[4] 单叶片梁参考解 · 与总结报告基准值比对")
    print("-" * 78)
    r = analyze(preset_example())
    if not r.get("ok"):
        print("  分析失败：", r.get("error"))
        return 1
    ref = r["blade_ref"]
    base = [
        ("一阶频率（静止）", ref["rows"][0]["f_static"], 632.01, 0.005),
        ("二阶频率（静止）", ref["rows"][1]["f_static"], 2413.14, 0.005),
        ("三阶频率（静止）", ref["rows"][2]["f_static"], 5781.24, 0.005),
        ("四阶频率（静止）", ref["rows"][3]["f_static"], 10778.94, 0.005),
        ("离心拉力 / kN", ref["force_kN"], 33.12, 0.01),
        ("叶根应力 / MPa", ref["stress_MPa"], 82.80, 0.01),
    ]
    for name, got, expect, tol in base:
        rel = abs(got - expect) / abs(expect)
        ok = rel <= tol
        fails += 0 if ok else 1
        _row(name, f"{expect:.4g}", f"{got:.6g}", ok, f"偏差 {rel*100:.4f}%")

    # ---------------- 5. 整盘结果自洽 ----------------
    print("\n[5] 整盘结果自洽性")
    print("-" * 78)
    rows = r["blisk"]["rows"]
    freqs = [m["f_rated"] for row in rows for m in row["modes"]]
    ok = all(f > 0 for f in freqs) and all(
        row["modes"][i]["f_rated"] <= row["modes"][i + 1]["f_rated"]
        for row in rows for i in range(len(row["modes"]) - 1))
    fails += 0 if ok else 1
    _row("频率正定且逐节径升序", "全部 > 0 且升序", f"{len(freqs)} 个模态", ok)

    prim = r["blisk"]["primary"]
    # 计入出口安装角后叶片质量按展开面积计（/sin β₂），盘-叶耦合增强，
    # 轮盘参与比不再必然达到 0.7；主模态口径改为两级（与 agent._primary_disk_mode 一致）：
    #   1) 存在 α_d ≥ 0.7 的纯轮盘模态 → 取其中频率最低的一阶；
    #   2) 否则退化为取 α_d 最大的一阶。
    # 此处按同一规则独立复算一遍，校验编排层给出的主模态与规则自洽。
    cands = [(m["alpha"], m["f_rated"], row["nd"], m["order"])
             for row in rows for m in row["modes"]]
    disc = [c for c in cands if c[0] >= 0.7]
    a, f, n, k = (min(disc, key=lambda c: c[1]) if disc
                  else min(cands, key=lambda c: (-c[0], c[1])))
    rule = "α_d ≥ 70 % 中最低频" if disc else "α_d 最大（无纯轮盘模态）"
    ok = (prim["nd"] == n and prim["mode"] == k
          and abs(prim["f"] - f) < 1e-6 and prim["alpha"] >= 0.5)
    fails += 0 if ok else 1
    _row("主模态归属口径自洽", f"{rule}，且 α_d ≥ 50 %",
         f"ND {prim['nd']} 第 {prim['mode']} 阶 {prim['f']:.0f} Hz",
         ok, f"α = {prim['alpha']*100:.0f} %")

    # 叶片一阶随节径几乎不变（板的一阶弯曲对 ND 不敏感），这是正确的物理
    f1s = [row["modes"][0]["f_rated"] for row in rows]
    spread = (max(f1s) - min(f1s)) / min(f1s) * 100
    ok = spread <= 3.0
    fails += 0 if ok else 1
    _row("叶片一阶节径无关性", "0~8 节径离散 ≤ 3 %", f"{spread:.2f} %", ok,
         f"{min(f1s):.0f} ~ {max(f1s):.0f} Hz")

    # 离心刚化：额定转速下叶片一阶应高于静止
    lift = rows[0]["modes"][0]["lift"]
    ok = lift > 1.0
    fails += 0 if ok else 1
    _row("叶片离心刚化抬升", "> 1 %", f"{lift:.2f} %", ok)

    # 盘主导模态刚化量级应显著小于叶片（厚盘刚度大）
    disc_lift = prim["f"] / prim["f_static"] * 100 - 100
    ok = 0 <= disc_lift <= lift
    fails += 0 if ok else 1
    _row("轮盘刚化小于叶片", "0 ≤ 盘 ≤ 叶", f"{disc_lift:.2f} %", ok)

    # ---------------- 6. 工程图解析 ----------------
    print("\n[6] 工程图解析（PDF → 参数）")
    print("-" * 78)
    fails += _check_drawing()

    # ---------------- 汇总 ----------------
    v = r["verification"]
    print("\n" + "-" * 78)
    print(f"共振交点 {len(r['resonance'])} 个，最小分离裕度 {r['fsm']['worst']:.2f} %"
          f"（阈值 {r['fsm']['limit']} %，不足 {r['fsm']['n_danger']} 项）")
    print(f"整盘自由度 {r['metrics']['n_dof']}，模态求解 {r['metrics']['modal_ms']:.0f} ms")
    print(f"结论等级：{v['verdict']['grade']} —— {v['verdict']['verdict']}")
    print("=" * 78)
    print("自检结果：" + ("全部通过" if fails == 0 else f"{fails} 项未通过"))
    return 0 if fails == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
