"""STEP 几何导入：实测整圈尺寸 + 单扇区实体网格（周期节点一一对应）。

与参数化"等厚扇区"模型的关系：

* 参数化模型把盘体当等厚回转体，叶身不建模、只用径向拉力代替；
* 本模块直接把 STEP 里的真实叶盘（盘 + 叶身）切成 1/N 扇区，叶身**实体参与**
  求解，离心载荷经 `*DLOAD CENTRIF` 直接作用在叶身上（不再需要等效拉力）。

关键口径：

1. 扇区切割面取在**两叶片之间的间隙**（叶身角向跨度的中点 + 半节距），
   正常情况只穿过盘体；若叶身跨度接近/超过节距，切割面会切到叶身，
   此时用"扇区体积 vs 盘体/N + 单叶体积"做自检并告警。
2. 两侧切割面用 `gmsh.model.mesh.setPeriodic` 强制节点一一对应，再由 CalculiX
   的 `*TIE(CYCLIC SYMMETRY)` 施加周期约束——与参数化模型完全同一套口径。
3. 旋转整圈模型，使扇区落在 θ∈[0, 2π/N]，`parts` 的"θ≈0 / θ≈angle"判定与
   `cyc.pair_nodes` 的旋转配对因此不必改动。
4. 单位：STEP 按 **mm** 建模，导入后实测尺寸统一折算成 SI（m）。
5. 实测尺寸只读 B-rep 顶点（不划网格，约 10 s）；切割前把其余叶片实体删掉，
   只保留"盘 + 1 片叶"，布尔运算从 33 个体降到 2 个体（约 25 s → 1.5 s）。
"""
from __future__ import annotations

import math
import os

import numpy as np

from . import mesh as mesh_mod
from .geom import SectorGeometry

#: 已测量过的 STEP 缓存：{(abspath, mtime, size): dict}
_CACHE: dict = {}

#: 网格尺寸相对 `lc` 的倍数（见 references：STEP 模式下的实测口径）
_SIZE_MAX = 1.5
_SIZE_MIN = 0.7
_SIZE_FACTOR = 2.0


def _key(path: str) -> tuple:
    p = os.path.abspath(path)
    st = os.stat(p)
    return (p, int(st.st_mtime), int(st.st_size))


def _begin(step_path: str):
    import gmsh

    gmsh = mesh_mod._session()
    gmsh.model.add("step")
    gmsh.model.occ.importShapes(os.path.abspath(step_path))
    gmsh.model.occ.synchronize()
    return gmsh


def _volumes(gmsh) -> tuple:
    """返回 (盘体 tag, [叶片 tag])：体积最大的实体视为盘体。"""
    vols = [v[1] for v in gmsh.model.getEntities(3)]
    if not vols:
        raise RuntimeError("STEP 里没有三维实体（只有曲面？）——请先在 CAD 里闭合为实体")
    masses = [(t, gmsh.model.occ.getMass(3, t)) for t in vols]
    disk = max(masses, key=lambda r: r[1])[0]
    blades = [t for t, _ in masses if t != disk]
    return disk, blades


def _boundary_points(gmsh, vol: int) -> np.ndarray:
    """实体 B-rep 顶点坐标（SI，m；STEP 单位按 mm 处理）。"""
    tags = [t for d, t in gmsh.model.getBoundary([(3, vol)], oriented=False,
                                                 recursive=True) if d == 0]
    if not tags:
        bb = gmsh.model.getBoundingBox(3, vol)
        tags = []
    out = []
    for t in tags:
        bb = gmsh.model.getBoundingBox(0, t)
        out.append([bb[0], bb[1], bb[2]])
    return np.asarray(out, dtype=float).reshape(-1, 3) * 1e-3


def measure(step_path: str, cache: bool = True) -> dict:
    """实测 STEP：叶片数、轴孔/轮缘/叶尖半径、轴向厚度、节距与叶身角向跨度（SI）。"""
    k = _key(step_path)
    if cache and k in _CACHE:
        return dict(_CACHE[k])

    gmsh = _begin(step_path)
    try:
        disk, blades = _volumes(gmsh)
        n = len(blades)
        if n < 2:
            raise RuntimeError(
                "STEP 只有 1 个实体，无法按叶片数切扇区。请把每个叶片做成独立实体，"
                "或用参数化模型（不设 step_file）。")

        pd = _boundary_points(gmsh, disk)
        pb = _boundary_points(gmsh, blades[0])
        if pd.size == 0 or pb.size == 0:
            raise RuntimeError("实体没有可用的 B-rep 顶点，无法实测尺寸")
        rd = np.hypot(pd[:, 0], pd[:, 1])
        rb = np.hypot(pb[:, 0], pb[:, 1])
        bb = gmsh.model.getBoundingBox(3, disk)

        c = gmsh.model.occ.getCenterOfMass(3, blades[0])
        c0 = math.degrees(math.atan2(c[1], c[0])) % 360.0
        rel = (np.degrees(np.arctan2(pb[:, 1], pb[:, 0])) % 360.0 - c0
               + 180.0) % 360.0 - 180.0

        pitch = 360.0 / float(n)
        span = float(rel.max() - rel.min())
        info = {
            "n_blades": int(n),
            "r_bore": float(rd.min()),
            "r_rim": float(rd.max()),
            "r_tip": float(rb.max()),
            "height": float((bb[5] - bb[2]) * 1e-3),
            "pitch_deg": float(pitch),
            "blade_span_deg": span,
            "blade_mid_offset_deg": float(0.5 * (rel.min() + rel.max())),
            "blade_center_deg": float(c0),
            "blade_volume": float(gmsh.model.occ.getMass(3, blades[0]) * 1e-9),
            "disk_volume": float(gmsh.model.occ.getMass(3, disk) * 1e-9),
            "step_path": os.path.abspath(step_path),
        }
        if span >= pitch - 1e-6:
            info["warn"] = ("叶身角向跨度 %.2f° ≥ 节距 %.2f°，切割面会切到叶身，"
                            "周期配对不再落在洁净的盘体截面上" % (span, pitch))
        elif pitch - span < 0.2:
            info["warn"] = ("叶身角向跨度 %.2f° 与节距 %.2f° 仅差 %.2f°，切割面"
                            "贴近叶身，网格可能出现薄元" % (span, pitch, pitch - span))
        if cache:
            _CACHE[k] = dict(info)
        return info
    finally:
        gmsh.finalize()


def _face_points(gmsh, face: int) -> np.ndarray:
    """面的 B-rep 顶点（mm）。平面面片的所有顶点都严格落在该平面上，
    因此用"顶点到平面的最大偏差"判平面，比用包围盒角点更可靠（倾斜平面
    的包围盒角点会偏离平面）。"""
    tags = [t for d, t in gmsh.model.getBoundary(
        [(2, face)], oriented=False, recursive=True) if d == 0]
    pts = []
    for t in tags:
        bb = gmsh.model.getBoundingBox(0, t)
        pts.append([bb[0], bb[1]])
    return np.asarray(pts, dtype=float).reshape(-1, 2)


def _faces_in_plane(gmsh, vol: int, angle: float, scale: float) -> dict:
    """按"平面过轴"判据识别两侧切割面（不依赖面心极角，切到叶身也成立）。"""
    tol = 1e-6 * scale
    c, s = math.cos(angle), math.sin(angle)
    out = {"left": [], "right": []}
    for _, tag in gmsh.model.getBoundary([(3, vol)], oriented=False,
                                         recursive=False):
        pts = _face_points(gmsh, tag)
        if pts.shape[0] < 3:
            continue
        if np.max(np.abs(pts[:, 1])) <= tol:                       # 平面 y = 0
            out["left"].append((2, tag))
            continue
        if np.max(np.abs(-s * pts[:, 0] + c * pts[:, 1])) <= tol:  # θ = angle
            out["right"].append((2, tag))
    return out


def _mesh_options(gmsh, lc_mm: float, order: int) -> None:
    """STEP 网格口径：关掉"按点/按曲率/按边"的自动细化，只认 lc 与全局因子。

    实测（turbine_blisk.step，1/32 扇区）：仅靠 lc 无法把网格降到 5 万节点以下，
    薄叶身的短边会强制小单元；`Mesh.MeshSizeFactor=2` 是节点数/精度折中值。

    **`Mesh.OptimizeNetgen` 必须取 0**（gmsh 的 netgen 质量优化）：它在薄叶身 +
    周期面上的表现是**随机崩进程**——实测同一条命令连跑 3 次挂 1 次，报
    `terminate called after throwing an instance of 'std::runtime_error'`
    `what(): Failed to reach critical value in pass 1 for measure(s): ScaledJac`，
    属 gmsh 内部 C++ 异常，Python 侧无法 try/except，只会把整个建模进程带走。
    关掉后由 gmsh 自带优化（`Mesh.Optimize=1`）+ 二阶节点修复（`HighOrderOptimize=1`）
    兜底：实测 5806 节点/2312 单元、minSICN 最小 8.46e-04、负雅可比 0 个、
    扇区体积偏差 2.7e-14、周期配对 932/932，CalculiX 跑通。

    `HighOrderOptimize` 只能取 1（"仅修负雅可比的二阶单元"）：
    实测取 2（全局弹性优化）会把周期面节点挪走，配对从 932/932 掉到 894/932，
    残差超容差，且仍修不好薄叶身。
    """
    for o in ("Mesh.MeshSizeFromPoints", "Mesh.MeshSizeExtendFromBoundary",
              "Mesh.MeshSizeFromCurvature"):
        gmsh.option.setNumber(o, 0)
    gmsh.option.setNumber("Mesh.Optimize", 1)
    gmsh.option.setNumber("Mesh.OptimizeNetgen", 0)
    gmsh.option.setNumber("Mesh.HighOrderOptimize", 1)
    gmsh.option.setNumber("Mesh.MeshSizeFactor", _SIZE_FACTOR)
    gmsh.option.setNumber("Mesh.MeshSizeMax", lc_mm * _SIZE_MAX)
    gmsh.option.setNumber("Mesh.MeshSizeMin", lc_mm * _SIZE_MIN)
    gmsh.option.setNumber("Mesh.ElementOrder", int(order))


def _jacobian_stats(gmsh, dim: int = 3) -> dict:
    """网格雅可比自检（与 CalculiX 的 `nonpositive jacobian` 同一判据）。

    用 `getElementQualities(..., "minSICN")`：gmsh 对所有单元类型（含 C3D10）
    给出**带符号**的最小内切球半径量度，≤0 即单元在该积分点翻转，正是
    CalculiX `e_c3d` 判负雅可比的口径。

    不要用 `getJacobians`：它按积分点返回行列式，对 C3D10 的量纲与
    "每个单元一个值"的假设都不成立，实测会把正常网格误报成百万级坏单元。
    """
    etypes, etags, _ = gmsh.model.mesh.getElements(dim)
    q_all = []
    for et, tags in zip(etypes, etags):
        tags = np.asarray(tags, dtype=np.int64)
        if tags.size == 0:
            continue
        q = np.asarray(gmsh.model.mesh.getElementQualities(tags, "minSICN"),
                       dtype=float)
        if q.size:
            q_all.append(q)
    if not q_all:
        return {"n_bad_jac": 0, "jac_min": None, "jac_p01": None}
    allq = np.concatenate(q_all)
    return {
        "n_bad_jac": int((allq <= 0).sum()),
        "jac_min": float(allq.min()),
        "jac_p01": float(np.percentile(allq, 1)),
    }


def build_sector(
    step_path: str,
    lc: float = 0.003,
    lc_blade: float = None,
    order: int = 2,
    workdir: str = ".",
    name: str = "blisk_step",
    periodic: bool = True,
    info: dict = None,
):
    """把 STEP 切成单扇区并划网格，返回 `mesh.Mesh`（meta 里带实测尺寸）。"""
    info = info or measure(step_path)
    n = int(info["n_blades"])
    angle = 2.0 * math.pi / float(n)
    angle_deg = 360.0 / float(n)
    os.makedirs(workdir, exist_ok=True)

    gmsh = _begin(step_path)
    try:
        disk, blades = _volumes(gmsh)
        keep = blades[0]
        # 只留"盘 + 1 片叶"：布尔运算从 33 个体降到 2 个（实测 65 s → 1.5 s）
        gmsh.model.occ.remove([(3, t) for t in blades[1:]], recursive=True)
        # STEP 按 mm 建模 → 统一缩到 SI（m），网格坐标因此直接是米，
        # 与 `parts` 的半径筛选、`cyc` 的配对残差口径一致
        gmsh.model.occ.dilate([(3, disk), (3, keep)], 0.0, 0.0, 0.0,
                              1e-3, 1e-3, 1e-3)
        gmsh.model.occ.synchronize()

        center = float(info["blade_center_deg"]) + float(info["blade_mid_offset_deg"])
        rot_deg = center - 0.5 * angle_deg
        gmsh.model.occ.rotate([(3, disk), (3, keep)], 0.0, 0.0, 0.0,
                              0.0, 0.0, 1.0, -math.radians(rot_deg))
        gmsh.model.occ.synchronize()

        rt = float(info["r_tip"])                     # m
        bb = gmsh.model.getBoundingBox(3, disk)
        big = 3.0 * rt
        pad = 0.5 * float(lc)
        z0, z1 = bb[2] - pad, bb[5] + pad
        box1 = gmsh.model.occ.addBox(-big, -big, z0, 2.0 * big, big, z1 - z0)
        res, _ = gmsh.model.occ.cut([(3, disk), (3, keep)], [(3, box1)])
        box2 = gmsh.model.occ.addBox(-big, 0.0, z0, 2.0 * big, big, z1 - z0)
        gmsh.model.occ.rotate([(3, box2)], 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, angle)
        res, _ = gmsh.model.occ.cut(res, [(3, box2)])
        if not res:
            raise RuntimeError("切割后没有实体：扇区角或旋转角有误")
        tags = [t for _, t in res]
        # 叶身根部与轮缘圆柱面相切（实测两者都恰好 r=58.000 mm）。用 fuse 并成
        # **单一实体**，交界面不保留内部面：用 fragment 会在这对相切面上生成退化
        # 四面体，CalculiX 直接报 `nonpositive jacobian`（实测）。
        # fuse 若没能并成一个（叶身与盘实际不接触），退回 fragment 保形离散。
        if len(tags) > 1:
            fused, _ = gmsh.model.occ.fuse([(3, tags[0])],
                                          [(3, t) for t in tags[1:]])
            vols = [t for _, t in fused]
            if len(vols) != 1:
                frag, _ = gmsh.model.occ.fragment([(3, vols[0])],
                                                 [(3, t) for t in vols[1:]])
                vols = [t for _, t in frag] or vols
        else:
            vols = tags
        gmsh.model.occ.synchronize()

        expect = float(info["disk_volume"]) / n + float(info["blade_volume"])
        got = sum(gmsh.model.occ.getMass(3, t) for t in vols)
        volume_err = abs(got - expect) / max(expect, 1e-18)

        primary = max(vols, key=lambda t: gmsh.model.occ.getMass(3, t))
        faces = _faces_in_plane(gmsh, primary, angle, rt)
        if not faces["left"] or not faces["right"]:
            raise RuntimeError(
                "未识别到两侧切割面（left=%d, right=%d）；STEP 可能不是绕 z 轴的"
                "回转件，或叶身跨度超过节距"
                % (len(faces["left"]), len(faces["right"])))

        _mesh_options(gmsh, float(lc), order)
        gmsh.model.addPhysicalGroup(3, vols, name="EALL")

        if periodic:
            c, s = math.cos(angle), math.sin(angle)
            mat = [c, -s, 0.0, 0.0, s, c, 0.0, 0.0,
                   0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
            gmsh.model.mesh.setPeriodic(
                2, [t for _, t in faces["right"]],
                [t for _, t in faces["left"]], mat)

        meta = {
            "kind": "step",
            "lc": lc, "order": int(order),
            "angle": angle,
            "periodic": bool(periodic),
            "left_faces": [t for _, t in faces["left"]],
            "right_faces": [t for _, t in faces["right"]],
            "step": dict(info),
            "rot_deg": rot_deg,
            "volume_expected": expect,
            "volume_actual": got,
            "volume_err": float(volume_err),
        }
        # 划网格后做雅可比自检（与 ccx 的 nonpositive jacobian 同一判据）。
        mb = mesh_mod._finish(gmsh, workdir, name, meta)
        stats = _jacobian_stats(gmsh)
        mb.meta.update(stats)
        if stats["n_bad_jac"]:
            mb.meta["warn"] = (
                "%d 个高阶单元存在非正雅可比（最小 %.2e），CalculiX 会报 "
                "nonpositive jacobian；请降低 lc 或清理几何薄缝"
                % (stats["n_bad_jac"], stats["jac_min"] or 0.0))
        # 周期配对以 gmsh 自己的映射为准（`getPeriodicNodes` 逐个列出从面
        # 节点与主面节点）。不要用坐标 KD 树反推：二阶网格的高阶节点会被
        # 边界优化挪动 ≤1e-7 m，坐标最近邻会撞车（实测 661/932 对）。
        pairs = _periodic_pairs(gmsh, [t for _, t in faces["right"]])
        if pairs is not None:
            mb.meta["periodic_pairs"] = pairs
        if volume_err > 0.005:
            _w = (
                "扇区体积 %.4g m³ 与期望 %.4g m³ 相差 %.2f%%：切割面可能切到叶身"
                "（叶身角向跨度 %.2f°/节距 %.2f°），请加密网格或调整叶片建模"
                % (got, expect, volume_err * 100.0,
                   float(info["blade_span_deg"]), float(info["pitch_deg"])))
            mb.meta["warn"] = ((mb.meta.get("warn") + "；") if mb.meta.get("warn") else "") + _w
        return mb
    finally:
        gmsh.finalize()


def _periodic_pairs(gmsh, slave_faces) -> dict:
    """从 gmsh 的周期映射取"主面节点 ↔ 从面节点"（含二阶高阶节点）。

    返回 `{"left": np.ndarray, "right": np.ndarray}`，两个数组按位对应
    （left[i] 绕 z 转 +angle 即 right[i]）。取不到时返回 None，调用方回落到
    坐标 KD 树配对。
    """
    left, right = [], []
    try:
        for t in slave_faces:
            _, nodes, masters, _ = gmsh.model.mesh.getPeriodicNodes(2, t, True)
            if len(nodes) == 0:
                continue
            right.extend(int(v) for v in nodes)
            left.extend(int(v) for v in masters)
    except Exception:
        return None
    if not left:
        return None
    return {"left": np.asarray(left, dtype=np.int64),
            "right": np.asarray(right, dtype=np.int64)}


def geometry(info: dict) -> SectorGeometry:
    """把实测尺寸装进统一的扇区几何抽象（供上层 A 档估算与报告用）。"""
    return SectorGeometry(
        r_in=float(info["r_bore"]), r_out=float(info["r_rim"]),
        height=float(info["height"]), n_sectors=int(info["n_blades"]),
    )
