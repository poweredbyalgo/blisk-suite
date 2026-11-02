"""解析解（只用于校核 FE 链路，不用于出结论）。

参考文献口径：
  * 单轴拉伸：σ = F/A
  * 悬臂梁端部挠度：δ = FL³/(3EI)（忽略剪切，细长梁适用）
  * 悬臂梁一阶弯曲频率：f₁ = β₁²/(2πL²)·√(EI/ρA)，β₁ = 1.875104
  * 自由旋转薄环：环向应力 σθ = ρω²r²（膜态，径向应力忽略）
"""
from __future__ import annotations

import math


BETA1 = 1.875104068711961


def bar_stress(force: float, area: float) -> float:
    return float(force) / float(area)


def cantilever_tip(force: float, length: float, E: float, I: float) -> float:
    return float(force) * float(length) ** 3 / (3.0 * float(E) * float(I))


def cantilever_f1(E: float, I: float, rho: float, area: float, length: float) -> float:
    """悬臂梁一阶弯曲固有频率（Hz）。"""
    return BETA1 ** 2 / (2.0 * math.pi * float(length) ** 2) * math.sqrt(
        float(E) * float(I) / (float(rho) * float(area))
    )


def thin_ring_hoop(rho: float, omega: float, r: float) -> float:
    """自由旋转薄环的环向应力（Pa）。"""
    return float(rho) * float(omega) ** 2 * float(r) ** 2


def rel_err(got: float, expect: float) -> float:
    if expect == 0:
        return float("inf")
    return abs(float(got) - float(expect)) / abs(float(expect))


def rect_inertia(width: float, depth: float) -> float:
    """矩形截面绕中性轴惯性矩。"""
    return float(width) * float(depth) ** 3 / 12.0
