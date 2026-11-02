"""坎贝尔图与频率分离裕度（FSM）。

口径：

* **节径混叠**：整圈 N 个均布扇区，激励阶次 EO 只与 nd = EO mod N 的模态共振；
  当 nd > N/2 时按 N − nd 折叠（行波前/后向等价，见 `impeller-vibration`）。
* **转速依赖**：离心刚化使频率随转速上升，实测 f² 与 ω² 近似线性：
  `f² = f₀² + c·ω²`。用各转速点的模态频率做最小二乘拟合，再用它求
  EO 线与模态线的交点转速
  `ω_c = √( f₀² / ( (EO/2π)² − c ) )`（仅当分母 > 0 且为正根时有交点）。
* **FSM** = |f_激励 − f_n| / f_n × 100%，在额定转速下逐 (节径, 阶次, EO) 评定；
  阈值 `fsm_limit` 可配置（缺省 5%，见 `criteria.py`）。

**拟合的用途只是"求交点转速"，评定用实测额定转速频率**——这样不会因为拟合
把裕度算得偏乐观或偏保守。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np


def alias_nd(eo: int, n_blades: int) -> int:
    """激励阶次 → 有效节径（0 ≤ nd ≤ N/2）。"""
    n = int(n_blades)
    nd = int(eo) % n
    if nd > n // 2:
        nd = n - nd
    return int(nd)


def omega(rpm: float) -> float:
    return 2.0 * math.pi * float(rpm) / 60.0


@dataclass
class Branch:
    """一个模态族（固定节径与阶次）随转速的拟合结果。"""

    nd: int
    order: int
    f0: float                 # 拟合的静止频率 Hz（f² 截距开方）
    slope: float              # df²/dω²
    f_rated: float            # 额定转速实测频率 Hz
    points: dict = field(default_factory=dict)   # {rpm: f}
    resid: float = 0.0        # 拟合残差（相对 f_rated 的最大偏差）

    def freq(self, rpm: float) -> float:
        x = omega(rpm) ** 2
        v = self.f0 ** 2 + self.slope * x
        return math.sqrt(v) if v > 0 else 0.0


def make_branches(matrix: dict, rpm_rated: float) -> list:
    """把 `modes.mode_matrix` 的 {(nd,order):{rpm:f}} 拟合成分支列表。"""
    out = []
    for (nd, order), row in sorted(matrix.items()):
        pts = {float(k): float(v) for k, v in row.items() if v is not None and v > 0}
        if not pts:
            continue
        om2 = np.array([omega(r) ** 2 for r in pts])
        f2 = np.array([f ** 2 for f in pts.values()])
        if om2.size >= 2 and np.ptp(om2) > 0:
            A = np.vstack([np.ones_like(om2), om2]).T
            coef, *_ = np.linalg.lstsq(A, f2, rcond=None)
            c0, c1 = float(coef[0]), float(coef[1])
            f0 = math.sqrt(max(c0, 0.0))
            pred = np.sqrt(np.maximum(c0 + c1 * om2, 0.0))
            resid = float(np.max(np.abs(pred - np.sqrt(f2)) /
                                 np.maximum(np.sqrt(f2), 1e-9)))
        else:
            # 只有一个转速点：退化为常数频率
            r = next(iter(pts))
            f0 = math.sqrt(max(float(f2[0]), 0.0))
            c1 = 0.0
            resid = 0.0
        f_rated = pts.get(float(rpm_rated))
        if f_rated is None:
            f_rated = math.sqrt(max(f0 ** 2 + c1 * omega(rpm_rated) ** 2, 0.0))
        out.append(Branch(nd=nd, order=order, f0=f0, slope=c1,
                          f_rated=float(f_rated), points=pts, resid=resid))
    return out


def crossing_rpm(branch: Branch, eo: int):
    """EO 线与模态线的交点转速；无正交点返回 None。

    f(ω)² = f₀² + c·ω²，f_EO = EO·ω/(2π) ⇒ ω² = f₀² / ((EO/2π)² − c)。
    """
    k2 = (float(eo) / (2.0 * math.pi)) ** 2
    den = k2 - float(branch.slope)
    if den <= 0:
        return None
    x = branch.f0 ** 2 / den
    if x <= 0:
        return None
    return 30.0 * math.sqrt(x) / math.pi


def crossings(branches: list, excitations: list, n_blades: int,
              rpm_rated: float, band: tuple) -> list:
    """坎贝尔交点表 → 每行 {nd, order, f_n, eo, source, rpm, in_band}。"""
    lo, hi = float(band[0]), float(band[1])
    rows = []
    for b in branches:
        for ex in excitations:
            if alias_nd(ex["eo"], n_blades) != b.nd:
                continue
            rpm = crossing_rpm(b, ex["eo"])
            rows.append({
                "nd": b.nd, "order": b.order, "f_n": b.f_rated,
                "eo": int(ex["eo"]), "source": ex["source"],
                "rpm": rpm,
                "in_band": bool(rpm is not None and lo <= rpm <= hi),
                "band_lo": lo, "band_hi": hi,
            })
    rows.sort(key=lambda d: (d["rpm"] is None, d["rpm"] or 0.0))
    return rows


def fsm_table(branches: list, excitations: list, n_blades: int,
              rpm_rated: float, limit: float) -> dict:
    """额定转速下的频率分离裕度表。"""
    rows = []
    for b in branches:
        per = []
        for ex in excitations:
            if alias_nd(ex["eo"], n_blades) != b.nd:
                continue
            f_exc = float(ex["eo"]) * float(rpm_rated) / 60.0
            fsm = abs(f_exc - b.f_rated) / b.f_rated * 100.0 if b.f_rated > 0 else 0.0
            per.append({"eo": int(ex["eo"]), "source": ex["source"],
                        "f_exc": f_exc, "fsm": fsm})
        if not per:
            continue
        best = min(per, key=lambda d: d["fsm"])
        rows.append({
            "nd": b.nd, "order": b.order, "f_n": b.f_rated,
            "eo": best["eo"], "source": best["source"],
            "f_exc": best["f_exc"], "fsm": best["fsm"],
            "pass": bool(best["fsm"] >= float(limit)),
            "all": per,
        })
    rows.sort(key=lambda d: d["fsm"])
    worst = rows[0]["fsm"] if rows else None
    return {"rows": rows, "worst": worst, "limit": float(limit),
            "n_danger": sum(1 for r in rows if not r["pass"])}
