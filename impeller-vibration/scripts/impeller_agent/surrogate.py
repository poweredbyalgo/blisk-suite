"""代理映射通道：二次响应面拟合、留一交叉验证、凸包外推检测与回退判定。"""
from __future__ import annotations

import math
from itertools import product

import numpy as np

from .model import BladeGeometry, BladeModel, MaterialProps


def _basis(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    return np.column_stack([np.ones_like(x), x, y, x * x, y * y, x * y])


def _fit(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    return beta


def convex_hull(points: np.ndarray) -> np.ndarray:
    """Andrew monotone chain，返回逆时针凸包顶点。"""
    pts = sorted(map(tuple, points))
    if len(pts) < 3:
        return np.array(pts)

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return np.array(lower[:-1] + upper[:-1])


def in_hull(pt: tuple[float, float], hull: np.ndarray) -> bool:
    """凸多边形内部判定（含边界），叉积同号。"""
    n = len(hull)
    if n < 3:
        return False
    sign = 0
    for i in range(n):
        a, b = hull[i], hull[(i + 1) % n]
        c = (b[0] - a[0]) * (pt[1] - a[1]) - (b[1] - a[1]) * (pt[0] - a[0])
        if abs(c) < 1e-12:
            continue
        s = 1 if c > 0 else -1
        if sign == 0:
            sign = s
        elif s != sign:
            return False
    return True


class ResponseSurface:
    """二次响应面 f(x) = β0 + Σβi·xi + Σβii·xi² + β12·x1x2。"""

    def __init__(self, var_names: list[str], lo: list[float], hi: list[float]):
        self.var_names = var_names
        self.lo = np.array(lo, dtype=float)
        self.hi = np.array(hi, dtype=float)
        self.beta: np.ndarray | None = None
        self.samples: list[dict] = []
        self.hull: np.ndarray | None = None
        self.metrics: dict = {}

    # ---- 归一化 -----------------------------------------------------
    def norm(self, phys: np.ndarray) -> np.ndarray:
        return 2.0 * (np.asarray(phys, dtype=float) - self.lo) / (self.hi - self.lo) - 1.0

    def denorm(self, x: np.ndarray) -> np.ndarray:
        return (np.asarray(x, dtype=float) + 1.0) / 2.0 * (self.hi - self.lo) + self.lo

    # ---- 训练 -------------------------------------------------------
    def train(self, evaluator, n_level: int = 5) -> dict:
        levels = np.linspace(-1.0, 1.0, n_level)
        X_rows, y_rows, phys_rows = [], [], []
        for a, b in product(levels, levels):
            phys = self.denorm(np.array([a, b]))
            val = float(evaluator(*phys))
            X_rows.append([1.0, a, b, a * a, b * b, a * b])
            y_rows.append(val)
            phys_rows.append({"x": float(phys[0]), "y": float(phys[1]), "f": val})
        X = np.array(X_rows)
        y = np.array(y_rows)
        self.beta = _fit(X, y)
        self.samples = phys_rows
        self.hull = convex_hull(np.column_stack([
            np.array([s["x"] for s in phys_rows]),
            np.array([s["y"] for s in phys_rows]),
        ]))

        pred = X @ self.beta
        ss_res = float(np.sum((y - pred) ** 2))
        ss_tot = float(np.sum((y - np.mean(y)) ** 2))
        r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0

        # 留一交叉验证
        loo = np.zeros(len(y))
        for i in range(len(y)):
            mask = np.arange(len(y)) != i
            b = _fit(X[mask], y[mask])
            loo[i] = float(X[i] @ b)
        rel_in = np.abs(pred - y) / np.abs(y)
        rel_loo = np.abs(loo - y) / np.abs(y)

        self.metrics = {
            "r2": r2,
            "n_samples": len(y),
            "max_rel_in": float(np.max(rel_in) * 100),
            "max_rel_loo": float(np.max(rel_loo) * 100),
            "mean_rel_loo": float(np.mean(rel_loo) * 100),
            "overfit": bool(np.max(rel_loo) > 3 * max(np.max(rel_in), 1e-12)),
            "coef": self.beta.tolist(),
            "pass": bool(np.max(rel_loo) * 100 <= 0.1),
        }
        return self.metrics

    # ---- 预测 -------------------------------------------------------
    def predict(self, p1: float, p2: float) -> dict:
        x = self.norm(np.array([p1, p2]))
        if self.beta is None:
            raise RuntimeError("响应面尚未训练")
        val = float(np.array([1.0, x[0], x[1], x[0] ** 2, x[1] ** 2, x[0] * x[1]]) @ self.beta)
        inside = bool(self.hull is not None and in_hull((p1, p2), self.hull))
        return {"value": val, "in_domain": inside, "norm": x.tolist()}

    def grid(self, n: int = 31) -> dict:
        xs = np.linspace(self.lo[0], self.hi[0], n)
        ys = np.linspace(self.lo[1], self.hi[1], n)
        Z = np.zeros((n, n))
        for i, xv in enumerate(xs):
            for j, yv in enumerate(ys):
                Z[j, i] = self.predict(float(xv), float(yv))["value"]
        return {"x": xs.tolist(), "y": ys.tolist(), "z": Z.tolist(),
                "hull": self.hull.tolist() if self.hull is not None else []}


def build_surrogate(geo: BladeGeometry, mat: MaterialProps, rpm: float,
                    n_elem: int = 40, n_level: int = 5,
                    target: str = "f1") -> dict:
    """在（叶尖厚度, 叶根弦长）上构造全因子样本并拟合二次响应面。"""
    lo = [geo.thick_tip * 0.7, geo.chord_root * 0.7]
    hi = [geo.thick_tip * 1.3, geo.chord_root * 1.3]
    rs = ResponseSurface(["叶尖厚度", "叶根弦长"], lo, hi)

    def evaluator(tt: float, cr: float) -> float:
        g = BladeGeometry(geo.blade_count, geo.root_radius, geo.tip_radius,
                          cr, geo.chord_tip, geo.thick_root, tt)
        m = BladeModel(g, mat, n_elem)
        r = m.solve(rpm, 2)
        if target == "f1":
            return float(r["freqs"][0])
        return float(m.root_stress(rpm))

    metrics = rs.train(evaluator, n_level)
    base = evaluator(geo.thick_tip, geo.chord_root)
    grid = rs.grid(31)
    # 绘图统一用 mm
    grid["x"] = [v * 1e3 for v in grid["x"]]
    grid["y"] = [v * 1e3 for v in grid["y"]]
    grid["hull"] = [[p[0] * 1e3, p[1] * 1e3] for p in grid["hull"]]
    return {
        "vars": ["叶尖厚度 (mm)", "叶根弦长 (mm)"],
        "lo": [v * 1e3 for v in lo],
        "hi": [v * 1e3 for v in hi],
        "metrics": metrics,
        "base_value": base,
        "grid": grid,
        "samples": [{"x": s["x"] * 1e3, "y": s["y"] * 1e3, "f": s["f"]} for s in rs.samples],
        "_model": rs,
    }


def probe(rs: ResponseSurface, p1: float, p2: float, fallback_eval) -> dict:
    """代理映射调用入口：先做外推检测，超出凸包则回退到自建模型重算。"""
    pred = rs.predict(p1, p2)
    if pred["in_domain"]:
        return {"value": pred["value"], "channel": "代理映射", "fell_back": False,
                "note": "输入位于训练域内，直接采用响应面结果"}
    val = float(fallback_eval(p1, p2))
    return {"value": val, "surrogate_value": pred["value"], "channel": "自建模型",
            "fell_back": True,
            "note": "输入落在样本凸包之外，判定为外推，已回退到自建模型重算"}
