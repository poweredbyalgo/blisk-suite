"""部件层：节点集、边界条件集与载荷分配。

扇区网格（`mesh.build_sector_ring`）只回传节点坐标，所有"哪个面是孔面、
哪个面是榫头顶面、哪两个面是周期切割面"的判断都在这里统一完成，
上层技能（strength / vibration）不再各自写半径筛选，避免两处口径不一致。

集合命名沿用 CalculiX 习惯（大写，无空格）：

| 集合     | 物理含义                                   | 用途                     |
|----------|--------------------------------------------|--------------------------|
| `NHOLE`  | 轴孔内表面（r≈r_in）                        | 轮毂固支（S1 起）        |
| `NRIM`   | 轮缘外表面（r≈r_out，扣除榫头覆盖区）        | 轮缘约束 / 取应力位置     |
| `NTENON` | 榫头顶面（r≈r_top，限榫头轴向范围）          | 叶片离心拉力加载面        |
| `NLEFT`  | θ≈0 的周期切割面                            | 周期对称从面（CCX 中为 slave） |
| `NRIGHT` | θ≈angle 的周期切割面                        | 周期对称主面（master）    |

**几何容差口径**：半径筛选用 `tol_frac × r_out`（默认 1e-4）。gmsh 生成
的表面节点严格落在曲面上（误差 ~1e-15 m），但真实盘型线导入的网格会有
离散误差，1e-4 是兼容两者的折中值；容差过大会把靠近轮缘的内部节点也
算进来，过小在薄壁上会漏节点。
"""
from __future__ import annotations

import math

import numpy as np

from .deck import NodeLoad
from .geom import SectorGeometry, Tenon


# ---------------------------------------------------------------- 半径筛选

def radii(mesh) -> np.ndarray:
    """节点到转轴的径向距离（转轴默认 z 轴）。"""
    x, y = mesh.coords[:, 0], mesh.coords[:, 1]
    return np.hypot(x, y)


def _near(values: np.ndarray, target: float, tol: float) -> np.ndarray:
    return np.abs(values - target) <= tol


def _tol(geo: SectorGeometry, tol_frac: float) -> float:
    return max(float(tol_frac) * geo.r_out, 1e-12)


def bore_nodes(mesh, geo: SectorGeometry, tol_frac: float = 1e-4) -> np.ndarray:
    """轴孔内表面节点（r ≈ r_in）。"""
    return mesh.tags[_near(radii(mesh), geo.r_in, _tol(geo, tol_frac))]


def rim_nodes(mesh, geo: SectorGeometry, tol_frac: float = 1e-4) -> np.ndarray:
    """轮缘外表面节点（r ≈ r_out）。榫头根部半径 < r_out，因此不受榫头影响。"""
    return mesh.tags[_near(radii(mesh), geo.r_out, _tol(geo, tol_frac))]


def tenon_top_nodes(
    mesh, geo: SectorGeometry, tenon: Tenon, tol_frac: float = 1e-4
) -> np.ndarray:
    """榫头顶面节点：r ≈ r_top，且轴向落在榫头区间内。

    注意：顶面是**平面**（x = r_top 的平面），不是圆柱面，所以面上各点到
    转轴的半径并不相同——中部为 r_top，两侧角点为 √(r_top² + (w/2)²)，
    差值约 (w/2)²/(2·r_top)（弦高）。容差必须把这段弦高算进去，否则
    顶面边缘节点会漏掉。
    """
    r = radii(mesh)
    z = mesh.coords[:, 2]
    z0 = 0.5 * (geo.height - tenon.height)
    z1 = z0 + tenon.height
    ztol = max(1e-6 * geo.height, 1e-9)
    sagitta = (0.5 * tenon.w_top) ** 2 / (2.0 * max(tenon.r_top, 1e-9))
    tol = _tol(geo, tol_frac) + sagitta
    mask = (np.abs(r - tenon.r_top) <= tol) \
        & (z >= z0 - ztol) & (z <= z1 + ztol)
    return mesh.tags[mask]


def cut_face_nodes(
    mesh, geo: SectorGeometry, side: str, tol_angle: float = 1e-6
) -> np.ndarray:
    """周期切割面节点：side='left'（θ≈0）或 'right'（θ≈angle）。"""
    x, y = mesh.coords[:, 0], mesh.coords[:, 1]
    r = np.hypot(x, y)
    theta = np.arctan2(y, x)
    if side == "left":
        d = np.abs(theta)
    elif side == "right":
        d = np.abs((theta - geo.angle + math.pi) % (2 * math.pi) - math.pi)
    else:
        raise ValueError("side 只能是 'left' 或 'right'")
    return mesh.tags[(d <= tol_angle) & (r > 1e-9)]


def sector_sets(
    mesh, geo: SectorGeometry, tenon: Tenon = None, tol_frac: float = 1e-4
) -> dict:
    """一次取齐上层要用的五个节点集；缺省榫头时不含 NTENON。"""
    out = {
        "NHOLE": bore_nodes(mesh, geo, tol_frac),
        "NRIM": rim_nodes(mesh, geo, tol_frac),
        "NLEFT": cut_face_nodes(mesh, geo, "left"),
        "NRIGHT": cut_face_nodes(mesh, geo, "right"),
    }
    if tenon is not None:
        out["NTENON"] = tenon_top_nodes(mesh, geo, tenon, tol_frac)
    else:
        out["NTENON"] = np.zeros(0, dtype=np.int64)
    return out


def check_sets(sets: dict, min_count: int = 3) -> list:
    """集合自检：空集/过少节点会直接导致约束或加载失效，必须在上层阻断。"""
    bad = []
    for name in ("NHOLE", "NLEFT", "NRIGHT"):
        if name in sets and np.asarray(sets[name]).size < min_count:
            bad.append("节点集 %s 只有 %d 个节点（< %d），几何或容差有问题"
                       % (name, np.asarray(sets[name]).size, min_count))
    return bad


# ---------------------------------------------------------------- 载荷

def blade_centrifugal_force(mass: float, r_com: float, omega: float) -> float:
    """叶片（或叶身段）离心拉力 F = m·ω²·r_com，单位 N。

    `mass` 为叶片质量 kg，`r_com` 为叶片质心半径 m，`omega` 为角速度 rad/s。
    """
    return float(mass) * omega * omega * float(r_com)


def radial_loads(
    coords: np.ndarray, tags: np.ndarray, force_total: float
) -> list:
    """把总径向力分配到一组节点的 x/y 分量（返回两个 NodeLoad）。

    `*CLOAD` 只认整体坐标分量，方向随节点变化的径向力必须按节点拆成
    x、y 两片。分配规则：先取各节点的径向单位矢量，再整体归一化，使
    **合力大小严格等于 `force_total`**（而不是"N 等分再求和"——节点的
    径向矢量不平行，直接等分会让合力小 1e-6~1e-3 量级）。
    """
    tags = np.asarray(tags, dtype=np.int64)
    if tags.size == 0:
        raise ValueError("radial_loads 的节点集为空，无法加载")
    coords = np.asarray(coords, dtype=float)
    x, y = coords[:, 0], coords[:, 1]
    r = np.hypot(x, y)
    if np.any(r <= 1e-12):
        raise ValueError("节点集里存在位于转轴上的节点，径向方向未定义")
    ux, uy = x / r, y / r
    s = float(np.hypot(ux.sum(), uy.sum()))
    if s <= 1e-12:
        raise ValueError("节点集的径向单位矢量合成为零，无法分配径向力")
    fx = float(force_total) * ux / s
    fy = float(force_total) * uy / s
    return [NodeLoad(tags=tags, dof=1, values=fx),
            NodeLoad(tags=tags, dof=2, values=fy)]


def axial_loads(tags, force_total: float) -> NodeLoad:
    """轴向（z 向）总力均分到节点，用于气动轴向力一类的简化加载。"""
    tags = np.asarray(tags, dtype=np.int64)
    if tags.size == 0:
        raise ValueError("axial_loads 的节点集为空，无法加载")
    share = float(force_total) / float(tags.size)
    return NodeLoad(tags=tags, dof=3, values=np.full(tags.size, share))
