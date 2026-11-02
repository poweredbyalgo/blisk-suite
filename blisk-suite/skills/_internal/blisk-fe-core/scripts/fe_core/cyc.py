"""周期对称：两侧切割面节点分类与旋转配对校验。

判定口径：
  * 严格配对（一一对应，残差 ≤ tol）→ 可用节点-节点约束，结果可控；
  * 不足 100% → 阻断。ccx 虽支持"主面三角化"的近似 tie，但那会把误差引入频率，
    本项目不默认启用，必须由上层显式选择并写入报告。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


@dataclass
class PairResult:
    ok: bool
    n_left: int
    n_right: int
    n_pairs: int
    max_resid: float
    tol: float
    left_tags: np.ndarray
    right_tags: np.ndarray

    @property
    def rate(self) -> float:
        if not self.n_left:
            return 0.0
        return self.n_pairs / float(self.n_left)


def plane_nodes(mesh, angle: float, tol_angle: float = 1e-6):
    """按极角把节点分到 θ≈0（左）与 θ≈angle（右）两个切割面上。"""
    x, y, z = mesh.coords[:, 0], mesh.coords[:, 1], mesh.coords[:, 2]
    r = np.hypot(x, y)
    theta = np.arctan2(y, x)
    # 轴线附近的节点（r→0）不属于任何切割面
    left = (np.abs(theta) <= tol_angle) & (r > 1e-12)
    d = np.abs((theta - angle + np.pi) % (2 * np.pi) - np.pi)
    right = (d <= tol_angle) & (r > 1e-12)
    return mesh.tags[left], mesh.tags[right], mesh.coords[left], mesh.coords[right]


def pair_from_tags(mesh, left_tags, right_tags, angle: float,
                   tol_frac: float = 2.5e-4) -> PairResult:
    """按 gmsh 周期映射给的成对节点号做校验（坐标残差只用于体检）。

    映射由 `stepmodel._periodic_pairs`（gmsh `getPeriodicNodes`）产生，
    包含二阶网格的高阶节点，天然一一对应；这里只做两件事：
    把节点号翻译成坐标、算出"左节点转 +angle 后与右节点"的残差。

    容差口径 2.5e-4×r_tip（本例 r_tip=80.1 mm → 2.0e-5 m），刻意取成与
    CalculiX `*TIE` 的 `POSITION TOLERANCE=2e-5 m`（`deck.Cyclic.pos_tol`）
    同一个量：残差一旦超过该值，ccx 自己也会配不上从面节点，这个体检才有意义。
    gmsh 在 `setPeriodic` 之后还会做网格质量优化，优化器把切割面上的节点挪动
    1e-6~1e-5 m，几何已不再严格周期，但对应关系（拓扑）仍然一一对应。

    历史口径：曾是 1e-4×r_tip（8 µm），关掉 netgen 优化后实测残差 1.27e-5 m
    （932/932 对全部配上、ccx 也照常求解），却被这套过严的容差判成
    "配对不完整"，故改为与 ccx 对齐。不能用 1e-6 严格容差：角点最大偏 4.4 µm。
    """
    tags_all = np.asarray(mesh.tags, dtype=np.int64)
    pos = {int(t): i for i, t in enumerate(tags_all)}
    left_tags = np.asarray(left_tags, dtype=np.int64)
    right_tags = np.asarray(right_tags, dtype=np.int64)
    keep = np.array([int(t) in pos for t in left_tags], dtype=bool) \
        & np.array([int(t) in pos for t in right_tags], dtype=bool)
    li = np.array([pos[int(t)] for t in left_tags[keep]], dtype=np.int64)
    ri = np.array([pos[int(t)] for t in right_tags[keep]], dtype=np.int64)
    coords = np.asarray(mesh.coords, dtype=float)
    scale = float(np.max(np.hypot(coords[:, 0], coords[:, 1])))
    tol = max(tol_frac * scale, 1e-12)

    c, s = math.cos(angle), math.sin(angle)
    rot = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
    resid = np.linalg.norm(coords[li] @ rot.T - coords[ri], axis=1)
    max_resid = float(resid.max()) if resid.size else float("inf")
    ok = bool(li.size == left_tags.size == right_tags.size and max_resid <= tol)
    return PairResult(
        ok=ok,
        n_left=int(left_tags.size),
        n_right=int(right_tags.size),
        n_pairs=int(li.size),
        max_resid=max_resid,
        tol=tol,
        left_tags=left_tags[keep],
        right_tags=right_tags[keep],
    )


def pair_nodes(
    mesh, angle: float, tol_frac: float = 1e-6, tol_angle: float = 1e-6
) -> PairResult:
    """把右侧节点按 +angle 旋转后与左侧节点做 KD 树最近邻匹配。

    旋转矩阵与 gmsh setPeriodic 中的仿射矩阵一致（绕 z 轴 +angle）。
    """
    from scipy.spatial import cKDTree

    lt, rt, lc, rc = plane_nodes(mesh, angle, tol_angle)
    scale = float(np.max(np.hypot(mesh.coords[:, 0], mesh.coords[:, 1])))
    tol = max(tol_frac * scale, 1e-12)

    c, s = math.cos(angle), math.sin(angle)
    rot = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
    lrot = lc @ rot.T

    tree = cKDTree(rc)
    dist, idx = tree.query(lrot, k=1)

    used = np.zeros(rc.shape[0], dtype=bool)
    keep = dist <= tol
    # 唯一性：一个右节点只能被一个左节点占用
    uniq = np.ones(keep.sum(), dtype=bool)
    seen = {}
    for k, j in enumerate(idx[keep]):
        if j in seen:
            uniq[k] = False
        else:
            seen[j] = k
    matched_left = lt[keep][uniq]
    matched_right = rt[keep][uniq]
    max_resid = float(dist[keep].max()) if keep.any() else float("inf")

    return PairResult(
        ok=bool(matched_left.size == lt.size == rt.size),
        n_left=int(lt.size),
        n_right=int(rt.size),
        n_pairs=int(matched_left.size),
        max_resid=max_resid,
        tol=tol,
        left_tags=matched_left,
        right_tags=matched_right,
    )
