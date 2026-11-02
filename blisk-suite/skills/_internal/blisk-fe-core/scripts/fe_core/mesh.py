"""gmsh 网格构建与 CalculiX/Abaqus .inp 导出。

只做三件事：建几何 → 划分二阶四面体 → 导出 .inp 并回传节点坐标。
不使用 gmsh 的 Abaqus 写出以外的中间格式，避免节点/单元号与顺序二次转换。
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field

import numpy as np

from .geom import BarGeometry, SectorGeometry, Tenon


@dataclass
class Mesh:
    """网格回执：.inp 路径 + 节点表（供周期配对与后处理取点）。"""

    inp_path: str
    tags: np.ndarray                    # (n,) 节点号（.inp 中的编号）
    coords: np.ndarray                  # (n,3) 坐标（SI, m）
    n_elem: int
    elset: str = "EALL"
    meta: dict = field(default_factory=dict)
    elem_ids: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))

    @property
    def n_node(self) -> int:
        return int(self.tags.size)


def _session():
    """初始化 gmsh（静默终端输出）。调用方负责 finalize。"""
    import gmsh

    gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("Mesh.SaveAll", 0)
    return gmsh


def _parse_inp(path: str) -> tuple:
    """从导出的 .inp 里取实际节点号/单元号（gmsh 可能重编号，不能假设 1..N）。"""
    node_tags, elem_tags = [], []
    block = None
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            s = line.strip()
            if not s:
                continue
            if s.startswith("*"):
                up = s.upper()
                if up.startswith("*NODE"):
                    block = "node"
                elif up.startswith("*ELEMENT"):
                    block = "elem"
                else:
                    block = None
                continue
            first = s.split(",")[0].strip()
            if block == "node" and first.lstrip("-").isdigit():
                node_tags.append(int(first))
            elif block == "elem" and first.lstrip("-").isdigit():
                elem_tags.append(int(first))
    return np.asarray(node_tags, dtype=np.int64), np.asarray(elem_tags, dtype=np.int64)


def _finish(gmsh, workdir: str, name: str, meta: dict) -> Mesh:
    gmsh.model.occ.synchronize()
    gmsh.model.mesh.generate(3)
    path = os.path.join(workdir, name + ".inp")
    gmsh.write(path)
    tags, coords, _ = gmsh.model.mesh.getNodes()
    node_tags, elem_tags = _parse_inp(path)
    return Mesh(
        inp_path=path,
        tags=np.asarray(tags, dtype=np.int64),
        coords=np.asarray(coords, dtype=float).reshape(-1, 3),
        n_elem=int(elem_tags.size),
        meta=meta,
        elem_ids=elem_tags,
    )


def _common_options(gmsh, lc: float, order: int) -> None:
    gmsh.option.setNumber("Mesh.MeshSizeMax", lc)
    gmsh.option.setNumber("Mesh.MeshSizeMin", lc * 0.3)
    gmsh.option.setNumber("Mesh.ElementOrder", int(order))
    gmsh.option.setNumber("Mesh.Optimize", 1)
    gmsh.option.setNumber("Mesh.OptimizeNetgen", 1)


def build_bar(
    bar: BarGeometry,
    lc: float,
    order: int = 2,
    workdir: str = ".",
) -> Mesh:
    """长方体：轴向沿 z，截面 w×d（校核用）。"""
    os.makedirs(workdir, exist_ok=True)
    gmsh = _session()
    try:
        gmsh.model.add("bar")
        vol = gmsh.model.occ.addBox(0.0, 0.0, 0.0, bar.width, bar.depth, bar.length)
        gmsh.model.occ.synchronize()
        _common_options(gmsh, lc, order)
        gmsh.model.addPhysicalGroup(3, [vol], name="EALL")
        return _finish(gmsh, workdir, "bar", {"kind": "bar", "lc": lc})
    finally:
        gmsh.finalize()


def _annulus(gmsh, geo: SectorGeometry):
    """整环实体（360°），返回 volume tag。"""
    outer = gmsh.model.occ.addCylinder(
        0, 0, 0, 0, 0, geo.height, geo.r_out
    )
    inner = gmsh.model.occ.addCylinder(
        0, 0, 0, 0, 0, geo.height, geo.r_in
    )
    cut, _ = gmsh.model.occ.cut([(3, outer)], [(3, inner)])
    return cut[0][1]


def build_full_ring(
    geo: SectorGeometry, lc: float, order: int = 2, workdir: str = "."
) -> Mesh:
    """整环 360°：用于与扇区周期解的独立对照。"""
    os.makedirs(workdir, exist_ok=True)
    gmsh = _session()
    try:
        gmsh.model.add("ring")
        vol = _annulus(gmsh, geo)
        gmsh.model.occ.synchronize()
        _common_options(gmsh, lc, order)
        gmsh.model.addPhysicalGroup(3, [vol], name="EALL")
        return _finish(gmsh, workdir, "ring", {"kind": "ring", "lc": lc})
    finally:
        gmsh.finalize()


def _tenon_prism(gmsh, tenon: Tenon, geo: SectorGeometry, mid_angle: float) -> int:
    """在 θ=mid_angle 处生成梯形截面棱柱（r–θ 面内梯形，沿 z 拉伸），返回体积 tag。

    OCC 没有 addPolygon，梯形用 addCurveLoop + addPlaneSurface + extrude 构造。
    棱柱在轴向上居中放置，长度 tenon.height ≤ geo.height。
    """
    z0 = 0.5 * (geo.height - tenon.height)
    rb, rt = tenon.r_base, tenon.r_top
    wb, wt = 0.5 * tenon.w_base, 0.5 * tenon.w_top
    p = [
        gmsh.model.occ.addPoint(rb, -wb, z0),
        gmsh.model.occ.addPoint(rb, wb, z0),
        gmsh.model.occ.addPoint(rt, wt, z0),
        gmsh.model.occ.addPoint(rt, -wt, z0),
    ]
    lines = [gmsh.model.occ.addLine(p[i], p[(i + 1) % 4]) for i in range(4)]
    loop = gmsh.model.occ.addCurveLoop(lines)
    surf = gmsh.model.occ.addPlaneSurface([loop])
    ext = gmsh.model.occ.extrude([(2, surf)], 0.0, 0.0, tenon.height)
    # extrude 返回的表里混有顶面(2)等实体，必须按维度挑出体(3)
    vol = [t for d, t in ext if d == 3][0]
    gmsh.model.occ.rotate([(3, vol)], 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, mid_angle)
    return vol


def _refine_tenon(gmsh, tenon: Tenon, geo: SectorGeometry, lc_tenon: float,
                  lc: float) -> None:
    """榫头区域局部加密（Box 尺寸场）。不加会因榫头薄而只有一两层单元。"""
    z0 = 0.5 * (geo.height - tenon.height)
    # 取四个角点旋转后的包围盒（θ 方向用 ±(w/2)/r 的极角近似）
    mid = 0.5 * geo.angle
    pts = []
    for r, w in ((tenon.r_base, 0.5 * tenon.w_base), (tenon.r_top, 0.5 * tenon.w_top)):
        for s in (-1, 1):
            d = s * math.atan2(w, r)
            pts.append((r * math.cos(mid + d), r * math.sin(mid + d)))
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    pad = 2.0 * lc
    f = gmsh.model.mesh.field.add("Box")
    gmsh.model.mesh.field.setNumber(f, "VIn", lc_tenon)
    gmsh.model.mesh.field.setNumber(f, "VOut", lc)
    gmsh.model.mesh.field.setNumber(f, "XMin", min(xs) - pad)
    gmsh.model.mesh.field.setNumber(f, "XMax", max(xs) + pad)
    gmsh.model.mesh.field.setNumber(f, "YMin", min(ys) - pad)
    gmsh.model.mesh.field.setNumber(f, "YMax", max(ys) + pad)
    gmsh.model.mesh.field.setNumber(f, "ZMin", z0 - pad)
    gmsh.model.mesh.field.setNumber(f, "ZMax", z0 + tenon.height + pad)
    gmsh.model.mesh.field.setNumber(f, "Thickness", 0.0)
    gmsh.model.mesh.field.setAsBackgroundMesh(f)
    gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
    gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 0)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)


def _cut_faces(gmsh, vol: int, angle: float) -> dict:
    """按面心极角识别两侧切割面（θ≈0 与 θ≈angle）。

    OCC 可能把切割面拆成多块，故返回列表。带榫头时再做一次轴向跨度筛选：
    榫头侧面的面心极角远离 0/angle，但为避免窄扇区误配，只保留贯穿整个
    轴向高度的平面（切割面必然从 z 底到 z 顶）。
    """
    out = {"left": [], "right": []}
    zb = gmsh.model.getBoundingBox(3, vol)
    z_lo, z_hi = zb[2], zb[5]
    z_tol = 1e-9 + 1e-3 * (z_hi - z_lo)
    bnd = gmsh.model.getBoundary([(3, vol)], oriented=False, recursive=False)
    for _, tag in bnd:
        c = gmsh.model.occ.getCenterOfMass(2, tag)
        theta = math.atan2(c[1], c[0])
        for key, target in (("left", 0.0), ("right", angle)):
            d = abs((theta - target + math.pi) % (2 * math.pi) - math.pi)
            if d >= 1e-3:
                continue
            bb = gmsh.model.getBoundingBox(2, tag)
            if bb[2] > z_lo + z_tol or bb[5] < z_hi - z_tol:
                continue        # 不贯穿轴向 → 不是切割面（榫头侧面等）
            out[key].append((2, tag))
    return out


def build_sector_ring(
    geo: SectorGeometry,
    lc: float,
    order: int = 2,
    workdir: str = ".",
    periodic: bool = True,
    tenon: Tenon = None,
    lc_tenon: float = None,
    name: str = "sector",
) -> Mesh:
    """扇区环：切除 360° 环后保留 0~angle 的扇区；tenon 不为空时先融合榫头。

    periodic=True 时用 gmsh 的 setPeriodic 强制两侧切割面节点一一对应
    （旋转为线性变换，可直接写成 4×4 仿射矩阵）。

    榫头放在扇区中位角（θ=angle/2）处，作为叶片拉力的加载面；它与轮缘之间
    是**融合**（绑定），不做接触/摩擦/滑移，报告须声明此适用边界。
    """
    if tenon is not None:
        bad = tenon.check(geo)
        if bad:
            raise ValueError("榫头几何不合法：\n  " + "\n  ".join(bad))
    os.makedirs(workdir, exist_ok=True)
    gmsh = _session()
    try:
        gmsh.model.add(name)
        vol = _annulus(gmsh, geo)
        if tenon is not None:
            tp = _tenon_prism(gmsh, tenon, geo, 0.5 * geo.angle)
            fused, _ = gmsh.model.occ.fuse([(3, vol)], [(3, tp)])
            vol = fused[0][1]
        big = 3.0 * geo.r_out
        # 第一步：切掉 y<0 半空间（保留 θ∈[0,180°]）
        box1 = gmsh.model.occ.addBox(-big, -big, -1.0, 2 * big, big, geo.height + 2.0)
        vol, _ = gmsh.model.occ.cut([(3, vol)], [(3, box1)])
        vol = vol[0][1]
        # 第二步：切掉 θ>angle 的楔形（把 y≥0 半空间绕 z 转 +angle）
        box2 = gmsh.model.occ.addBox(-big, 0.0, -1.0, 2 * big, big, geo.height + 2.0)
        gmsh.model.occ.rotate([(3, box2)], 0, 0, 0, 0, 0, 1, geo.angle)
        vol, _ = gmsh.model.occ.cut([(3, vol)], [(3, box2)])
        vol = vol[0][1]
        gmsh.model.occ.synchronize()

        faces = _cut_faces(gmsh, vol, geo.angle)
        if not faces["left"] or not faces["right"]:
            raise RuntimeError(
                "未识别到两侧切割面（left=%d, right=%d）"
                % (len(faces["left"]), len(faces["right"]))
            )

        _common_options(gmsh, lc, order)
        if tenon is not None:
            _refine_tenon(gmsh, tenon, geo, lc_tenon or lc / 3.0, lc)
        gmsh.model.addPhysicalGroup(3, [vol], name="EALL")

        meta = {
            "kind": "sector",
            "lc": lc,
            "angle": geo.angle,
            "periodic": bool(periodic),
            "left_faces": [t for _, t in faces["left"]],
            "right_faces": [t for _, t in faces["right"]],
            "tenon": None if tenon is None else {
                "r_base": tenon.r_base, "r_top": tenon.r_top,
                "w_base": tenon.w_base, "w_top": tenon.w_top,
                "height": tenon.height,
            },
        }

        if periodic:
            c, s = math.cos(geo.angle), math.sin(geo.angle)
            mat = [c, -s, 0.0, 0.0, s, c, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
            gmsh.model.mesh.setPeriodic(
                2, [t for _, t in faces["right"]], [t for _, t in faces["left"]],
                mat,
            )
        return _finish(gmsh, workdir, name, meta)
    finally:
        gmsh.finalize()
