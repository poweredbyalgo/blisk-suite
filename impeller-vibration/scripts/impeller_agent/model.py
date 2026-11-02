"""建模层与求解层：自编两节点四自由度梁单元、离心刚化几何刚度、广义特征值求解。

全部数值由确定性代码完成，不调用任何商业有限元软件或外部求解器。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

TWO_PI = 2.0 * math.pi

# numpy 2.0 起才把 trapz 改名为 trapezoid；为兼容 Win7 上的 numpy 1.24，
# 统一走 fallback（1.x 用 trapz，2.x 用 trapezoid）
_trapz = getattr(np, "trapezoid", None) or np.trapz


# --------------------------------------------------------------------------
# 截面与几何
# --------------------------------------------------------------------------

@dataclass
class BladeGeometry:
    blade_count: int
    root_radius: float      # m
    tip_radius: float       # m
    chord_root: float       # m
    chord_tip: float        # m
    thick_root: float       # m
    thick_tip: float        # m

    @property
    def span(self) -> float:
        return self.tip_radius - self.root_radius

    @property
    def sector_angle(self) -> float:
        return TWO_PI / self.blade_count

    def chord(self, x):
        return self.chord_root + (self.chord_tip - self.chord_root) * (x / self.span)

    def thick(self, x):
        return self.thick_root + (self.thick_tip - self.thick_root) * (x / self.span)

    def area(self, x):
        return self.chord(x) * self.thick(x)

    def inertia(self, x):
        return self.chord(x) * self.thick(x) ** 3 / 12.0


@dataclass
class MaterialProps:
    E: float
    rho: float
    nu: float = 0.3
    damping: float = 0.002


# --------------------------------------------------------------------------
# 单元矩阵
# --------------------------------------------------------------------------

def beam_stiffness(EI: float, l: float) -> np.ndarray:
    """两节点四自由度 Euler-Bernoulli 梁单元刚度阵。"""
    return EI / l ** 3 * np.array([
        [12.0, 6 * l, -12.0, 6 * l],
        [6 * l, 4 * l * l, -6 * l, 2 * l * l],
        [-12.0, -6 * l, 12.0, -6 * l],
        [6 * l, 2 * l * l, -6 * l, 4 * l * l],
    ])


def beam_mass(rhoA: float, l: float) -> np.ndarray:
    """一致质量阵。"""
    return rhoA * l / 420.0 * np.array([
        [156.0, 22 * l, 54.0, -13 * l],
        [22 * l, 4 * l * l, 13 * l, -3 * l * l],
        [54.0, 13 * l, 156.0, -22 * l],
        [-13 * l, -3 * l * l, -22 * l, 4 * l * l],
    ])


def beam_geometric(N: float, l: float) -> np.ndarray:
    """轴力 N（拉力为正）对应的几何刚度阵，拉力使频率抬升。"""
    return N / (30.0 * l) * np.array([
        [36.0, 3 * l, -36.0, 3 * l],
        [3 * l, 4 * l * l, -3 * l, -l * l],
        [-36.0, -3 * l, 36.0, -3 * l],
        [3 * l, -l * l, -3 * l, 4 * l * l],
    ])


# --------------------------------------------------------------------------
# 叶片模型
# --------------------------------------------------------------------------

class BladeModel:
    """单叶片旋转悬臂梁模型。

    组装一次后，刚度阵可写为 K(Ω) = K_e + Ω²·K_g，其中 K_g 为单位角速度平方
    对应的几何刚度阵。因此任意转速下的重分析只需一次矩阵线性组合与一次特征值求解，
    这也是全转速扫描能在数秒内完成的原因。
    """

    def __init__(self, geo: BladeGeometry, mat: MaterialProps, n_elem: int = 80):
        if n_elem < 4:
            raise ValueError("单元数过少，至少 4 个单元")
        self.geo = geo
        self.mat = mat
        self.n_elem = int(n_elem)
        self.le = geo.span / self.n_elem
        self.nodes = np.linspace(0.0, geo.span, self.n_elem + 1)
        self.ndof = 2 * (self.n_elem + 1)
        self._assemble()

    # ---- 离心轴力 ---------------------------------------------------
    def axial_force_unit(self, x: np.ndarray) -> np.ndarray:
        """单位 Ω² 下的离心轴力分布 N(x)/Ω² = ∫_x^L ρA(ζ)(R0+ζ)dζ。"""
        zeta = np.linspace(0.0, self.geo.span, 4001)
        f = self.mat.rho * self.geo.area(zeta) * (self.geo.root_radius + zeta)
        # 从叶尖向叶根累加
        dz = np.diff(zeta)
        seg = 0.5 * (f[1:] + f[:-1]) * dz          # 各区间积分贡献
        rev = np.cumsum(seg[::-1])[::-1]           # rev[i] = Σ_{j>=i} seg[j]
        cum = np.concatenate([rev, [0.0]])         # cum[i] = ∫_{zeta[i]}^{L} f
        return np.interp(x, zeta, cum)

    def axial_force(self, rpm: float) -> float:
        om = rpm * TWO_PI / 60.0
        return float(self.axial_force_unit(np.array([0.0]))[0] * om ** 2)

    def root_stress(self, rpm: float) -> float:
        return self.axial_force(rpm) / self.geo.area(0.0)

    # ---- 组装 -------------------------------------------------------
    def _assemble(self) -> None:
        nd = self.ndof
        Ke = np.zeros((nd, nd))
        M = np.zeros((nd, nd))
        Kg = np.zeros((nd, nd))
        xm = 0.5 * (self.nodes[:-1] + self.nodes[1:])
        nu = self.axial_force_unit(xm)          # 单位 Ω² 的轴力
        for e in range(self.n_elem):
            A = self.geo.area(xm[e])
            I = self.geo.inertia(xm[e])
            ke = beam_stiffness(self.mat.E * I, self.le)
            me = beam_mass(self.mat.rho * A, self.le)
            kge = beam_geometric(float(nu[e]), self.le)
            idx = [2 * e, 2 * e + 1, 2 * e + 2, 2 * e + 3]
            for a in range(4):
                for b in range(4):
                    Ke[idx[a], idx[b]] += ke[a, b]
                    M[idx[a], idx[b]] += me[a, b]
                    Kg[idx[a], idx[b]] += kge[a, b]
        self.Ke = Ke
        self.M = M
        self.Kg_unit = Kg
        self.fixed = np.array([0, 1])           # 叶根固支
        self.free = np.array([i for i in range(nd) if i not in self.fixed])
        self.M_free = M[np.ix_(self.free, self.free)]
        self.Lc = np.linalg.cholesky(self.M_free)
        self.Li = np.linalg.inv(self.Lc)

    def stiffness(self, rpm: float) -> np.ndarray:
        om = rpm * TWO_PI / 60.0
        return self.Ke + om ** 2 * self.Kg_unit

    # ---- 特征值 -----------------------------------------------------
    def solve(self, rpm: float, n_modes: int = 8) -> dict:
        """(K+Kg)φ = ω²Mφ，返回 M 归一化的频率与振型。"""
        K = self.stiffness(rpm)[np.ix_(self.free, self.free)]
        C = self.Li @ K @ self.Li.T
        C = 0.5 * (C + C.T)
        w2, y = np.linalg.eigh(C)
        order = np.argsort(w2)
        w2 = w2[order]
        y = y[:, order]
        keep = w2 > 0
        w2 = w2[keep]
        y = y[:, keep]
        n = min(n_modes, len(w2))
        w2 = w2[:n]
        y = y[:, :n]
        phi_free = self.Li.T @ y            # 回代：φ = Li^T y，满足 φᵀMφ = I
        phi = np.zeros((self.ndof, n))
        phi[self.free, :] = phi_free
        freqs = np.sqrt(w2) / TWO_PI
        return {
            "rpm": rpm,
            "freqs": freqs,
            "modes": phi,
            "omega": np.sqrt(w2),
            "residual": float(np.max(np.abs(phi.T @ self.M @ phi - np.eye(n)))),
            "bc_residual": float(np.max(np.abs(phi[self.fixed, :]))) if n else 0.0,
            "positive": bool(np.all(w2 > 0)),
        }

    def eigen_pairs(self, rpm: float, n_modes: int) -> tuple[np.ndarray, np.ndarray]:
        r = self.solve(rpm, n_modes)
        return r["omega"], r["modes"]

    # ---- 振型与应力 -------------------------------------------------
    def mode_shape(self, phi: np.ndarray, npts: int = 120) -> tuple[np.ndarray, np.ndarray]:
        """用 Hermite 插值还原沿叶高的位移曲线（法向位移）。"""
        x = np.linspace(0.0, self.geo.span, npts)
        v = np.zeros(npts)
        le = self.le
        for k, xi in enumerate(x):
            e = min(int(xi / le), self.n_elem - 1)
            eta = (xi - self.nodes[e]) / le
            v1, t1 = phi[2 * e], phi[2 * e + 1]
            v2, t2 = phi[2 * e + 2], phi[2 * e + 3]
            n1 = 1 - 3 * eta ** 2 + 2 * eta ** 3
            n2 = le * (eta - 2 * eta ** 2 + eta ** 3)
            n3 = 3 * eta ** 2 - 2 * eta ** 3
            n4 = le * (-eta ** 2 + eta ** 3)
            v[k] = n1 * v1 + n2 * t1 + n3 * v2 + n4 * t2
        return x, v

    def root_curvature(self, phi: np.ndarray) -> float:
        """叶根截面曲率 v''(0)，由首单元节点自由度解析给出。"""
        le = self.le
        v2, t2 = phi[2], phi[3]
        return (6.0 * v2 - 2.0 * le * t2) / le ** 2

    def mode_type(self, phi: np.ndarray) -> str:
        """按振型零交叉点数量粗判弯曲阶次。"""
        _, v = self.mode_shape(phi, 200)
        s = np.sign(v)
        s = s[s != 0]                       # 剔除叶根处的零值，避免伪交叉
        crossings = int(np.sum(np.abs(np.diff(s)) > 0)) if len(s) > 1 else 0
        return f"{crossings + 1} 阶弯曲"

    def effective_mass_ratio(self, phi: np.ndarray) -> float:
        """基础激励下该阶模态的有效质量占比（用于模态截断判据）。"""
        r = np.zeros(self.ndof)
        r[0::2] = 1.0
        gm = float(phi @ self.M @ r)
        total = float(r @ self.M @ r)
        return gm ** 2 / (float(phi @ self.M @ phi) * total)

    # ---- 谐响应 -----------------------------------------------------
    def harmonic_response(self, rpm: float, n_modes: int, zeta: float,
                          pressure: float, eo: int, nfreq: int = 240) -> dict:
        """模态叠加法谐响应。激励为沿叶高的分布压力 p·c(x)，求叶根动应力峰值。

        返回单位压力下的应力传递系数（MPa/kPa）与给定压力下的应力幅值。
        """
        omega, phi = self.eigen_pairs(rpm, n_modes)
        # 广义力 Q_k = ∫ p·c(x)·φ_k(x) dx
        xg = np.linspace(0.0, self.geo.span, 401)
        cg = self.geo.chord(xg)
        Q = np.zeros(len(omega))
        shapes = np.zeros((len(xg), len(omega)))
        for k in range(len(omega)):
            _, v = self.mode_shape(phi[:, k], len(xg))
            shapes[:, k] = v
            Q[k] = _trapz(pressure * cg * v, xg)
        curv = np.array([self.root_curvature(phi[:, k]) for k in range(len(omega))])
        w = omega
        f_lo = max(0.2 * w[0], 1.0)
        f_hi = 1.35 * w[min(2, len(w) - 1)]
        wgrid = np.linspace(f_lo, f_hi, nfreq)
        amp = np.zeros(nfreq)
        for i, wi in enumerate(wgrid):
            q = Q / (w ** 2 - wi ** 2 + 2j * zeta * w * wi)
            amp[i] = abs(np.sum(q * curv))
        stress_ratio = self.mat.E * self.geo.thick(0.0) / 2.0 * amp   # Pa
        peak = float(np.max(stress_ratio))
        peak_f = float(wgrid[int(np.argmax(stress_ratio))])
        return {
            "freq": wgrid,
            "stress": stress_ratio,
            "peak_stress": peak,
            "peak_freq": peak_f,
            "per_kpa": peak / max(pressure, 1e-9) * 1000.0 / 1e6,  # MPa per kPa
        }
