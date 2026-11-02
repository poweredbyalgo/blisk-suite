#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P0 自检：把 fe_core 的每条链路固化成可复算的算例。

设计原则（与 impeller-vibration 一致）：
  * 每项都有独立的解析解或独立模型对照，"跑通了"不算通过；
  * 口径一律 SI，算例参数写死；改实现必须复算；
  * 任一环节异常只记一条"不通过"，不中断其余检查，便于定位坏在哪一环。

用法：
    python scripts/run_selftest.py               # 全部（约 1~3 分钟）
    python scripts/run_selftest.py --list        # 列出检查项
    python scripts/run_selftest.py --workdir D:\\tmp\\selftest
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import time
import unicodedata

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from fe_core import cyc, deck, mesh, results, runner, units, verify   # noqa: E402
from fe_core.geom import BarGeometry, SectorGeometry                  # noqa: E402

# --------------------------------------------------------------- 固定算例
E, NU, RHO = 200.0e9, 0.30, 7800.0          # 结构钢
BAR_L, BAR_W, BAR_D = 0.20, 0.010, 0.010    # 长方体 200×10×10 mm
LC_BAR = 0.004
F_TEN = 1000.0                              # 单轴拉伸合力 N（A=1e-4 → 10 MPa）
F_BEND = 5.0                                # 悬臂端部横向力 N
P_PRE = 500.0                               # 悬臂端部轴向预拉力 N
RPM = 12000.0

RING_IN, RING_OUT, RING_H, RING_N = 0.030, 0.060, 0.020, 12
LC_RING = 0.004

BAR_I = verify.rect_inertia(BAR_D, BAR_W)   # 绕 y 轴（x 向弯曲）：d·w³/12
BAR_A = BAR_W * BAR_D

CHECKS = [
    "1  单位换算（SI 唯一入口）",
    "2  gmsh 网格（C3D10 二阶四面体）",
    "3  ccx 可执行与版本",
    "4  单轴拉伸 σ = F/A",
    "5  悬臂梁端部挠度 FL³/(3EI)",
    "6  悬臂梁一阶频率 β₁²/(2πL²)√(EI/ρA)",
    "7  预载模态（*STEP,PERTURBATION 必须生效）",
    "8  周期对称节点配对（一一对应 + 残差）",
    "9  扇区周期解 vs 整环解（离心环向应力）",
    "10 周期对称节径分族（*SELECT CYCLIC SYMMETRY MODES）",
]


def _w(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def _pad(text: str, width: int, right: bool = False) -> str:
    gap = max(0, width - _w(text))
    return " " * gap + text if right else text + " " * gap


class Table:
    def __init__(self):
        self.fails = 0
        self.n = 0

    def row(self, name, expect, got, ok, note=""):
        self.n += 1
        self.fails += 0 if ok else 1
        print(_pad(name, 36) + _pad(expect, 22, True) + _pad(got, 26, True)
              + "  " + ("通过" if ok else "不通过") + (f"  {note}" if note else ""))

    def section(self, title):
        print("\n[%s]" % title)
        print("-" * 96)

    def fail(self, name, expect, exc):
        msg = "%s: %s" % (type(exc).__name__, str(exc)[:50])
        self.row(name, expect, "异常", False, msg)


def _run(work, name, msh, mat, require_dat=True, **kw):
    """组装并运行一个算例；返回 RunResult。"""
    out = os.path.join(work, name + ".inp")
    deck.write_job(out, msh.inp_path, mat, title=name, **kw)
    t0 = time.time()
    rr = runner.run(out, require_dat=require_dat)
    print("    · %-14s %5.1fs  %s" % (name, time.time() - t0,
                                    "ok" if rr.ok else "失败: " + rr.message))
    if not rr.ok:
        tail = ""
        if os.path.isfile(rr.log):
            with open(rr.log, "r", encoding="utf-8", errors="ignore") as fh:
                tail = fh.read()[-1200:]
        raise RuntimeError("算例 %s 未正常结束（%s）\n%s" % (name, rr.message, tail))
    return rr


def _hoop_stress(sig, pts):
    """全局分量 → 环向应力 σθθ（σxx sin²θ + σyy cos²θ − 2σxy sinθcosθ）。"""
    x, y = pts[:, 0], pts[:, 1]
    r2 = np.maximum(x * x + y * y, 1e-30)
    return (sig[:, 0] * y * y + sig[:, 1] * x * x - 2.0 * sig[:, 3] * x * y) / r2


def main() -> int:
    ap = argparse.ArgumentParser(description="blisk-fe-core P0 自检")
    ap.add_argument("--list", action="store_true", help="列出检查项后退出")
    ap.add_argument("--workdir", default=os.path.join(HERE, os.pardir, "_selftest"),
                    help="算例输出目录（默认 skill 目录下 _selftest）")
    args = ap.parse_args()

    if args.list:
        for c in CHECKS:
            print(c)
        return 0

    work = os.path.abspath(args.workdir)
    os.makedirs(work, exist_ok=True)
    T = Table()
    t_all = time.time()

    print("=" * 96)
    print("blisk-fe-core · P0 自检（单位 / 网格 / CalculiX / 解析解 / 周期对称 / 预应力模态）")
    print("=" * 96)
    print("工作目录：%s" % work)

    mat = deck.Material(E, NU, RHO)

    # ---------------- 1 单位 ----------------
    T.section("1 单位换算（SI 唯一入口）")
    try:
        w2 = units.rpm_to_omega2(12000.0)
        w2_ref = (12000.0 * 2.0 * math.pi / 60.0) ** 2
        ok1 = verify.rel_err(w2, w2_ref) < 1e-12
        T.row("r/min → ω²（12000 r/min）", "%.6e" % w2_ref, "%.6e" % w2, ok1)
        pairs = [("MPa", 1e6), ("mm", 1e-3), ("kN", 1e3), ("g/cm3", 1e3)]
        bad = [u for u, k in pairs if abs(units.to_si(1.0, u) - k) / k > 1e-12]
        T.row("MPa/mm/kN/g·cm⁻³ 换算", "全部 ×系数", "无偏差" if not bad else str(bad), not bad)
        try:
            units.to_si(1.0, "kgf")
            unknown_ok = False
        except ValueError:
            unknown_ok = True
        T.row("未知单位必须报错", "ValueError", "已报错" if unknown_ok else "静默通过", unknown_ok)
    except Exception as exc:
        T.fail("单位换算", "全部正确", exc)

    # ---------------- 2 网格 ----------------
    T.section("2 gmsh 网格（C3D10 二阶四面体）")
    bar = BarGeometry(length=BAR_L, width=BAR_W, depth=BAR_D)
    mbar = None
    try:
        mbar = mesh.build_bar(bar, lc=LC_BAR, workdir=os.path.join(work, "bar"))
        with open(mbar.inp_path, "r", encoding="utf-8", errors="ignore") as fh:
            txt = fh.read().upper()
        n_c3d10 = txt.count("TYPE=C3D10")
        T.row("单元类型 C3D10", "1 个单元块", "%d 个块" % n_c3d10, n_c3d10 == 1)
        T.row("单元/节点数", "> 0", "%d / %d" % (mbar.n_elem, mbar.n_node), mbar.n_elem > 0)
        span = mbar.coords.max(axis=0) - mbar.coords.min(axis=0)
        ok_span = np.allclose(span, [BAR_W, BAR_D, BAR_L], atol=LC_BAR)
        T.row("包围盒（0.01×0.01×0.20 m）", "%.3f×%.3f×%.3f"
              % (BAR_W, BAR_D, BAR_L), "%.3f×%.3f×%.3f" % tuple(span), ok_span)
    except Exception as exc:
        T.fail("gmsh 建网格", "C3D10 网格", exc)

    # ---------------- 3 ccx ----------------
    T.section("3 ccx 可执行与版本")
    try:
        exe, bindir = runner.find_ccx()
        ver = runner.ccx_version(exe, bindir)
        T.row("ccx 路径", "存在的可执行", os.path.basename(exe), os.path.isfile(exe))
        T.row("ccx 版本", "2.23", ver or "未取到", ver.startswith("2.2"))
    except Exception as exc:
        T.fail("ccx 可执行", "可找到且能启动", exc)

    if mbar is None:
        print("\n网格未建立，后续 ccx 算例无法进行。")
        print("自检结果：%d 项，%d 项不通过" % (T.n, T.fails))
        return 2

    z = mbar.coords[:, 2]
    fix = mbar.tags[np.abs(z) < 1e-12]
    tip = mbar.tags[np.abs(z - BAR_L) < 1e-12]
    sets_bar = {"NFIX": fix, "NTIP": tip}

    # ---------------- 4 单轴拉伸 ----------------
    T.section("4 单轴拉伸 σ = F/A")
    try:
        st = deck.StaticCase(
            fix=[("NFIX", 1, 3)],
            cload=[deck.Cload("NTIP", 3, F_TEN / max(1, tip.size))],
            node_file=("U",), el_file=("S",),
        )
        rr = _run(os.path.join(work, "bar"), "bar_tension", mbar, mat,
                  sets=sets_bar, static=st, require_dat=False)
        frd = results.read_frd(rr.frd)
        nid, pts, sig, _ = results.frd_stress(frd)
        band = (pts[:, 2] > 0.05) & (pts[:, 2] < 0.15)
        szz = float(sig[band, 2].mean())
        want = verify.bar_stress(F_TEN, BAR_A)
        err = verify.rel_err(szz, want) * 100
        T.row("中段平均 σzz", "%.3f MPa" % (want / 1e6), "%.3f MPa" % (szz / 1e6),
              err <= 1.0, "偏差 %.3f%%" % err)
        sig_max = float(np.abs(sig[band, 3:6]).max())
        T.row("中段剪应力（应≈0）", "< 1%% σz", "%.4f MPa" % (sig_max / 1e6),
              sig_max < 0.01 * want)
    except Exception as exc:
        T.fail("单轴拉伸", "σ = F/A", exc)

    # ---------------- 5 悬臂梁挠度 ----------------
    T.section("5 悬臂梁端部挠度 FL³/(3EI)")
    try:
        st = deck.StaticCase(
            fix=[("NFIX", 1, 3)],
            cload=[deck.Cload("NTIP", 1, F_BEND / max(1, tip.size))],
            node_file=("U",), el_file=("S",),
        )
        rr = _run(os.path.join(work, "bar"), "bar_cantilever", mbar, mat,
                  sets=sets_bar, static=st, require_dat=False)
        frd = results.read_frd(rr.frd)
        nid, pts, u, mag = results.frd_displacements(frd)
        tipmask = np.abs(pts[:, 2] - BAR_L) < 1e-12
        got = float(np.abs(u[tipmask, 0]).mean())
        want = verify.cantilever_tip(F_BEND, BAR_L, E, BAR_I)
        err = verify.rel_err(got, want) * 100
        T.row("端部平均 ux", "%.4e m" % want, "%.4e m" % got, err <= 5.0,
              "偏差 %.2f%%" % err)
    except Exception as exc:
        T.fail("悬臂梁挠度", "FL³/(3EI)", exc)

    # ---------------- 6 一阶频率 ----------------
    T.section("6 悬臂梁一阶频率 β₁²/(2πL²)√(EI/ρA)")
    f0 = None
    try:
        mc = deck.ModalCase(n_modes=4, node_file=("U",))
        rr = _run(os.path.join(work, "bar"), "bar_modal", mbar, mat,
                  sets=sets_bar, static=deck.StaticCase(fix=[("NFIX", 1, 3)]), modal=mc)
        eig = results.parse_eigen(rr.dat)
        f0 = eig[0].freq_hz
        want = verify.cantilever_f1(E, BAR_I, RHO, BAR_A, BAR_L)
        err = verify.rel_err(f0, want) * 100
        T.row("一阶弯曲频率", "%.2f Hz" % want, "%.2f Hz" % f0, err <= 5.0,
              "偏差 %.2f%%（%d 阶）" % (err, len(eig)))
    except Exception as exc:
        T.fail("一阶频率", "解析解", exc)

    # ---------------- 7 预载模态 ----------------
    T.section("7 预载模态（*STEP,PERTURBATION 必须生效）")
    try:
        pcr = math.pi ** 2 * E * BAR_I / (4.0 * BAR_L ** 2)     # 悬臂端部临界力
        st = deck.StaticCase(fix=[("NFIX", 1, 3)],
                             cload=[deck.Cload("NTIP", 3, P_PRE / max(1, tip.size))])
        rr = _run(os.path.join(work, "bar"), "bar_preload", mbar, mat,
                  sets=sets_bar, static=st, modal=deck.ModalCase(n_modes=4))
        f1 = results.parse_eigen(rr.dat)[0].freq_hz
        pred = f0 * math.sqrt(1.0 + P_PRE / pcr)
        rise = (f1 / f0 - 1.0) * 100
        err = verify.rel_err(f1, pred) * 100
        T.row("预拉后一阶频率", "%.2f Hz" % pred, "%.2f Hz" % f1,
              err <= 8.0 and rise > 1.0, "抬升 %.2f%%，与解析偏差 %.2f%%" % (rise, err))
    except Exception as exc:
        T.fail("预载模态", "PERTURBATION 生效", exc)

    # ---------------- 8 周期配对 ----------------
    T.section("8 周期对称节点配对（一一对应 + 残差）")
    geo = SectorGeometry(r_in=RING_IN, r_out=RING_OUT, height=RING_H, n_sectors=RING_N)
    msec = None
    pair = None
    try:
        msec = mesh.build_sector_ring(geo, lc=LC_RING, workdir=os.path.join(work, "sector"))
        pair = cyc.pair_nodes(msec, geo.angle)
        T.row("左右切割面节点数", "左右相等", "%d / %d" % (pair.n_left, pair.n_right),
              pair.n_left == pair.n_right)
        T.row("配对率", "100.000%", "%.3f%%" % (pair.rate * 100), pair.ok)
        scale = max(RING_OUT, RING_H)
        tol = 1e-9 * scale
        T.row("最大配对残差", "< %.1e m" % tol, "%.2e m" % pair.max_resid,
              pair.max_resid <= tol)
    except Exception as exc:
        T.fail("周期配对", "100% 一一对应", exc)

    # ---------------- 9 扇区 vs 整环 ----------------
    T.section("9 扇区周期解 vs 整环解（离心环向应力）")
    hole_sec = None
    cyc_sec = None
    if msec is not None and pair is not None:
        r_sec = np.hypot(msec.coords[:, 0], msec.coords[:, 1])
        bore = msec.tags[r_sec < RING_IN + 1e-9]
        # 手册 7.133：从属面（slave=left）上的节点不能再出现在别的 SPC 里，
        # 否则报 "DOF on the dependent side of a MPC and a SPC"。故孔面约束
        # 要剔掉左切割面上的节点（它们由周期 MPC 控制）。
        hole_sec = bore[~np.isin(bore, pair.left_tags)]
        cyc_sec = deck.Cyclic(n=RING_N, pos_tol=1e-4)
    try:
        st = deck.StaticCase(fix=[("NHOLE", 1, 3)],
                             centrif=(units.rpm_to_omega2(RPM),
                                      (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)))
        sets_s = {"NLEFT": pair.left_tags, "NRIGHT": pair.right_tags, "NHOLE": hole_sec}
        rr_s = _run(os.path.join(work, "sector"), "sector_centrif", msec, mat,
                    sets=sets_s, static=st, cyclic=cyc_sec, require_dat=False)

        mring = mesh.build_full_ring(geo, lc=LC_RING, workdir=os.path.join(work, "ring"))
        r_ring = np.hypot(mring.coords[:, 0], mring.coords[:, 1])
        hole_ring = mring.tags[r_ring < RING_IN + 1e-9]
        rr_f = _run(os.path.join(work, "ring"), "ring_centrif", mring, mat,
                    sets={"NHOLE": hole_ring}, static=st, require_dat=False)

        def _win(rr):
            frd = results.read_frd(rr.frd)
            nid, pts, sig, _ = results.frd_stress(frd)
            s = _hoop_stress(sig, pts)
            r = np.hypot(pts[:, 0], pts[:, 1])
            th = np.degrees(np.arctan2(pts[:, 1], pts[:, 0]))
            m = (r > 0.031) & (r < 0.059) & (th > 8.0) & (th < 28.0)
            return float(s[m].mean()), float(s[m].max()), int(m.sum())

        a, b, na = _win(rr_s)
        c, d, nc = _win(rr_f)
        e1 = verify.rel_err(a, c) * 100
        e2 = verify.rel_err(b, d) * 100
        T.row("窗内平均 σθ", "%.2f MPa（整环）" % (c / 1e6), "%.2f MPa（扇区）" % (a / 1e6),
              e1 <= 3.0, "偏差 %.2f%%，节点 %d / %d" % (e1, na, nc))
        T.row("窗内最大 σθ", "%.2f MPa（整环）" % (d / 1e6), "%.2f MPa（扇区）" % (b / 1e6),
              e2 <= 3.0, "偏差 %.2f%%" % e2)
        r_ref = 0.5 * (RING_IN + RING_OUT)
        s_ref = verify.thin_ring_hoop(RHO, units.rpm_to_omega(RPM), r_ref)
        T.row("离心载荷生效（σθ 非零）", "0 < σθ ≤ %.1f MPa" % (s_ref / 1e6),
              "%.2f MPa" % (a / 1e6), 0.0 < a <= 1.1 * s_ref,
              "孔面全固定会大幅降低环向应力，故远低于自由薄环 ρω²r²")
    except Exception as exc:
        T.fail("扇区 vs 整环", "两解一致", exc)

    # ---------------- 10 周期节径分族 ----------------
    # 说明：本算例是 r 30→60 mm、厚 20 mm 的厚环，额定转速下 σθ 只有 6 MPa
    # （σθ/E ≈ 3e-5），离心刚化在频率上低于 1e-4，**测不出来也不该测出来**。
    # 预应力模态是否真的吃上预载由第 7 项（悬臂预拉 → 解析 √(1+P/Pcr)）证明。
    # 这一项只验证周期对称模态的节径分族：若 *SELECT CYCLIC SYMMETRY MODES
    # 写错或被忽略，ND0 与 ND1 会得到完全相同的频率谱。
    T.section("10 周期对称节径分族（*SELECT CYCLIC SYMMETRY MODES）")
    try:
        sets_s = {"NLEFT": pair.left_tags, "NRIGHT": pair.right_tags, "NHOLE": hole_sec}
        f_nd = {}
        for nd in (0, 1):
            rr = _run(os.path.join(work, "sector"), "sector_nd%d" % nd, msec, mat,
                      sets=sets_s,
                      modal=deck.ModalCase(n_modes=6, nd=(nd, nd),
                                           fix=[("NHOLE", 1, 3)]),
                      cyclic=cyc_sec)
            f_nd[nd] = [m.freq_hz for m in results.parse_eigen(rr.dat)]
            nds = {m.nd for m in results.parse_eigen(rr.dat)}
            if nds != {nd}:
                raise RuntimeError("ND=%d 的 .dat 节径列为 %s（期望 {%d}）"
                                   % (nd, sorted(x for x in nds if x is not None), nd))
        n0, n1 = f_nd[0], f_nd[1]
        if not n0 or not n1:
            raise RuntimeError("ND 模态结果为空（ND0=%d, ND1=%d）" % (len(n0), len(n1)))
        T.row("ND0 / ND1 模态数", "均 > 0", "%d / %d" % (len(n0), len(n1)),
              len(n0) > 0 and len(n1) > 0)
        d = verify.rel_err(n0[0], n1[0]) * 100
        T.row("ND0 与 ND1 首阶不同", "相对差 > 1%",
              "%.1f vs %.1f Hz" % (n0[0], n1[0]), d > 1.0, "差 %.1f%%" % d)
        T.row("节径选择后频率正定", "全部 > 0", "%.1f ~ %.1f Hz" % (n0[0], n1[0]),
              all(f > 0 for f in n0 + n1))
        print("    · 注：厚环离心刚化 < 1e-4，故意不做频率抬升判定（见上方说明）")
    except Exception as exc:
        T.fail("节径分族", "ND0 ≠ ND1", exc)

    # ---------------- 汇总 ----------------
    print("\n" + "=" * 96)
    print("自检结果：%d 项，%d 项不通过（用时 %.1f s）" % (T.n, T.fails, time.time() - t_all))
    print("=" * 96)
    if T.fails == 0:
        print("全部通过：几何 → 网格 → ccx → .dat/.frd → 周期对称 → 预应力模态 链路可用。")
        return 0
    print("存在不通过项，请按上方提示逐项排查后再上层建模。")
    return 2


if __name__ == "__main__":
    sys.exit(main())
