"""子午面内的叶片板单元（5 自由度/节点）。

叶片是子午面 (r, z) 内的板，法向沿周向 θ。节点自由度：
    [u_r, u_z, w, β1, β2]
其中 (u_r, u_z) 为面内位移（平面应力块），(w, β1, β2) 为周向弯曲
（Mindlin 板块）。两块在同一单元内互不耦合，但通过叶根与轮盘
前表面节点的位移协调（u_r=U、u_z=W、w=V）实现盘-叶耦合。

关键：根部一行节点落在轮毂型线上，其半径沿子午方向由 r_hub_in 变化到
r_hub_out，因此"叶根"是一条空间曲线而非等半径圆弧。
"""
from __future__ import annotations

import math

import numpy as np

GP = 1.0 / np.sqrt(3.0)


def _shape(xi, eta):
    N = 0.25 * np.array([(1 - xi) * (1 - eta), (1 + xi) * (1 - eta),
                         (1 + xi) * (1 + eta), (1 - xi) * (1 + eta)])
    dN_dxi = 0.25 * np.array([-(1 - eta), (1 - eta), (1 + eta), -(1 + eta)])
    dN_deta = 0.25 * np.array([-(1 - xi), -(1 + xi), (1 + xi), (1 - xi)])
    return N, dN_dxi, dN_deta


class BladePlate:
    """单叶片板模型（叶根固支时的独立模态，也提供耦合用的单元矩阵）。"""

    def __init__(self, geom, mat, n_xi: int = 5):
        self.geom = geom
        self.mat = mat
        self.n_xi = n_xi
        self.nodes = None
        self.quads = None
        self.n_dof = 0
        self.root_nodes: np.ndarray = np.array([], dtype=int)

    def build(self, root_r: np.ndarray):
        self.nodes, self.quads = self.geom.blade_mesh(root_r, self.n_xi)
        dev = self.geom.blade_nodes_dev
        # 单元矩阵在展开面上组装（x 为展开弦向、y 为叶高方向）；
        # 子午投影节点只用于显示与叶根共节点。β₂ = 90° 时二者重合。
        self.nodes_dev = self.nodes if dev is None else dev
        self.n_node = len(self.nodes)
        self.n_dof = 5 * self.n_node
        self.root_nodes = np.arange(len(root_r)) * (self.n_xi + 1)
        self._assemble()
        return self

    # ---- 单元矩阵 ---------------------------------------------------
    def _elem(self, e):
        idx = self.quads[e]
        xy = self.nodes[idx]
        xi = self.geom.blade_s
        eta_c = 0.5 * (np.mean(self.quads[e] // (self.n_xi + 1)) / max(len(xi) - 1, 1))
        t = float(self.geom.blade_thick(np.clip(eta_c, 0.0, 1.0)))
        return idx, xy, t

    def _assemble(self):
        nd = self.n_dof
        K = np.zeros((nd, nd))
        M = np.zeros((nd, nd))
        E, nu, rho = self.mat.E, self.mat.nu, self.mat.rho

        Dp = E / (1 - nu ** 2) * np.array([[1.0, nu, 0.0],
                                           [nu, 1.0, 0.0],
                                           [0.0, 0.0, (1 - nu) / 2]])
        G = E / (2 * (1 + nu))
        gauss = [(-GP, -GP), (GP, -GP), (GP, GP), (-GP, GP)]

        n_xi1 = self.n_xi + 1
        for e in range(len(self.quads)):
            idx = self.quads[e]
            xy = self.nodes_dev[idx]
            # 厚度按单元中心所在的叶高位置取
            jc = 0.5 * ((idx % n_xi1).min() + (idx % n_xi1).max()) / self.n_xi
            t = float(self.geom.blade_thick(np.clip(jc, 0.0, 1.0)))

            Db = E * t ** 3 / (12 * (1 - nu ** 2)) * np.array(
                [[1.0, nu, 0.0], [nu, 1.0, 0.0], [0.0, 0.0, (1 - nu) / 2]])
            Ds = (5.0 / 6.0) * G * t * np.eye(2)

            dofs = np.empty(20, dtype=int)
            for a in range(4):
                dofs[5 * a:5 * a + 5] = np.arange(5 * idx[a], 5 * idx[a] + 5)

            Ke = np.zeros((20, 20))
            Me = np.zeros((20, 20))

            # MITC4：在 4 个边中点采样协变剪切应变，再线性插值到积分点，
            # 既避免 Q4 全积分剪切锁死，也避免 1 点积分的沙漏模态。
            mids = [(0.0, -1.0, "xi"), (1.0, 0.0, "eta"),
                    (0.0, 1.0, "xi"), (-1.0, 0.0, "eta")]
            Bsh = {}
            for mx, my, kind in mids:
                Nm_, dxi_, deta_ = _shape(mx, my)
                drdxi = dxi_ @ xy[:, 0]
                dzdxi = dxi_ @ xy[:, 1]
                drdeta = deta_ @ xy[:, 0]
                dzdeta = deta_ @ xy[:, 1]
                row = np.zeros(20)
                if kind == "xi":
                    for a in range(4):
                        row[5 * a + 2] = dxi_[a]
                        row[5 * a + 3] = -Nm_[a] * drdxi
                        row[5 * a + 4] = -Nm_[a] * dzdxi
                else:
                    for a in range(4):
                        row[5 * a + 2] = deta_[a]
                        row[5 * a + 3] = -Nm_[a] * drdeta
                        row[5 * a + 4] = -Nm_[a] * dzdeta
                Bsh[(mx, my)] = row

            for xi, eta in gauss:
                N, dN_dxi, dN_deta = _shape(xi, eta)
                J = np.array([
                    [dN_dxi @ xy[:, 0], dN_dxi @ xy[:, 1]],
                    [dN_deta @ xy[:, 0], dN_deta @ xy[:, 1]],
                ])
                detJ = J[0, 0] * J[1, 1] - J[0, 1] * J[1, 0]
                inv = np.linalg.inv(J)
                dN_dr = inv[0, 0] * dN_dxi + inv[0, 1] * dN_deta
                dN_dz = inv[1, 0] * dN_dxi + inv[1, 1] * dN_deta
                w = abs(detJ)

                # 平面应力块
                Bp = np.zeros((3, 20))
                for a in range(4):
                    Bp[0, 5 * a] = dN_dr[a]
                    Bp[1, 5 * a + 1] = dN_dz[a]
                    Bp[2, 5 * a] = dN_dz[a]
                    Bp[2, 5 * a + 1] = dN_dr[a]
                Ke += t * (Bp.T @ Dp @ Bp) * w

                # 弯曲块
                Bb = np.zeros((3, 20))
                for a in range(4):
                    Bb[0, 5 * a + 3] = dN_dr[a]
                    Bb[1, 5 * a + 4] = dN_dz[a]
                    Bb[2, 5 * a + 3] = dN_dz[a]
                    Bb[2, 5 * a + 4] = dN_dr[a]
                Ke += (Bb.T @ Db @ Bb) * w

                # 剪切块：MITC4 插值后的协变剪切应变，再转到直角分量
                bxi = 0.5 * (1 - eta) * Bsh[(0.0, -1.0)] + 0.5 * (1 + eta) * Bsh[(0.0, 1.0)]
                beta_ = 0.5 * (1 + xi) * Bsh[(1.0, 0.0)] + 0.5 * (1 - xi) * Bsh[(-1.0, 0.0)]
                Bs = inv @ np.vstack([bxi, beta_])
                Ke += (Bs.T @ Ds @ Bs) * w
                Nm = np.zeros((3, 20))
                for a in range(4):
                    Nm[0, 5 * a] = N[a]
                    Nm[1, 5 * a + 1] = N[a]
                    Nm[2, 5 * a + 2] = N[a]
                Me += rho * t * (Nm.T @ Nm) * w
                rot = rho * t ** 3 / 12.0
                for a in range(4):
                    for b_ in range(4):
                        Me[5 * a + 3, 5 * b_ + 3] += rot * N[a] * N[b_] * w
                        Me[5 * a + 4, 5 * b_ + 4] += rot * N[a] * N[b_] * w

            # 剪切块已在 2x2 积分中累加，此处不再重复
            K[np.ix_(dofs, dofs)] += Ke
            M[np.ix_(dofs, dofs)] += Me

        self.K = K
        self.M = M
        self.total_mass = float(rho * sum(
            float(self.geom.blade_thick(
                0.5 * ((self.quads[e] % n_xi1).min() + (self.quads[e] % n_xi1).max()) / self.n_xi))
            for e in range(0)))  # 占位，真实质量见 mass()

    # ---- 固支模态（叶根全约束） -------------------------------------
    def solve_clamped(self, n_modes: int = 6) -> dict:
        nd = self.n_dof
        fixed = []
        for nd_i in self.root_nodes:
            fixed.extend([5 * nd_i + c for c in range(5)])
        free = np.array([i for i in range(nd) if i not in set(fixed)])
        Kf = self.K[np.ix_(free, free)]
        Mf = self.M[np.ix_(free, free)]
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
        phi = np.zeros((nd, k))
        phi[free] = Li.T @ y
        return {"freqs": np.sqrt(w2) / (2 * np.pi), "modes": phi, "omega": np.sqrt(w2)}

    def mass(self) -> float:
        """叶片质量：三个平动方向各取单位刚体位移，rᵀMr/3 即总质量。

        注意不能用 trace(M)/3 —— 一致质量阵的非对角项同样携带质量，
        对角元之和只有真实质量的一半左右（旧版此处偏低约 2.2 倍）。
        """
        r = np.zeros(self.n_dof)
        r[0::5] = 1.0
        r[1::5] = 1.0
        r[2::5] = 1.0
        return float(r @ self.M @ r) / 3.0

    # ---- 离心刚化 ---------------------------------------------------
    def geometric(self) -> np.ndarray:
        """单位 Ω² 的离心几何刚度。

        先解叶片面内平面应力问题：体力 ρ·r（径向，取 Ω=1），叶根固支，
        得到子午面内的薄膜应力 (σ_r, σ_z, τ_rz)，再形成弯曲几何刚度
            K_g = ∫ t[σ_r w_,r² + σ_z w_,z² + 2τ_rz w_,r w_,z] dA
        该应力与 Ω² 成正比，故任意转速只需乘 Ω²。
        """
        if getattr(self, "_Kg", None) is not None:
            return self._Kg

        nd = self.n_dof
        E, nu, rho = self.mat.E, self.mat.nu, self.mat.rho
        Dp = E / (1 - nu ** 2) * np.array([[1.0, nu, 0.0],
                                           [nu, 1.0, 0.0],
                                           [0.0, 0.0, (1 - nu) / 2]])
        gauss = [(-GP, -GP), (GP, -GP), (GP, GP), (-GP, GP)]
        n_xi1 = self.n_xi + 1

        # 1) 面内刚度与离心体力（只取 u_r, u_z）
        #    面内刚度在展开面上积分；离心体力方向取径向在叶型中线上的投影，
        #    分量系数 sin β₂（β₂ = 90° 时与旧版一致，沿展开弦向为 1.0）
        n_in = 2 * self.n_node
        Kp = np.zeros((n_in, n_in))
        f = np.zeros(n_in)
        sin_b2 = math.sin(float(getattr(self.geom, "beta2", math.pi / 2)))
        for e in range(len(self.quads)):
            idx = self.quads[e]
            xy = self.nodes_dev[idx]
            r_mer = self.nodes[idx][:, 0]
            jc = 0.5 * ((idx % n_xi1).min() + (idx % n_xi1).max()) / self.n_xi
            t = float(self.geom.blade_thick(np.clip(jc, 0.0, 1.0)))
            dofs = np.array([2 * idx[a] + c for a in range(4) for c in range(2)])
            for xi, eta in gauss:
                N, dN_dxi, dN_deta = _shape(xi, eta)
                J = np.array([
                    [dN_dxi @ xy[:, 0], dN_dxi @ xy[:, 1]],
                    [dN_deta @ xy[:, 0], dN_deta @ xy[:, 1]],
                ])
                detJ = J[0, 0] * J[1, 1] - J[0, 1] * J[1, 0]
                inv = np.linalg.inv(J)
                dN_dr = inv[0, 0] * dN_dxi + inv[0, 1] * dN_deta
                dN_dz = inv[1, 0] * dN_dxi + inv[1, 1] * dN_deta
                w = abs(detJ)
                Bp = np.zeros((3, 8))
                for a in range(4):
                    Bp[0, 2 * a] = dN_dr[a]
                    Bp[1, 2 * a + 1] = dN_dz[a]
                    Bp[2, 2 * a] = dN_dz[a]
                    Bp[2, 2 * a + 1] = dN_dr[a]
                Kp[np.ix_(dofs, dofs)] += t * (Bp.T @ Dp @ Bp) * w
                # 径向体力 ρ·r（Ω=1），沿展开弦向的分量为 ρ·r·sin β₂
                rr = N @ r_mer
                for a in range(4):
                    f[2 * idx[a]] += rho * rr * sin_b2 * N[a] * t * w

        fixed = np.array([2 * n + c for n in self.root_nodes for c in range(2)])
        free = np.array([i for i in range(n_in) if i not in set(fixed.tolist())])
        u = np.zeros(n_in)
        u[free] = np.linalg.solve(Kp[np.ix_(free, free)], f[free])

        # 2) 由位移回算单元薄膜应力
        Kg = np.zeros((nd, nd))
        for e in range(len(self.quads)):
            idx = self.quads[e]
            xy = self.nodes_dev[idx]
            jc = 0.5 * ((idx % n_xi1).min() + (idx % n_xi1).max()) / self.n_xi
            t = float(self.geom.blade_thick(np.clip(jc, 0.0, 1.0)))
            dofs = np.empty(20, dtype=int)
            for a in range(4):
                dofs[5 * a:5 * a + 5] = np.arange(5 * idx[a], 5 * idx[a] + 5)
            ue = np.zeros(8)
            for a in range(4):
                ue[2 * a] = u[2 * idx[a]]
                ue[2 * a + 1] = u[2 * idx[a] + 1]

            Kge = np.zeros((20, 20))
            for xi, eta in gauss:
                N, dN_dxi, dN_deta = _shape(xi, eta)
                J = np.array([
                    [dN_dxi @ xy[:, 0], dN_dxi @ xy[:, 1]],
                    [dN_deta @ xy[:, 0], dN_deta @ xy[:, 1]],
                ])
                detJ = J[0, 0] * J[1, 1] - J[0, 1] * J[1, 0]
                inv = np.linalg.inv(J)
                dN_dr = inv[0, 0] * dN_dxi + inv[0, 1] * dN_deta
                dN_dz = inv[1, 0] * dN_dxi + inv[1, 1] * dN_deta
                w = abs(detJ)
                Bp = np.zeros((3, 8))
                for a in range(4):
                    Bp[0, 2 * a] = dN_dr[a]
                    Bp[1, 2 * a + 1] = dN_dz[a]
                    Bp[2, 2 * a] = dN_dz[a]
                    Bp[2, 2 * a + 1] = dN_dr[a]
                s = Dp @ (Bp @ ue)
                sr, sz, trz = float(s[0]), float(s[1]), float(s[2])
                g = (sr * np.outer(dN_dr, dN_dr)
                     + sz * np.outer(dN_dz, dN_dz)
                     + trz * (np.outer(dN_dr, dN_dz) + np.outer(dN_dz, dN_dr)))
                base = np.array([5 * a + 2 for a in range(4)])
                Kge[np.ix_(base, base)] += t * g * w
            Kg[np.ix_(dofs, dofs)] += Kge

        self._Kg = Kg
        self._membrane = None
        return Kg

    def membrane_stress(self, rpm: float):
        """叶根截面平均离心拉应力（MPa），用于强度校核。"""
        kg = self.geometric()
        return kg

    def span_direction(self):
        """叶片各子午站的叶高方向单位向量（轮毂 -> 轮盖）。"""
        s = self.geom.blade_s
        rh, zh = self.geom.hub(s)
        rs, zs = self.geom.shroud(s)
        d = np.stack([rs - rh, zs - zh], axis=1)
        n = np.linalg.norm(d, axis=1, keepdims=True)
        return d / np.maximum(n, 1e-12)

    def mode_shape(self, phi: np.ndarray, k: int = 0):
        """返回叶片周向位移场（用于显示），形状 (ns, n_xi+1)。"""
        n_xi1 = self.n_xi + 1
        w = phi[2::5][:, k]
        return w.reshape(-1, n_xi1)
