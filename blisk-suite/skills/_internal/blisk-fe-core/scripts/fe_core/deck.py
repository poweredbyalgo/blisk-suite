"""CalculiX 输入卡组装。

所有关键字口径均对照 CalculiX 2.23 手册（见 references/ccx_keywords.md）。
关键结论：**预应力模态必须把频率步写成 `*STEP,PERTURBATION`**——手册原文
"If the PERTURBATION parameter is used in the *STEP card, the load active in the
last *STATIC step, if any, will be taken as preload. Otherwise, no preload will
be active."（7.63 节）。否则离心刚化不会进刚度矩阵，且不会报错。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import numpy as np


@dataclass
class Material:
    E: float       # Pa
    nu: float      # -
    rho: float     # kg/m³
    name: str = "M1"


@dataclass
class Cload:
    nset: str
    dof: int
    value: float   # 每个节点上的力（N）


@dataclass
class NodeLoad:
    """逐节点集中力（径向叶片拉力这类方向随节点变化时必须用这个）。

    `*CLOAD` 只认整体坐标分量，所以径向力要按节点拆成 x/y 两个分量各写一份。
    """

    tags: np.ndarray      # 节点号
    dof: int              # 1=x, 2=y, 3=z
    values: np.ndarray    # 与 tags 同序，单位 N


@dataclass
class Thermal:
    """温度场：*EXPANSION + *INITIAL CONDITIONS + 步内 *TEMPERATURE。

    `temps` 为 {节点号: 温度 ℃}；参考温度 t_ref 用于初始条件，热应变按
    alpha·(T − t_ref) 计。没有温度数据时上层不得传 Thermal，按"降级"标注。
    """

    alpha: float                  # 线膨胀系数 1/K
    t_ref: float = 20.0           # 参考（无应力）温度 ℃
    temps: dict = field(default_factory=dict)


@dataclass
class StaticCase:
    fix: list = field(default_factory=list)      # [(nset, dof1, dof2)]
    centrif: tuple = None                        # (omega2, (px,py,pz), (nx,ny,nz))
    cload: list = field(default_factory=list)    # [Cload | NodeLoad]
    node_file: tuple = ("U",)
    el_file: tuple = ("S",)
    node_print: str = None                       # NSET 名：写出位移到 .dat（便于校核取点）
    thermal: Thermal = None


@dataclass
class ModalCase:
    n_modes: int = 10
    lower: float = 0.0
    upper: float = 0.0          # 0 表示不设上限
    nd: tuple = None            # (NMIN, NMAX) 仅周期对称可用
    node_file: tuple = ("U",)
    fix: list = field(default_factory=list)   # 纯模态步（无前序静力步）时的约束


@dataclass
class Cyclic:
    n: int
    point: tuple = (0.0, 0.0, 0.0)
    direction: tuple = (0.0, 0.0, 1.0)
    left: str = "NLEFT"
    right: str = "NRIGHT"
    n_graph: int = 1
    name: str = "T1"
    pos_tol: float = None       # None → 不写 POSITION TOLERANCE，用 ccx 默认
                                # （10⁻¹⁰ × 主面平均节点间距）；官方示例写 1. 是
                                # mm 单位下的口径，SI 下直接照抄 1. 会误配节点


def _fmt(v: float) -> str:
    return "%.6g" % float(v)


def _nset_block(name: str, tags) -> str:
    ids = [int(t) for t in tags]
    if not ids:
        return ""
    out = ["*NSET,NSET=%s" % name]
    for i in range(0, len(ids), 12):
        out.append(", ".join(str(t) for t in ids[i:i + 12]))
    return "\n".join(out) + "\n"


def _mesh_block(inp_path: str) -> str:
    """取 gmsh 导出文件里的 *NODE/*ELEMENT/*ELSET，丢掉它自带的 *Heading。"""
    keep = []
    skipping_heading = False
    with open(inp_path, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            s = line.rstrip("\n")
            if s.strip().upper().startswith("*HEADING"):
                skipping_heading = True
                continue
            if skipping_heading:
                if s.strip().startswith("*"):
                    skipping_heading = False
                else:
                    continue
            keep.append(s)
    body = "\n".join(keep).strip() + "\n"
    if "*ELSET" not in body.upper():
        body += "*ELSET,ELSET=EALL,GENERATE\n1,%d,1\n" % _count_elements(body)
    return body


def _count_elements(body: str) -> int:
    in_elem, n = False, 0
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("*"):
            in_elem = s.upper().startswith("*ELEMENT")
            continue
        if in_elem and s and s.split(",")[0].strip().isdigit():
            n += 1
    return n


def write_job(
    out_path: str,
    mesh_inp: str,
    mat: Material,
    *,
    sets=None,
    static: StaticCase = None,
    modal: ModalCase = None,
    cyclic: Cyclic = None,
    title: str = "blisk-fe-core job",
) -> str:
    """组装完整 .inp。返回写入路径。"""
    parts = ["*HEADING\n %s\n" % title]
    parts.append(_mesh_block(mesh_inp))

    for name, tags in (sets or {}).items():
        parts.append(_nset_block(name, tags))

    # 周期对称：*SURFACE(TYPE=NODE) → *TIE → *CYCLIC SYMMETRY MODEL
    if cyclic is not None:
        parts.append("*SURFACE,NAME=left,TYPE=NODE\n%s\n" % cyclic.left)
        parts.append("*SURFACE,NAME=right,TYPE=NODE\n%s\n" % cyclic.right)
        parts.append(
            "*TIE,CYCLIC SYMMETRY%s,NAME=%s\nleft,right\n"
            % ("" if cyclic.pos_tol is None
               else ",POSITION TOLERANCE=%s" % _fmt(cyclic.pos_tol),
               cyclic.name)
        )
        p, d = cyclic.point, cyclic.direction
        parts.append(
            "*CYCLIC SYMMETRY MODEL,N=%d,NGRAPH=%d\n%s,%s,%s,%s,%s,%s\n"
            % (cyclic.n, cyclic.n_graph,
               _fmt(p[0]), _fmt(p[1]), _fmt(p[2]),
               _fmt(d[0]), _fmt(d[1]), _fmt(d[2]))
        )

    parts.append("*MATERIAL,NAME=%s\n*ELASTIC\n%s,%s\n*DENSITY\n%s\n"
                 % (mat.name, _fmt(mat.E), _fmt(mat.nu), _fmt(mat.rho)))
    parts.append("*SOLID SECTION,ELSET=EALL,MATERIAL=%s\n" % mat.name)

    thermal = static.thermal if static is not None else None
    if thermal is not None:
        parts.append("*EXPANSION\n%s\n" % _fmt(thermal.alpha))
        # 初始温度逐节点写（EALL 是单元集，*INITIAL CONDITIONS 要节点集）
        parts.append("*INITIAL CONDITIONS,TYPE=TEMPERATURE\n" + "".join(
            "%d,%s\n" % (int(t), _fmt(thermal.t_ref) if thermal.t_ref else "0.")
            for t in thermal.temps.keys()))

    if static is not None:
        parts.append("*STEP\n*STATIC\n")
        for nset, d1, d2 in static.fix:
            parts.append("*BOUNDARY\n%s,%d,%d\n" % (nset, d1, d2))
        if thermal is not None and thermal.temps:
            parts.append("*TEMPERATURE\n" + "".join(
                "%d,%s\n" % (int(t), _fmt(v)) for t, v in thermal.temps.items()))
        if static.centrif is not None:
            w2, p, d = static.centrif
            parts.append(
                "*DLOAD\nEALL,CENTRIF,%s,%s,%s,%s,%s,%s,%s\n"
                % (_fmt(w2), _fmt(p[0]), _fmt(p[1]), _fmt(p[2]),
                   _fmt(d[0]), _fmt(d[1]), _fmt(d[2]))
            )
        for c in static.cload:
            if isinstance(c, NodeLoad):
                body = "".join("%d,%d,%s\n" % (int(t), c.dof, _fmt(v))
                               for t, v in zip(c.tags, c.values))
            else:
                body = "%s,%d,%s\n" % (c.nset, c.dof, _fmt(c.value))
            parts.append("*CLOAD\n" + body)
        if static.node_print:
            parts.append("*NODE PRINT,NSET=%s,GLOBAL=YES\nU\n" % static.node_print)
        if static.node_file:
            parts.append("*NODE FILE\n%s\n" % ",".join(static.node_file))
        if static.el_file:
            parts.append("*EL FILE\n%s\n" % ",".join(static.el_file))
        parts.append("*END STEP\n")

    modals = ([] if modal is None else
              list(modal) if isinstance(modal, (list, tuple)) else [modal])
    for modal in modals:
        # 有静力步时，频率步必须带 PERTURBATION 才能吃上预应力
        parts.append("*STEP,PERTURBATION\n" if static is not None else "*STEP\n")
        parts.append("*FREQUENCY\n%d,%s,%s\n"
                     % (modal.n_modes, _fmt(modal.lower),
                        _fmt(modal.upper) if modal.upper > 0 else ""))
        if static is None:
            # 纯模态步没有前序静力步承载约束，约束必须写在本步，否则自由-自由
            # 会混进 6 个近零刚体模态（周期对称节径还把它们当有效模态输出）
            for nset, d1, d2 in modal.fix:
                parts.append("*BOUNDARY\n%s,%d,%d\n" % (nset, d1, d2))
        if modal.nd is not None:
            parts.append("*SELECT CYCLIC SYMMETRY MODES,NMIN=%d,NMAX=%d\n"
                         % (modal.nd[0], modal.nd[1]))
        if modal.node_file:
            parts.append("*NODE FILE\n%s\n" % ",".join(modal.node_file))
        parts.append("*END STEP\n")

    text = "\n".join(parts)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return out_path
