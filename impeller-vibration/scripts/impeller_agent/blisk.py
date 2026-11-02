"""盘-叶耦合系统（循环对称扇区）。

对每个节径 n 组装一个扇区：
    轮盘  : 轴对称实体，周向按 cos(nθ)/sin(nθ) 展开（见 diskfe.py）
    叶片  : 展开面内的板（子午投影位于 θ=0，法向沿周向），见 bladefe.py
    耦合  : 叶根节点与轮盘前表面节点位移协调
              u_r = U,  u_z = W,  w = V,  β1 = β2 = 0
            即叶根随盘面平动、转角被盘面约束（固支-平移协调）。

n = 0 时轮盘 u_θ ≡ 0，叶根周向位移取零，叶片退化为固支；
此时盘与叶通过叶根面内位移（u_r, u_z）耦合，叶片质量照常加载到盘上。

模态归属按质量参与比判定：
    α_d = φᵀ M_dd φ / φᵀ M φ
    α_d ≥ 0.7  → 轮盘主导
    α_d ≤ 0.3  → 叶片主导
    其余       → 盘-叶耦合
"""
from __future__ import annotations

import numpy as np

from .bladefe import BladePlate
from .diskfe import DiskModel


class BliskModel:
    def __init__(self, geom, mat, n_r: int = 28, n_t: int = 5, n_xi: int = 4):
        self.geom = geom
        self.mat = mat
        self.disk = DiskModel(geom, mat, n_r=n_r, n_t=n_t)
        self.blade = BladePlate(geom, mat, n_xi=n_xi)

        idx, root_r = geom.blade_root_stations(n_r)
        self.root_station_idx = idx
        self.root_r = root_r
        self.blade.build(root_r)
        self.blade_root_disc_nodes = np.array(
            [geom.disc_front_node(i) for i in idx], dtype=int)

        self.n_nd_max = geom.blade_count // 2
        self._sector: dict[int, dict] = {}
        self._map: dict[int, np.ndarray] = {}
        self._fixed: dict[int, list[int]] = {}
        self._ritz: dict[tuple, tuple] = {}

    # ---- 自由度合并映射 ---------------------------------------------
    def index_map(self, n: int) -> np.ndarray:
        """把 (轮盘自由度 | 叶片自由度) 合并到统一编号。"""
        if n in self._map:
            return self._map[n]

        _, _, _, keep = self.disk.assemble(n)
        nd_d = len(keep)
        nd_b = self.blade.n_dof
        total = nd_d + nd_b
        parent = list(range(total))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        self._fixed[n] = []
        for k, node in enumerate(self.blade.root_nodes):
            dnode = int(self.blade_root_disc_nodes[k])
            # 盘自由度顺序 (u_r, u_θ, u_z)；叶片自由度顺序 (u_r, u_z, w, β1, β2)。
            # 对应关系必须是 u_r↔u_r、u_z↔u_z、w↔u_θ，
            # 写成 (2, 5n+2) 会把叶片周向位移接到盘的轴向位移上，属配错分量。
            for c, bdof in ((0, 5 * node), (2, 5 * node + 1), (1, 5 * node + 2)):
                g = 3 * dnode + c
                loc = np.where(keep == g)[0]
                if len(loc):
                    union(nd_d + bdof, int(loc[0]))
                elif c == 1:
                    self._fixed[n].append(nd_d + bdof)   # n=0 无 V，叶根周向位移为零
            # 叶根转角由盘面约束（固支-平移协调）
            self._fixed[n].extend([5 * node + 3 + nd_d, 5 * node + 4 + nd_d])

        roots = [find(i) for i in range(total)]
        uniq = sorted(set(roots))
        remap = {r: i for i, r in enumerate(uniq)}
        index = np.array([remap[r] for r in roots])
        self._map[n] = index
        return index

    # ---- 组装一个节径的扇区系统 -------------------------------------
    def build_sector(self, n: int) -> dict:
        if n in self._sector:
            return self._sector[n]

        Kd, Md, Kgd, keep = self.disk.assemble(n)
        index = self.index_map(n)
        nd = int(index.max()) + 1
        nd_d = len(keep)

        K = np.zeros((nd, nd))
        M = np.zeros((nd, nd))
        Kg = np.zeros((nd, nd))

        Kb, Mb = self.blade.K, self.blade.M
        Kgb = self.blade.geometric()
        blocks = [
            (Kd, 0, K), (Md, 0, M), (Kgd, 0, Kg),
            (Kb, nd_d, K), (Mb, nd_d, M), (Kgb, nd_d, Kg),
        ]
        for mat_e, off, target in blocks:
            idx = index[off:off + mat_e.shape[0]]
            rows = np.repeat(idx, len(idx))
            cols = np.tile(idx, len(idx))
            np.add.at(target, (rows, cols), mat_e.ravel())

        disc_block = np.array(sorted(set(index[:nd_d].tolist())), dtype=int)
        # 轴孔固支 + 叶根转角约束
        bore = self.disk.bore_dofs(keep)
        fixed_raw = self._fixed.get(n, [])
        all_fixed = list(fixed_raw) + list(bore)
        fixed = (np.array(sorted(set(index[np.array(all_fixed, dtype=int)].tolist())),
                          dtype=int) if all_fixed else np.array([], dtype=int))

        out = {"n": n, "K": K, "M": M, "Kg": Kg, "nd": nd,
               "fixed": fixed, "disc_dofs": disc_block,
               "nd_disc": nd_d, "nd_blade": self.blade.n_dof}
        self._sector[n] = out
        return out

    # ---- 求解 -------------------------------------------------------
    def _factor(self, n: int):
        """缓存每个节径的自由度划分与质量阵分解（与转速无关）。"""
        sysm = self.build_sector(n)
        if "Li" in sysm:
            return sysm
        M = sysm["M"]
        fixed = sysm["fixed"]
        fset = set(fixed.tolist())
        free = np.array([i for i in range(sysm["nd"]) if i not in fset])
        Mf = M[np.ix_(free, free)]
        Lc = np.linalg.cholesky(Mf)
        sysm["free"] = free
        sysm["Mf"] = Mf
        sysm["Li"] = np.linalg.inv(Lc)
        sysm["Mdd"] = M[np.ix_(sysm["disc_dofs"], sysm["disc_dofs"])]
        return sysm

    def _eig(self, n: int, rpm: float):
        """全特征值分解，返回变换空间 C = Li·K·Liᵀ 的特征对 (μ, Y)。"""
        sysm = self._factor(n)
        Li, free = sysm["Li"], sysm["free"]
        om2 = (rpm * 2.0 * np.pi / 60.0) ** 2
        Kf = (sysm["K"] + om2 * sysm["Kg"])[np.ix_(free, free)]
        Z = Li @ Kf @ Li.T
        Z = 0.5 * (Z + Z.T)
        mu, Y = np.linalg.eigh(Z)
        return mu, Y, sysm

    def solve(self, n: int, rpm: float, n_modes: int = 6) -> dict:
        mu, Y, sysm = self._eig(n, rpm)
        pos = mu > 1.0
        mu, Y = mu[pos], Y[:, pos]
        k = min(n_modes, len(mu))
        mu, Y = mu[:k], Y[:, :k]
        free = sysm["free"]

        phi = np.zeros((sysm["nd"], k))
        phi[free] = sysm["Li"].T @ Y

        disc = sysm["disc_dofs"]
        M, Mdd = sysm["M"], sysm["Mdd"]
        alpha = np.zeros(k)
        for j in range(k):
            v = phi[:, j]
            alpha[j] = float(v[disc] @ Mdd @ v[disc]) / max(float(v @ M @ v), 1e-30)

        return {
            "n": n, "rpm": rpm, "freqs": np.sqrt(mu) / (2 * np.pi),
            "omega": np.sqrt(mu), "phi": phi, "alpha_disc": alpha,
            "nd": sysm["nd"], "free": free, "Y": Y,
            "residual": float(np.max(np.abs(phi[free].T @ sysm["Mf"] @ phi[free] - np.eye(k))))
            if k else 0.0,
        }

    def mode_type(self, alpha: float) -> str:
        if alpha >= 0.7:
            return "轮盘主导"
        if alpha <= 0.3:
            return "叶片主导"
        return "盘-叶耦合"

    # ---- Ritz 基（按节径缓存，全流程共用一次分解） -------------------
    def ritz_basis(self, n: int, n_p: int = 8):
        key = (n, n_p)
        if key in self._ritz:
            return self._ritz[key]
        sysm = self._factor(n)
        mu0, Y0, _ = self._eig(n, 0.0)
        pos = mu0 > 1.0
        Y0 = Y0[:, pos][:, :n_p]
        free = sysm["free"]
        Phi0 = sysm["Li"].T @ Y0
        Kf = sysm["K"][np.ix_(free, free)]
        Kgf = sysm["Kg"][np.ix_(free, free)]
        Kr = Phi0.T @ Kf @ Phi0
        Kgr = Phi0.T @ Kgf @ Phi0
        out = (Phi0, 0.5 * (Kr + Kr.T), 0.5 * (Kgr + Kgr.T), sysm)
        self._ritz[key] = out
        return out

    def solve_ritz(self, n: int, rpm: float, n_modes: int = 5) -> dict:
        """在静止态 Ritz 基上求解给定转速的模态（与全解偏差 ~1e-5）。"""
        Phi0, Kr, Kgr, sysm = self.ritz_basis(n, max(n_modes + 3, 8))
        om2 = (rpm * 2.0 * np.pi / 60.0) ** 2
        A = Kr + om2 * Kgr
        A = 0.5 * (A + A.T)
        mu, v = np.linalg.eigh(A)
        k = min(n_modes, len(mu))
        phi = np.zeros((sysm["nd"], k))
        phi[sysm["free"]] = Phi0 @ v[:, :k]
        disc = sysm["disc_dofs"]
        M, Mdd = sysm["M"], sysm["Mdd"]
        alpha = np.zeros(k)
        for j in range(k):
            vv = phi[:, j]
            alpha[j] = float(vv[disc] @ Mdd @ vv[disc]) / max(float(vv @ M @ vv), 1e-30)
        return {"n": n, "rpm": rpm, "freqs": np.sqrt(np.maximum(mu[:k], 0.0)) / (2 * np.pi),
                "omega": np.sqrt(np.maximum(mu[:k], 0.0)), "phi": phi,
                "alpha_disc": alpha, "nd": sysm["nd"], "free": sysm["free"]}

    # ---- 转速扫描 ---------------------------------------------------
    def sweep(self, rpm_list, n_modes: int = 4) -> dict:
        """以静止态模态为 Ritz 基，对每个转速只解小规模广义特征值问题。

        K(Ω) = K_e + Ω²·K_g 与 Ω 呈二次关系，模态形状随转速变化平缓，
        故取 n_modes+4 个静止模态作基即可，误差在 0.01% 量级（见 selftest）。
        """
        rpm_list = np.asarray(rpm_list, dtype=float)
        ns = list(range(self.n_nd_max + 1))
        n_p = n_modes + 4
        freqs = np.full((len(ns), len(rpm_list), n_modes), np.nan)
        alpha = np.full((len(ns), len(rpm_list), n_modes), np.nan)

        for i, n in enumerate(ns):
            Phi0, Kr, Kgr, sysm = self.ritz_basis(n, n_p)
            free = sysm["free"]
            for j, rpm in enumerate(rpm_list):
                om2 = (rpm * 2.0 * np.pi / 60.0) ** 2
                A = Kr + om2 * Kgr
                A = 0.5 * (A + A.T)
                mu, v = np.linalg.eigh(A)      # Mr = I
                k = min(n_modes, len(mu))
                freqs[i, j, :k] = np.sqrt(np.maximum(mu[:k], 0.0)) / (2 * np.pi)

                phi = np.zeros((sysm["nd"], k))
                phi[free] = Phi0 @ v[:, :k]
                disc = sysm["disc_dofs"]
                M, Mdd = sysm["M"], sysm["Mdd"]
                for kk in range(k):
                    vv = phi[:, kk]
                    alpha[i, j, kk] = (float(vv[disc] @ Mdd @ vv[disc])
                                       / max(float(vv @ M @ vv), 1e-30))
        return {"ns": ns, "rpm": rpm_list, "freqs": freqs, "alpha": alpha}

    def resonance(self, sweep: dict, rpm_rated: float,
                  excitations: list[dict] | None = None) -> list[dict]:
        """激励阶次集合与对应节径模态的交点。

        每个激励阶次 EO 的激励频率 f_exc = EO·N/60，其周向波数经叶片数
        差拍混叠到有效节径 nd（见 agent._excitation_orders）。在 nd 节径的
        模态频率曲线上求 f_n(N) = EO·N/60 的交点，即为行波共振点。

        excitations 为 None 时退化为旧口径（各节径 n 对 EO=n），仅用于兼容。
        """
        out = []
        rpm = sweep["rpm"]
        n_nd = len(sweep["ns"])
        if excitations is None:
            excitations = [{"eo": n, "nd": n} for n in sweep["ns"] if n != 0]
        for ex in excitations:
            nd = int(ex["nd"])
            eo = int(ex["eo"])
            if nd == 0 or nd >= n_nd:
                continue
            for m in range(sweep["freqs"].shape[2]):
                f = sweep["freqs"][nd, :, m]
                if np.any(~np.isfinite(f)):
                    continue
                g = f - eo * rpm / 60.0
                for j in range(len(rpm) - 1):
                    if g[j] == 0:
                        r0 = float(rpm[j])
                    elif g[j] * g[j + 1] < 0:
                        x0, x1, y0, y1 = rpm[j], rpm[j + 1], g[j], g[j + 1]
                        r0 = float(x0 - y0 * (x1 - x0) / (y1 - y0))
                    else:
                        continue
                    out.append({
                        "nd": nd, "mode": m + 1, "eo": eo,
                        "rpm": r0, "freq": float(np.interp(r0, rpm, f)),
                        "ratio": float(r0 / rpm_rated) if rpm_rated else 0.0,
                        "alpha": float(np.interp(r0, rpm, sweep["alpha"][nd, :, m])),
                    })
        out.sort(key=lambda d: d["rpm"])
        return out

    # ---- 振型提取（供整盘显示） -------------------------------------
    def modal_shape(self, n: int, rpm: float, k: int,
                    precomputed: dict | None = None) -> dict:
        # precomputed：调用方若已持有该节径的 solve_ritz 结果（如 agent 的
        # rated[n]），直接复用，避免全阶次振型逐阶重算——45 个模态要重解 45 次。
        r = precomputed
        if r is None or len(r["freqs"]) <= k:
            r = self.solve_ritz(n, rpm, n_modes=max(k + 1, 4))
        phi = r["phi"][:, k]
        index = self.index_map(n)
        nd_d = self.build_sector(n)["nd_disc"]
        Kd, _, _, keep = self.disk.assemble(n)

        # 轮盘分量
        vd = np.zeros(nd_d)
        for i in range(nd_d):
            vd[i] = phi[index[i]]
        full = np.zeros(self.disk.n_dof)
        full[keep] = vd
        rn, zn, U, V, W = self.disk.meridional_field(full)

        idx, _ = self.geom.blade_root_stations(self.disk.n_r)
        fn = np.array([self.geom.disc_front_node(i) for i in idx])
        Wf = full[3 * fn + 2]
        Uf = full[3 * fn]
        rf = self.disk.nodes[fn, 0]

        # 完整前表面（轴孔 -> 外缘），供整盘位移云图使用
        all_front = np.array([self.geom.disc_front_node(i)
                              for i in range(self.disk.n_r + 1)])
        r_all = self.disk.nodes[all_front, 0]
        W_all = full[3 * all_front + 2]
        U_all = full[3 * all_front]

        V_all = full[3 * all_front + 1]
        Vf = full[3 * fn + 1]

        # 叶片分量（5 自由度/节点：u_r, u_z, w, β1, β2）
        nb = self.blade.n_dof
        vb = np.zeros(nb)
        for i in range(nb):
            vb[i] = phi[index[nd_d + i]]
        ns, nxi1 = self.geom.blade_ns, self.blade.n_xi + 1
        ur_b = vb[0::5].reshape(ns, nxi1)
        uz_b = vb[1::5].reshape(ns, nxi1)
        w_b = vb[2::5].reshape(ns, nxi1)

        # 显示用归一化：盘、叶各自按自身最大值归一化到 1，再乘一个
        # 「显示幅度」系数 amp = √(该部件的模态参与度)，二者再归一到最大者为 1。
        # 这样图上看到的相对起伏与能量占比一致：
        #   轮盘主导（α=0.82）→ 盘满幅、叶 0.47 幅；
        #   叶片主导（α=0）   → 叶满幅、盘静止。
        # 若直接用全局最大位移归一化，叶片局部尖峰（可达盘面 7 倍）会盖掉整盘振型。
        scale_d = float(max(np.max(np.abs(U)), np.max(np.abs(V)), np.max(np.abs(W)))) or 1.0
        scale_b = float(max(np.max(np.abs(ur_b)), np.max(np.abs(uz_b)),
                            np.max(np.abs(w_b)))) or 1.0
        alpha = float(r["alpha_disc"][k])
        a_d, a_b = np.sqrt(max(alpha, 0.0)), np.sqrt(max(1.0 - alpha, 0.0))
        m = max(a_d, a_b, 1e-9)
        # 叶片主导模态下盘的位移可能只剩机器精度（1e-15 量级），
        # 按它归一化会把数值噪声放大成满幅云图；此时直接判定盘静止。
        if scale_d < 1e-9 * scale_b:
            scale_d = scale_b
            U = np.zeros_like(U); V = np.zeros_like(V); W = np.zeros_like(W)
            U_all = np.zeros_like(U_all); V_all = np.zeros_like(V_all)
            W_all = np.zeros_like(W_all)
        scale = scale_d
        bscale = scale_b
        return {
            "n": n, "mode": k + 1, "freq": float(r["freqs"][k]),
            "alpha_disc": alpha,
            "type": self.mode_type(alpha),
            "disp_ratio": min(scale_b / scale_d, 1e6),
            "amp_disc": float(a_d / m), "amp_blade": float(a_b / m),
            "r": (rf * 1e3).tolist(),
            "W": (Wf / scale).tolist(),
            "U": (Uf / scale).tolist(),
            "V": (Vf / scale).tolist(),
            "surface": {"r": (r_all * 1e3).tolist(),
                        "W": (W_all / scale).tolist(),
                        "U": (U_all / scale).tolist(),
                        "V": (V_all / scale).tolist()},
            # 子午剖面：按 (i 沿半径, j 沿厚度) 的规则网格给，前端可直接取边界
            "meridional": {
                "n_r": self.disk.n_r, "n_t": self.disk.n_t,
                "r": (rn * 1e3).tolist(), "z": (zn * 1e3).tolist(),
                "U": (U / scale).tolist(), "V": (V / scale).tolist(),
                "W": (W / scale).tolist(),
            },
            "blade": (w_b / bscale).tolist(),
            "blade_ur": (ur_b / bscale).tolist(),
            "blade_uz": (uz_b / bscale).tolist(),
            "blade_geom": {
                "r": (self.blade.nodes[:, 0].reshape(ns, nxi1) * 1e3).tolist(),
                "z": (self.blade.nodes[:, 1].reshape(ns, nxi1) * 1e3).tolist(),
                # 沿弦向累积的包角（rad），用于把叶片画成真实后弯的螺旋带；
                # β₂ = 90° 时全零，叶片回到径向，与旧版图示一致
                "theta": self.geom.wrap_profile().tolist(),
            },
        }
