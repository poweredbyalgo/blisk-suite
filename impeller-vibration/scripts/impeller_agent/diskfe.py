"""轮盘轴对称实体单元（傅里叶节径展开）。

这是整盘振动的主体。轮盘是轴对称体，任一节径 ND=n 的模态可用周向傅里叶展开：

    u_r(r,z,θ) = U(r,z)·cos(nθ)
    u_θ(r,z,θ) = V(r,z)·sin(nθ)
    u_z(r,z,θ) = W(r,z)·cos(nθ)

代入应变定义，应变分成两组：
  cos 组 (ε_r, ε_θ, ε_z, γ_rz) 依赖 (U, W)，另含 (U+nV)/r 的耦合项
  sin 组 (γ_rθ, γ_zθ)          依赖 (V, W)，另含 -nU/r、-nW/r 耦合项

因此每个 n 对应一个独立的三自由度 (U,V,W) 特征值问题。n=0 时 V 不参与
（sin0=0），退化为纯轴对称问题。

离心刚化：转速产生环向/径向初应力，几何刚度
    K_g = ∫[σ_r(U_,r²+V_,r²+W_,r²) + (n²/r²)σ_θ(U²+V²+W²) + σ_z(...)] r dr dz
初应力由离心体力 ρΩ²r 的静力解给出，与 Ω² 成正比，故任意转速只需一次线性组合。
"""
from __future__ import annotations

import numpy as np

G2 = 0.25
GP = 1.0 / np.sqrt(3.0)


def _shape(xi, eta):
    """4 节点双线性形函数及其对 (xi, eta) 的导数。"""
    N = 0.25 * np.array([(1 - xi) * (1 - eta), (1 + xi) * (1 - eta),
                         (1 + xi) * (1 + eta), (1 - xi) * (1 + eta)])
    dN_dxi = 0.25 * np.array([-(1 - eta), (1 - eta), (1 + eta), -(1 + eta)])
    dN_deta = 0.25 * np.array([-(1 - xi), -(1 + xi), (1 + xi), (1 - xi)])
    return N, dN_dxi, dN_deta


class DiskModel:
    """轴对称轮盘模型。按节径 n 组装，可按转速线性组合刚度。"""

    def __init__(self, geom, mat, n_r: int = 34, n_t: int = 6):
        self.geom = geom
        self.mat = mat
        self.nodes, self.quads = geom.disc_mesh(n_r, n_t)
        self.n_node = len(self.nodes)
        self.n_dof = 3 * self.n_node
        self.n_r, self.n_t = n_r, n_t

        lam = mat.E * mat.nu / ((1 + mat.nu) * (1 - 2 * mat.nu))
        G = mat.E / (2 * (1 + mat.nu))
        self.D_cos = np.array([
            [2 * G + lam, lam, lam, 0.0],
            [lam, 2 * G + lam, lam, 0.0],
            [lam, lam, 2 * G + lam, 0.0],
            [0.0, 0.0, 0.0, G],
        ])
        self.G = G

        self._cache: dict[int, tuple] = {}
        self._km_cache: dict[int, tuple] = {}
        self._stress_unit = None       # 单位 Ω² 的单元初应力

    # ---- 单元几何 ---------------------------------------------------
    def _elem_geom(self, e, xi, eta):
        idx = self.quads[e]
        xy = self.nodes[idx]
        N, dN_dxi, dN_deta = _shape(xi, eta)
        J = np.array([
            [dN_dxi @ xy[:, 0], dN_dxi @ xy[:, 1]],
            [dN_deta @ xy[:, 0], dN_deta @ xy[:, 1]],
        ])
        detJ = J[0, 0] * J[1, 1] - J[0, 1] * J[1, 0]
        inv = np.linalg.inv(J)
        dN_dr = inv[0, 0] * dN_dxi + inv[0, 1] * dN_deta
        dN_dz = inv[1, 0] * dN_dxi + inv[1, 1] * dN_deta
        r = N @ xy[:, 0]
        return N, dN_dr, dN_dz, r, detJ

    def _B_matrices(self, n: int, N, dN_dr, dN_dz, r):
        """返回 cos 组 (4x12) 与 sin 组 (2x12) 应变矩阵。"""
        Bc = np.zeros((4, 12))
        Bs = np.zeros((2, 12))
        for a in range(4):
            iu, iv, iw = 3 * a, 3 * a + 1, 3 * a + 2
            Bc[0, iu] = dN_dr[a]
            Bc[1, iu] = N[a] / r
            Bc[1, iv] = n * N[a] / r
            Bc[2, iw] = dN_dz[a]
            Bc[3, iu] = dN_dz[a]
            Bc[3, iw] = dN_dr[a]
            Bs[0, iu] = -n * N[a] / r
            Bs[0, iv] = dN_dr[a] - N[a] / r
            Bs[1, iv] = dN_dz[a]
            Bs[1, iw] = -n * N[a] / r
        return Bc, Bs

    # ---- 组装 -------------------------------------------------------
    def assemble_km(self, n: int):
        """只组装弹性刚度与质量（不依赖离心应力，避免递归）。"""
        if n in self._km_cache:
            return self._km_cache[n]
        K = np.zeros((self.n_dof, self.n_dof))
        M = np.zeros((self.n_dof, self.n_dof))
        rho = self.mat.rho
        gauss = [(-GP, -GP), (GP, -GP), (GP, GP), (-GP, GP)]

        for e in range(len(self.quads)):
            idx = self.quads[e]
            dofs = np.empty(12, dtype=int)
            for a in range(4):
                dofs[3 * a:3 * a + 3] = [3 * idx[a], 3 * idx[a] + 1, 3 * idx[a] + 2]

            Ke = np.zeros((12, 12))
            Me = np.zeros((12, 12))
            for xi, eta in gauss:
                N, dN_dr, dN_dz, r, detJ = self._elem_geom(e, xi, eta)
                Bc, Bs = self._B_matrices(n, N, dN_dr, dN_dz, r)
                w = detJ * r
                Ke += (Bc.T @ self.D_cos @ Bc + Bs.T @ (self.G * Bs)) * w
                Nm = np.zeros((3, 12))
                for a in range(4):
                    for c in range(3):
                        Nm[c, 3 * a + c] = N[a]
                Me += rho * (Nm.T @ Nm) * w

            K[np.ix_(dofs, dofs)] += Ke
            M[np.ix_(dofs, dofs)] += Me

        if n == 0:
            # n=0 时 u_θ = V·sin(0) = 0，V 自由度无物理意义，删去
            keep = np.array([i for i in range(self.n_dof) if i % 3 != 1])
            K = K[np.ix_(keep, keep)]
            M = M[np.ix_(keep, keep)]
        else:
            keep = np.arange(self.n_dof)
        out = (K, M, keep)
        self._km_cache[n] = out
        return out

    def assemble(self, n: int):
        """组装刚度、质量、单位离心几何刚度。结果按 n 缓存。"""
        if n in self._cache:
            return self._cache[n]

        K, M, keep = self.assemble_km(n)
        Kg = np.zeros((self.n_dof, self.n_dof))
        gauss = [(-GP, -GP), (GP, -GP), (GP, GP), (-GP, GP)]
        sig = self.unit_stress()

        for e in range(len(self.quads)):
            idx = self.quads[e]
            dofs = np.empty(12, dtype=int)
            for a in range(4):
                dofs[3 * a:3 * a + 3] = [3 * idx[a], 3 * idx[a] + 1, 3 * idx[a] + 2]
            sr, st, sz = sig[e]
            Kge = np.zeros((12, 12))
            for xi, eta in gauss:
                N, dN_dr, dN_dz, r, detJ = self._elem_geom(e, xi, eta)
                w = detJ * r
                for c in range(3):
                    gg = (sr * np.outer(dN_dr, dN_dr)
                          + sz * np.outer(dN_dz, dN_dz)
                          + st * (n * n / (r * r)) * np.outer(N, N))
                    base = np.array([3 * a + c for a in range(4)])
                    Kge[np.ix_(base, base)] += gg * w
            Kg[np.ix_(dofs, dofs)] += Kge

        if n == 0:
            Kg = Kg[np.ix_(keep, keep)]
        out = (K, M, Kg, keep)
        self._cache[n] = out
        return out

    # ---- 离心初应力 -------------------------------------------------
    def unit_stress(self):
        """单位 Ω² 下由离心体力 ρr 产生的单元初应力 (σ_r, σ_θ, σ_z)。"""
        if self._stress_unit is not None:
            return self._stress_unit
        K, _, keep = self.assemble_km(0)
        nd = K.shape[0]
        f = np.zeros(nd)
        gauss = [(-GP, -GP), (GP, -GP), (GP, GP), (-GP, GP)]
        rho = self.mat.rho
        # 体力 ρ·Ω²·r，取 Ω=1
        for e in range(len(self.quads)):
            idx = self.quads[e]
            for xi, eta in gauss:
                N, dN_dr, dN_dz, r, detJ = self._elem_geom(e, xi, eta)
                w = detJ * r
                for a in range(4):
                    g = 3 * idx[a]
                    loc = np.where(keep == g)[0]
                    if len(loc):
                        f[loc[0]] += rho * r * N[a] * w
        # 轴孔固支
        fixed = np.where(keep % 3 == 0)[0]
        r_all = self.nodes[keep // 3, 0]
        bore = np.where(np.abs(r_all - self.geom.r_bore) < 1e-9)[0]
        fixed = np.array([i for i in bore])
        free = np.array([i for i in range(nd) if i not in set(fixed.tolist())])
        u = np.zeros(nd)
        u[free] = np.linalg.solve(K[np.ix_(free, free)], f[free])

        # 由位移回算单元应力
        out = np.zeros((len(self.quads), 3))
        for e in range(len(self.quads)):
            idx = self.quads[e]
            ue = np.zeros(12)
            for a in range(4):
                for c in range(3):
                    g = 3 * idx[a] + c
                    loc = np.where(keep == g)[0]
                    ue[3 * a + c] = u[loc[0]] if len(loc) else 0.0
            N, dN_dr, dN_dz, r, detJ = self._elem_geom(e, 0.0, 0.0)
            Bc, _ = self._B_matrices(0, N, dN_dr, dN_dz, r)
            s = self.D_cos @ (Bc @ ue)
            out[e] = (s[0], s[1], s[2])
        self._stress_unit = out
        return out

    # ---- 求解 -------------------------------------------------------
    def stiffness(self, n: int, rpm: float) -> np.ndarray:
        K, _, Kg, _ = self.assemble(n)
        om = rpm * 2.0 * np.pi / 60.0
        return K + om ** 2 * Kg

    def solve(self, n: int, rpm: float, n_modes: int = 10) -> dict:
        K, M, _, keep = self.assemble(n)
        Kt = self.stiffness(n, rpm)
        fixed = self.bore_dofs(keep)
        free = np.array([i for i in range(K.shape[0]) if i not in set(fixed.tolist())])

        Kf = Kt[np.ix_(free, free)]
        Mf = M[np.ix_(free, free)]
        Lc = np.linalg.cholesky(Mf)
        Li = np.linalg.inv(Lc)
        C = Li @ Kf @ Li.T
        C = 0.5 * (C + C.T)
        w2, y = np.linalg.eigh(C)
        order = np.argsort(w2)
        w2, y = w2[order], y[:, order]
        pos = w2 > 1.0
        w2, y = w2[pos], y[:, pos]
        k = min(n_modes, len(w2))
        w2, y = w2[:k], y[:, :k]

        phi = np.zeros((K.shape[0], k))
        phi[free] = Li.T @ y
        full = np.zeros((self.n_dof, k))
        full[keep, :] = phi
        return {
            "n": n, "rpm": rpm,
            "freqs": np.sqrt(w2) / (2 * np.pi),
            "omega": np.sqrt(w2),
            "modes": full,
            "residual": float(np.max(np.abs(phi[free].T @ Mf @ phi[free] - np.eye(k))))
            if k else 0.0,
        }

    def bore_dofs(self, keep):
        """轴孔处全部自由度固支。"""
        out = []
        for i in range(self.n_node):
            if abs(self.nodes[i, 0] - self.geom.r_bore) < 1e-9:
                for c in range(3):
                    g = 3 * i + c
                    loc = np.where(keep == g)[0]
                    if len(loc):
                        out.append(int(loc[0]))
        return np.array(sorted(set(out)), dtype=int)

    # ---- 振型提取 ---------------------------------------------------
    def surface_displacement(self, mode: np.ndarray):
        """轮毂前表面（叶片安装面）的 (U, W) 分布，用于整盘振型显示。"""
        idx, r = self.geom.blade_root_stations(self.n_r)
        nodes = np.array([self.geom.disc_front_node(i) for i in idx])
        U = mode[3 * nodes]
        W = mode[3 * nodes + 2]
        return r, U, W

    def meridional_field(self, mode: np.ndarray):
        """整个子午剖面的 (U, V, W)，用于剖面与整盘变形显示。"""
        return (self.nodes[:, 0], self.nodes[:, 1],
                mode[0::3], mode[1::3], mode[2::3])
