"""叶盘扇区模型装配（强度/振动共用的唯一入口）。

把"几何 → 网格 → 节点集 → 周期配对"这一串固定动作封装成一个 `BliskModel`，
两个上层技能都只调 `build()`，保证同一个几何永远得到同一份节点集口径。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import cyc, mesh as mesh_mod, parts, stepmodel
from .geom import SectorGeometry, Tenon


@dataclass
class BliskModel:
    geo: SectorGeometry
    tenon: Tenon
    mesh: object                       # mesh.Mesh
    sets: dict                         # {'NHOLE','NRIM','NTENON','NLEFT','NRIGHT'}
    pair: cyc.PairResult
    problems: list = field(default_factory=list)
    has_blades: bool = False           # 叶身是否实体参与（STEP 模式为 True）
    step_meta: dict = field(default_factory=dict)

    # ---- 常用摘要 ----
    @property
    def n_node(self) -> int:
        return self.mesh.n_node

    @property
    def n_elem(self) -> int:
        return self.mesh.n_elem

    @property
    def source(self) -> str:
        return "step" if self.has_blades else "analytic"

    def describe(self) -> dict:
        return {
            "n_node": self.n_node,
            "n_elem": self.n_elem,
            "n_sectors": self.geo.n_sectors,
            "angle_deg": self.geo.angle_deg,
            "pair_ok": self.pair.ok,
            "pair_pairs": self.pair.n_pairs,
            "pair_left": self.pair.n_left,
            "pair_resid": self.pair.max_resid,
            "has_tenon": self.tenon is not None,
            "has_blades": self.has_blades,
            "source": self.source,
            "step": dict(self.step_meta),
            "set_sizes": {k: int(np.asarray(v).size) for k, v in self.sets.items()},
        }


def build(
    geo: SectorGeometry,
    tenon: Tenon = None,
    lc: float = 0.004,
    lc_tenon: float = None,
    workdir: str = ".",
    order: int = 2,
    periodic: bool = True,
    name: str = "blisk",
    step_file: str = None,
    step_info: dict = None,
) -> BliskModel:
    """建扇区网格并取齐节点集。

    `step_file` 非空时改用 STEP 真实叶盘（叶身实体参与，不再使用榫头/等效拉力）；
    否则走参数化等厚扇区。

    周期配对（`cyc.pair_nodes`）与 gmsh 的 `setPeriodic` 用的是同一个
    旋转角与同一个容差口径，两者必须一致；配对不足 100% 时**不阻断建模**，
    但会把问题写进 `problems`，由上层决定是告警还是拒绝出报告。
    """
    if step_file:
        info = step_info or stepmodel.measure(step_file)
        mb = stepmodel.build_sector(
            step_file, lc=lc, lc_blade=lc_tenon, order=order,
            workdir=workdir, periodic=periodic, name=name, info=info,
        )
        sets = parts.sector_sets(mb, geo, None)
        problems = ["几何：%s" % s for s in geo.check()]
        problems += parts.check_sets(sets)
        for w in (info.get("warn"), mb.meta.get("warn")):
            if w:
                problems.append("STEP：%s" % w)
        # 周期配对优先用 gmsh 的映射（含二阶节点，天然一一对应）；
        # 取不到时才回落到坐标 KD 树。
        per = mb.meta.get("periodic_pairs")
        if per:
            pair = cyc.pair_from_tags(mb, per["left"], per["right"], geo.angle)
            # 节点集也以映射为准：*TIE 的从面集合必须是"整个从面"，坐标筛选
            # 会漏掉被高阶优化挪出平面的节点，导致 ccx 限制不全。
            sets["NLEFT"] = np.asarray(per["left"], dtype=np.int64)
            sets["NRIGHT"] = np.asarray(per["right"], dtype=np.int64)
        else:
            pair = cyc.pair_nodes(mb, geo.angle)
        if not pair.ok:
            problems.append(
                "周期配对不完整：%d/%d 对（残差 %.2e m，容差 %.2e m）"
                % (pair.n_pairs, pair.n_left, pair.max_resid, pair.tol))
        return BliskModel(geo=geo, tenon=None, mesh=mb, sets=sets, pair=pair,
                          problems=problems, has_blades=True, step_meta=dict(info))

    mb = mesh_mod.build_sector_ring(
        geo, lc, order=order, workdir=workdir, periodic=periodic,
        tenon=tenon, lc_tenon=lc_tenon, name=name,
    )
    sets = parts.sector_sets(mb, geo, tenon)
    pair = cyc.pair_nodes(mb, geo.angle)

    problems = []
    problems += ["几何：%s" % s for s in geo.check()]
    if tenon is not None:
        problems += ["榫头：%s" % s for s in tenon.check(geo)]
    problems += parts.check_sets(sets)
    if not pair.ok:
        problems.append(
            "周期配对不完整：%d/%d 对（残差 %.2e m，容差 %.2e m）；"
            "两侧切割面节点不足一一对应，周期约束不再等价于整圈结构"
            % (pair.n_pairs, pair.n_left, pair.max_resid, pair.tol))
    return BliskModel(geo=geo, tenon=tenon, mesh=mb, sets=sets, pair=pair,
                      problems=problems)


def nsets_for_deck(model: BliskModel, fix_name: str = "NHOLE",
                   max_tol_frac: float = None) -> dict:
    """写卡用节点集：NLEFT/NRIGHT/NTENON + 去掉切割面节点的固定集。

    手册 7.133（p620）：*TIE 的从属面节点**不允许**再被 *BOUNDARY 约束，
    而轴孔面与 θ≈0 切割面在几何上相交，交线节点同时属于两个集合。
    这里把这批节点从固定集里剔除——它们由周期约束控制，不损失约束完整性。
    """
    sets = dict(model.sets)
    hole = np.asarray(sets.get("NHOLE", np.zeros(0, dtype=np.int64)), dtype=np.int64)
    left = np.asarray(model.pair.left_tags, dtype=np.int64)
    sets[fix_name] = hole[~np.isin(hole, left)]
    return sets


def tenon_force_radius(tenon: Tenon) -> float:
    """榫头加载面的等效作用半径（顶面 + 根部面积加权，梯形近似取中径）。"""
    return 0.5 * (tenon.r_base + tenon.r_top)


def sector_mass(geo: SectorGeometry, tenon: Tenon = None, rho: float = 0.0) -> float:
    """扇区质量（仅用于报告里做量纲估计，不参与求解）。"""
    a = 0.5 * (geo.r_out ** 2 - geo.r_in ** 2) * geo.angle * geo.height
    if tenon is not None:
        a += 0.5 * (tenon.w_base + tenon.w_top) \
            * (tenon.r_top - tenon.r_base) * tenon.height
    return rho * a


def full_disk_mass(geo: SectorGeometry, tenon: Tenon = None, rho: float = 0.0) -> float:
    return sector_mass(geo, tenon, rho) * geo.n_sectors


def omega(rpm: float) -> float:
    return 2.0 * math.pi * float(rpm) / 60.0


def omega2(rpm: float) -> float:
    return omega(rpm) ** 2
