"""离心叶轮子午几何：轮毂/轮盖型线、叶根曲线、轮盘剖面与两套结构化网格。

与旧版（单叶片等半径悬臂梁）的本质区别：

  * 叶根不是等半径圆弧。叶根沿轮毂型线从进口布置到出口，半径由 r_hub_in
    连续变化到 r_hub_out，是一条空间曲线。
  * 轮盘是独立的轴对称构件，有伞形（0 节径）与各阶节径模态，参与振动，
    不再按刚性处理。
  * 叶片是子午面内的板（法向沿周向 θ），不是沿叶高的一维梁。

坐标系：r 为径向、z 为轴向、θ 为周向。单位一律 SI（m）。
"""
from __future__ import annotations

import math

import numpy as np

TWO_PI = 2.0 * math.pi


class ImpellerGeometry:
    """子午流道几何。

    轮毂型线 :  (r_hub_in, 0) -> (r_hub_out, axial_length)
    轮盖型线 :  (r_shroud_in, 0) -> (r_shroud_out, axial_length)

    两条型线共用同一 z(s)，因此叶片高度沿子午方向就是 r 向间距，
    由进口的 r_shroud_in - r_hub_in 增长到出口的 r_shroud_out - r_hub_out。
    s 方向半径按 s^0.7 增长（前段扩张快、后段趋缓），符合离心叶轮子午通道形态。
    """

    def __init__(self, blade_count: int,
                 r_bore: float, r_hub_in: float, r_hub_out: float,
                 r_shroud_in: float, r_shroud_out: float,
                 axial_length: float, thick_bore: float, thick_rim: float,
                 chord_root: float, chord_tip: float,
                 thick_root: float, thick_tip: float,
                 hub_exponent: float = 0.7, beta2: float = math.pi / 2):
        self.blade_count = int(blade_count)
        self.r_bore = float(r_bore)
        self.r_hub_in = float(r_hub_in)
        self.r_hub_out = float(r_hub_out)
        self.r_shroud_in = float(r_shroud_in)
        self.r_shroud_out = float(r_shroud_out)
        self.axial_length = float(axial_length)
        self.thick_bore = float(thick_bore)
        self.thick_rim = float(thick_rim)
        self.chord_root = float(chord_root)
        self.chord_tip = float(chord_tip)
        self.thick_root = float(thick_root)
        self.thick_tip = float(thick_tip)
        self.hub_exponent = float(hub_exponent)
        # 出口安装角 β₂（rad）：叶型中线在出口与切向的夹角。
        # 90° 即径向出口，此时展开面与子午投影重合；后弯叶片 β₂ < 90°，
        # 展开弦向长度按 1/sin β₂ 放大，叶片质量与面内刚度随之改变。
        self.beta2 = float(min(max(beta2, math.radians(1.0)), math.pi / 2))
        self._blade_nodes_dev = None

    # ---- 基本派生量 -------------------------------------------------
    @property
    def sector_angle(self) -> float:
        return TWO_PI / self.blade_count

    @property
    def span_inlet(self) -> float:
        return self.r_shroud_in - self.r_hub_in

    @property
    def span_outlet(self) -> float:
        return self.r_shroud_out - self.r_hub_out

    # ---- 出口安装角与展开面 -----------------------------------------
    @property
    def beta2_deg(self) -> float:
        return math.degrees(self.beta2)

    @property
    def dev_factor(self) -> float:
        """展开弦向 / 子午弧长 = 1/sin β₂（β₂ = 90° 时为 1）。"""
        return 1.0 / math.sin(self.beta2)

    def meridional_length(self, which: str = "hub", n: int = 2001) -> float:
        """型线弧长（子午面内）。轮毂弧长即叶根长度。"""
        s = np.linspace(0.0, 1.0, n)
        r, z = (self.hub(s) if which == "hub" else self.shroud(s))
        return float(np.sum(np.hypot(np.diff(r), np.diff(z))))

    @property
    def blade_developed_length(self) -> float:
        """叶片展开弦长 = 叶根子午弧长 / sin β₂（等角叶型近似）。"""
        return self.meridional_length("hub") * self.dev_factor

    @property
    def blade_wrap_angle(self) -> float:
        """叶片包角 θ = ∫ ds /(r·tan β₂)，rad。β₂ = 90° 时为 0（径向叶片不扭转）。"""
        s = np.linspace(0.0, 1.0, 2001)
        r, z = self.hub(s)
        ds = np.hypot(np.diff(r), np.diff(z))
        rm = 0.5 * (r[1:] + r[:-1])
        return float(np.sum(ds / (rm * math.tan(self.beta2))))

    def wrap_profile(self, s=None) -> np.ndarray:
        """沿叶根型线累积的包角 θ(s) = ∫ ds /(r_hub·tan β₂)，rad。

        与 blade_wrap_angle 同一积分式，只是保留逐站结果而非总和：
        作图时用它把叶片画成真实后弯的螺旋带（θ 随弦向递增），
        而不是一条径向直条。β₂ = 90° 时 tan → ∞，θ 恒为 0，叶片回到径向，
        与旧版图示一致。
        """
        if s is None:
            s = getattr(self, "blade_s", None)
            if s is None:
                return np.zeros(0)
        s = np.asarray(s, dtype=float)
        if s.size < 2:
            return np.zeros(s.size)
        r, z = self.hub(s)
        tan_b = math.tan(self.beta2)
        if abs(tan_b) < 1e-9:
            return np.zeros(s.size)
        # 积分变量是子午弧长，不是 s 本身：ds = |d(r,z)|，否则结果会差一个量级
        dl = np.hypot(np.diff(r), np.diff(z))
        rm = 0.5 * (r[1:] + r[:-1])
        return np.concatenate(([0.0], np.cumsum(dl / (np.maximum(rm, 1e-9) * tan_b))))

    def _developed_abscissa(self, s) -> np.ndarray:
        """沿轮毂型线的展开弦向坐标 x = (子午弧长)/sin β₂，用于叶片板网格。"""
        ss = np.linspace(0.0, 1.0, 4001)
        r, z = self.hub(ss)
        cum = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(r), np.diff(z)))])
        return np.interp(np.asarray(s, dtype=float), ss, cum) * self.dev_factor

    # ---- 型线 -------------------------------------------------------
    def _s_curve(self, s):
        s = np.clip(np.asarray(s, dtype=float), 0.0, 1.0)
        return s ** self.hub_exponent

    def hub(self, s):
        """轮毂型线点，返回 (r, z)。叶根就在这条线上。"""
        f = self._s_curve(s)
        r = self.r_hub_in + (self.r_hub_out - self.r_hub_in) * f
        z = self.axial_length * np.asarray(s, dtype=float)
        return r, z

    def shroud(self, s):
        """轮盖（叶尖）型线点，返回 (r, z)。"""
        f = self._s_curve(s)
        r = self.r_shroud_in + (self.r_shroud_out - self.r_shroud_in) * f
        z = self.axial_length * np.asarray(s, dtype=float)
        return r, z

    def blade_height(self, s):
        """叶片高度（轮盖半径 - 轮毂半径），沿子午方向变化。"""
        rh, _ = self.hub(s)
        rs, _ = self.shroud(s)
        return rs - rh

    def s_of_radius(self, r):
        """由轮毂半径反查子午参数 s（r_hub 单调增，可逆）。"""
        r = np.asarray(r, dtype=float)
        frac = (r - self.r_hub_in) / max(self.r_hub_out - self.r_hub_in, 1e-12)
        frac = np.clip(frac, 0.0, 1.0)
        return frac ** (1.0 / self.hub_exponent)

    # ---- 轮盘剖面 ---------------------------------------------------
    def disc_front_z(self, r):
        """轮盘前表面（即叶片安装面 / 轮毂面）的轴向坐标。"""
        r = np.asarray(r, dtype=float)
        z = np.zeros_like(r)
        mask = r > self.r_hub_in
        if np.any(mask):
            s = self.s_of_radius(r[mask])
            _, zz = self.hub(s)
            z[mask] = zz
        return z

    def disc_thick(self, r):
        """轮盘厚度分布：轴孔处最厚，外缘最薄。"""
        r = np.asarray(r, dtype=float)
        t = (self.r_hub_out - r) / max(self.r_hub_out - self.r_bore, 1e-12)
        t = np.clip(t, 0.0, 1.0) ** 0.85
        return self.thick_rim + (self.thick_bore - self.thick_rim) * t

    def disc_back_z(self, r):
        return self.disc_front_z(r) - self.disc_thick(r)

    # ---- 轮盘网格 ---------------------------------------------------
    def disc_mesh(self, n_r: int = 34, n_t: int = 6):
        """结构化四边形网格，参数 (a, b)：a 沿半径，b 由背面到前表面。

        返回 nodes (N,2) 按 [i*(n_t+1)+j] 排列，quads (M,4)。
        j = 0 在背面，j = n_t 在前表面（轮毂面）。
        """
        a = np.linspace(0.0, 1.0, n_r + 1)
        r = self.r_bore + (self.r_hub_out - self.r_bore) * a
        zf = self.disc_front_z(r)
        zb = self.disc_back_z(r)
        b = np.linspace(0.0, 1.0, n_t + 1)
        nodes = np.zeros(((n_r + 1) * (n_t + 1), 2))
        for i in range(n_r + 1):
            for j in range(n_t + 1):
                nodes[i * (n_t + 1) + j] = (r[i], zb[i] + (zf[i] - zb[i]) * b[j])
        quads = []
        for i in range(n_r):
            for j in range(n_t):
                n0 = i * (n_t + 1) + j
                quads.append([n0, n0 + (n_t + 1), n0 + (n_t + 1) + 1, n0 + 1])
        self.disc_nr, self.disc_nt = n_r, n_t
        self.disc_r = r
        return nodes, np.array(quads, dtype=int)

    def disc_front_node(self, i: int) -> int:
        """第 i 个半径站的前表面节点编号。"""
        return i * (self.disc_nt + 1) + self.disc_nt

    def blade_root_stations(self, n_r: int):
        """叶根所在的半径站索引（与轮盘前表面节点一一对应）。"""
        r = self.r_bore + (self.r_hub_out - self.r_bore) * np.linspace(0.0, 1.0, n_r + 1)
        idx = np.where(r >= self.r_hub_in - 1e-12)[0]
        return idx, r[idx]

    # ---- 叶片网格 ---------------------------------------------------
    def blade_mesh(self, root_r: np.ndarray, n_xi: int = 5):
        """子午面内的叶片板网格。

        根部一行落在轮毂型线上（与轮盘前表面节点重合），
        尖端一行落在轮盖型线上。s 参数由根部半径反查，保证与轮盘共节点。

        同时给出**展开面**坐标 nodes_dev = (x, ξ·b)：x 为沿轮毂型线的弧长
        除以 sin β₂，即叶片展开后的弦向长度；ξ·b 为叶高方向坐标。
        子午坐标 nodes 只用于显示与叶根共节点，单元矩阵一律在展开面上组装，
        否则叶片质量会按投影面积低估 1/sin β₂ 倍（β₂ = 90° 时两者重合）。
        """
        s = self.s_of_radius(root_r)
        rh, zh = self.hub(s)
        rs, zs = self.shroud(s)
        xi = np.linspace(0.0, 1.0, n_xi + 1)
        ns = len(s)
        nodes = np.zeros((ns * (n_xi + 1), 2))
        nodes_dev = np.zeros_like(nodes)
        x_dev = self._developed_abscissa(s)
        height = rs - rh
        for i in range(ns):
            for j in range(n_xi + 1):
                nodes[i * (n_xi + 1) + j] = (
                    rh[i] + (rs[i] - rh[i]) * xi[j],
                    zh[i] + (zs[i] - zh[i]) * xi[j],
                )
                nodes_dev[i * (n_xi + 1) + j] = (x_dev[i], xi[j] * height[i])
        quads = []
        for i in range(ns - 1):
            for j in range(n_xi):
                n0 = i * (n_xi + 1) + j
                quads.append([n0, n0 + (n_xi + 1), n0 + (n_xi + 1) + 1, n0 + 1])
        self.blade_ns, self.blade_nxi = ns, n_xi
        self.blade_s = s
        self.blade_x_dev = x_dev
        self._blade_nodes_dev = nodes_dev
        return nodes, np.array(quads, dtype=int)

    @property
    def blade_nodes_dev(self) -> np.ndarray | None:
        """最近一次 blade_mesh 生成的展开面节点坐标。"""
        return self._blade_nodes_dev


    def blade_thick(self, xi):
        """叶片厚度沿叶高（轮毂 -> 轮盖）线性变化。"""
        xi = np.asarray(xi, dtype=float)
        return self.thick_root + (self.thick_tip - self.thick_root) * xi

    # ---- 输出 -------------------------------------------------------
    def summary(self) -> dict:
        return {
            "blade_count": self.blade_count,
            "bore_radius": self.r_bore * 1e3,
            "hub_inlet_radius": self.r_hub_in * 1e3,
            "hub_outlet_radius": self.r_hub_out * 1e3,
            "shroud_inlet_radius": self.r_shroud_in * 1e3,
            "shroud_outlet_radius": self.r_shroud_out * 1e3,
            "axial_length": self.axial_length * 1e3,
            "span_inlet": self.span_inlet * 1e3,
            "span_outlet": self.span_outlet * 1e3,
            "root_radius_range": [self.r_hub_in * 1e3, self.r_hub_out * 1e3],
            "disc_thick_bore": self.thick_bore * 1e3,
            "disc_thick_rim": self.thick_rim * 1e3,
            "sector_angle": math.degrees(self.sector_angle),
            # 出口安装角与展开面：β₂ 决定叶片展开弦长、包角与叶片质量
            "beta2": self.beta2_deg,
            "dev_factor": self.dev_factor,
            "meridional_length": self.meridional_length("hub") * 1e3,
            "blade_developed_length": self.blade_developed_length * 1e3,
            "wrap_angle": math.degrees(self.blade_wrap_angle),
            "hub_profile": self._sample_profile(self.hub),
            "shroud_profile": self._sample_profile(self.shroud),
            "disc_profile": self._disc_profile(),
        }

    def _sample_profile(self, fn, n: int = 25):
        s = np.linspace(0.0, 1.0, n)
        r, z = fn(s)
        return {"r": (r * 1e3).tolist(), "z": (z * 1e3).tolist()}

    def _disc_profile(self, n: int = 41):
        r = np.linspace(self.r_bore, self.r_hub_out, n)
        zf = self.disc_front_z(r)
        zb = self.disc_back_z(r)
        return {"r": (r * 1e3).tolist(),
                "z_front": (zf * 1e3).tolist(),
                "z_back": (zb * 1e3).tolist()}
