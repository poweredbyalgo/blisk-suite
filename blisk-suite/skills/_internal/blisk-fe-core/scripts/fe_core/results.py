"""结果读取：.dat（特征值/位移）与 .frd（节点应力、振型、单元连接）。

.frd 由本模块自己解析，**不依赖 meshio**——meshio 5.3.5 没有 frd 读取器
（`meshio._helpers.extension_to_filetypes` 中不含 `frd`），调用必然失败。

frd 是定宽格式（CalculiX 2.23 实测输出）：

```
    2C                       2788                    <-- 节点块头
 -1         1 0.00000E+00 0.00000E+00 2.00000E-01  <-- 节点号 10 宽 + 坐标 12 宽
    3C                       1497                    <-- 单元块头
 -1         1    6    0    1                        <-- 单元号/类型/组/材料
 -2      1412 ...                                  <-- 连接（10 宽/个，可续行）
    1PSTEP                  1                         <-- 结果步
  100CL  101 ...
 -4  STRESS      6    1                              <-- 数据集：名称/分量数/类型
 -5  SXX ...
 -1         1-1.84103E+06 ...                        <-- 节点号 10 宽 + 值 12 宽
 -3                                                 <-- 块结束
```

值为**定宽 12 且可能首尾相接无空格**（如 `1.92816E+07-1.36592E+06`），
所以数值一律用正则切，不能按空白 split。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np


@dataclass
class EigenMode:
    mode: int
    eigenvalue: float
    freq_hz: float
    freq_rad: float
    nd: int = None          # 周期对称的节径（普通模态为 None）
    step: int = 1           # 第几个频率步（多步 *STEP,PERTURBATION 时用于区分）


_NUM = r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[EeDd][+-]?\d+)?"
_NUM_RE = re.compile(_NUM)
_INT_RE = re.compile(r"[+-]?\d+")

#: frd 单元类型码 → (名称, 节点数)。计算用 C3D10 = 6
FRD_ELEM_TYPES = {
    1: ("hexa8", 8),
    2: ("penta6", 6),
    3: ("tetra4", 4),
    4: ("hexa20", 20),
    5: ("penta15", 15),
    6: ("tetra10", 10),
    7: ("tri3", 3),
    8: ("tri6", 6),
    9: ("quad4", 4),
    10: ("quad8", 8),
    11: ("beam2", 2),
    12: ("beam3", 3),
}


def _tofloat(s: str) -> float:
    return float(s.replace("D", "E").replace("d", "e"))


def parse_eigen(dat_path: str) -> list:
    """解析 .dat 中**全部**频率步的 EIGENVALUE OUTPUT 表。

    两种版式（ccx 2.23 实测）：
    * 普通模态 5 列：`MODE  EIGENVALUE  FREQ-RAD  FREQ-Hz  IMAG`
    * 周期对称 6 列：`ND  MODE  EIGENVALUE  FREQ-RAD  FREQ-Hz  IMAG`
      （表头多一行 NODAL DIAMETER）

    一个 job 里可以连续写多个 `*STEP,PERTURBATION` 频率步（每个节径一步），
    .dat 里就会出现多张同样的表；这里按表逐张解析，并把步序号记在
    `EigenMode.step` 上（1 起）。早期版本只取第一张表，多步时会把后面
    几个节径的结果丢掉。
    """
    with open(dat_path, "r", encoding="utf-8", errors="ignore") as fh:
        text = fh.read()
    chunks = text.split("E I G E N V A L U E")[1:]
    out = []
    for step, chunk in enumerate(chunks, start=1):
        started = False
        n_row = 0
        for line in chunk.splitlines():
            if not started:
                up = line.upper()
                # 表头首行（周期对称时含 "NODAL / MODE NO / EIGENVALUE / FREQUENCY"）
                if "MODE NO" in up and "FREQUENCY" in up:
                    started = True
                continue
            s = line.strip()
            if not s:
                continue
            toks = s.split()
            if not all(re.fullmatch(r"[-+]?(\d+\.?\d*|\.\d+)([EeDd][-+]?\d+)?", t)
                       for t in toks):
                # 表头续行（DIAMETER / REAL PART / (RAD/TIME)）在数据之前，
                # 必须跳过；一旦已经读到数据，非数字行就是表结束（PARTICIPATION
                # FACTORS、EFFECTIVE MODAL MASS 紧跟在后面）
                if n_row:
                    break
                continue
            try:
                if len(toks) == 5:
                    mode, eig, rad, hz = (int(toks[0]), _tofloat(toks[1]),
                                          _tofloat(toks[2]), _tofloat(toks[3]))
                    nd = None
                elif len(toks) == 6:
                    nd, mode, eig, rad, hz = (int(toks[0]), int(toks[1]),
                                              _tofloat(toks[2]), _tofloat(toks[3]),
                                              _tofloat(toks[4]))
                else:
                    break
            except ValueError:
                break
            n_row += 1
            out.append(EigenMode(mode=mode, eigenvalue=eig, freq_rad=rad,
                                 freq_hz=hz, nd=nd, step=step))
    return out


def dedupe_modes(modes: list, rel_tol: float = 1e-4) -> list:
    """去掉周期对称的退化对（前/后行波在静止坐标系频率相同）。

    ccx 的周期对称频率输出会把每个模态给两次（F/B 一对）；转速为零时
    两者频率完全一致，转速不为零时也因未计 Coriolis 而保持简并。去重后
    按 (step, nd, 频率) 排序，便于报告按节径分族。
    """
    seen, out = [], []
    for m in sorted(modes, key=lambda x: (x.step, x.nd if x.nd is not None else -1,
                                          x.freq_hz)):
        key = (m.step, m.nd, round(m.freq_hz / (1.0 + m.freq_hz), 0))
        dup = False
        for s in seen:
            if s[0] == m.step and s[1] == m.nd and \
                    abs(s[2] - m.freq_hz) <= rel_tol * max(abs(m.freq_hz), 1e-9):
                dup = True
                break
        if dup:
            continue
        seen.append((m.step, m.nd, m.freq_hz))
        out.append(m)
    return out


def parse_displacements(dat_path: str, set_name: str = None) -> dict:
    """解析 *NODE PRINT 的位移块 → {node: (ux,uy,uz)}。"""
    with open(dat_path, "r", encoding="utf-8", errors="ignore") as fh:
        lines = fh.readlines()
    out, i = {}, 0
    while i < len(lines):
        line = lines[i]
        if "displacements" in line.lower() and "for set" in line.lower():
            if set_name is None or ("set %s" % set_name) in line:
                i += 1
                while i < len(lines):
                    s = lines[i].strip()
                    if not s:
                        if out:
                            break
                        i += 1
                        continue
                    m = re.match(r"^\s*(\d+)\s+(%s)\s+(%s)\s+(%s)\s*$" % (_NUM, _NUM, _NUM), lines[i])
                    if not m:
                        break
                    out[int(m.group(1))] = (
                        _tofloat(m.group(2)), _tofloat(m.group(3)), _tofloat(m.group(4))
                    )
                    i += 1
                break
        i += 1
    return out


# ---------------------------------------------------------------- frd

@dataclass
class FrdSet:
    """一个结果数据集（对应 frd 里的一段 `-4` 块）。"""

    name: str
    step: int
    components: list
    node_ids: np.ndarray
    values: np.ndarray          # (n_node, n_comp)

    def column(self, comp: str) -> np.ndarray:
        """按分量名取值（大小写不敏感）；找不到抛 KeyError。"""
        up = [c.upper() for c in self.components]
        k = up.index(comp.upper())
        return self.values[:, k]


@dataclass
class Frd:
    node_ids: np.ndarray
    points: np.ndarray          # (n_node,3) 与 node_ids 同序
    elements: list = field(default_factory=list)   # [(type_code, conn (n, m) int)]
    sets: list = field(default_factory=list)       # [FrdSet]

    # -- 便捷检索 --
    def find(self, name: str, step: int = None, occurrence: int = 0) -> FrdSet:
        """按数据集名取块；同一步里同名多块时用 occurrence 区分。"""
        hits = [s for s in self.sets
                if s.name.upper() == name.upper() and (step is None or s.step == step)]
        if not hits:
            raise KeyError("frd 中无数据集 %r（现有：%s）"
                           % (name, sorted({s.name for s in self.sets})))
        if occurrence >= len(hits):
            raise IndexError("数据集 %r 只有 %d 块，取不到第 %d 块"
                             % (name, len(hits), occurrence + 1))
        return hits[occurrence]

    def node_coords(self, node_ids) -> np.ndarray:
        """按节点号取坐标（顺序与输入一致）。缺号抛 KeyError。"""
        ids = np.asarray(node_ids, dtype=np.int64)
        idx = np.searchsorted(self.node_ids, ids)
        idx = np.clip(idx, 0, self.node_ids.size - 1)
        if not np.array_equal(self.node_ids[idx], ids):
            raise KeyError("frd 节点表中缺少部分节点号")
        return self.points[idx]


def _read_block_header(line: str) -> tuple:
    """识别 `    2C` / `    3C` / `    1PSTEP` 这类块头。"""
    s = line.rstrip("\n")
    if len(s) >= 6 and s[4].isdigit() and s[5] == "C":
        return ("block", int(s[4]))
    if s.startswith("    1PSTEP"):
        return ("step", _ints(s))
    return (None, None)


def _ints(text: str) -> list:
    return [int(x) for x in _INT_RE.findall(text)]


def read_frd(path: str) -> Frd:
    """解析 CalculiX 的 .frd（节点、单元、全部结果数据集）。"""
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        lines = fh.readlines()

    node_ids, coords = [], []
    elements = []
    sets = []
    mode = None                 # 'node' | 'elem' | 'result' | None
    step = 0
    cur = None                  # 当前 FrdSet 的临时容器
    pending = None              # 当前单元头 (id, type_code)

    def flush():
        nonlocal cur
        if cur is None:
            return
        ids = np.asarray(cur["ids"], dtype=np.int64)
        vals = (np.asarray(cur["vals"], dtype=float) if cur["vals"]
                else np.zeros((ids.size, 0)))
        if ids.size:
            # frd 的 -4 分量计数可能把派生量（如 DISP 的 ALL）算进去，
            # 而 -1 行实际只写实分量；按实际列数截断，避免列名与数据错位。
            comps = list(cur["comps"])[:vals.shape[1]]
            sets.append(FrdSet(
                name=cur["name"], step=cur["step"],
                components=comps, node_ids=ids, values=vals,
            ))
        cur = None

    for line in lines:
        if not line.strip():
            continue
        head = line[:3]
        key, val = _read_block_header(line)

        if key == "step":
            flush()
            step += 1
            mode = None
            continue
        if key == "block":
            flush()
            mode = "node" if val == 2 else ("elem" if val == 3 else None)
            continue
        if head == " -3":
            flush()
            mode = None
            continue
        if head == " -4":                       # 数据集头
            flush()
            m = re.match(r"\s*-4\s+(\S+)\s+(\d+)\s+(\d+)", line)
            if not m:
                mode = None
                continue
            cur = {"name": m.group(1), "step": step, "comps": [],
                   "ids": [], "vals": []}
            mode = "result"
            continue
        if head == " -5":                       # 分量定义
            m = re.match(r"\s*-5\s+(\S+)", line)
            if m and cur is not None:
                cur["comps"].append(m.group(1))
            continue
        if head == " -1":
            if mode == "node":
                node_ids.append(int(line[3:13]))
                coords.append([_tofloat(x) for x in _NUM_RE.findall(line[13:])[:3]])
            elif mode == "elem":
                ints = _ints(line[3:])
                pending = (ints[0], ints[1]) if len(ints) >= 2 else None
                if pending is not None:
                    elements.append((pending[1], []))
            elif mode == "result" and cur is not None:
                cur["ids"].append(int(line[3:13]))
                cur["vals"].append([_tofloat(x) for x in _NUM_RE.findall(line[13:])])
            continue
        if head == " -2":
            if mode == "elem" and elements:
                elements[-1][1].extend(_ints(line[3:]))
            continue

    flush()

    ids = np.asarray(node_ids, dtype=np.int64)
    pts = np.asarray(coords, dtype=float).reshape(-1, 3)
    order = np.argsort(ids, kind="stable")
    by_code = {}
    for code, conn in elements:
        if conn:
            by_code.setdefault(code, []).append(conn)
    elem_out = [(c, np.asarray(v, dtype=np.int64).reshape(len(v), -1))
                for c, v in sorted(by_code.items())]
    return Frd(node_ids=ids[order], points=pts[order],
               elements=elem_out, sets=sets)


# ---------------------------------------------------------------- 应力

def von_mises(stress: np.ndarray) -> np.ndarray:
    """6 分量（xx,yy,zz,xy,yz,zx）→ von Mises 等效应力。"""
    s = np.asarray(stress, dtype=float)
    if s.ndim == 1:
        s = s.reshape(1, -1)
    if s.shape[1] < 6:
        raise ValueError("应力分量不足 6 个：shape=%s" % (s.shape,))
    sxx, syy, szz, sxy, syz, szx = (s[:, i] for i in range(6))
    return np.sqrt(
        0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2)
        + 3.0 * (sxy ** 2 + syz ** 2 + szx ** 2)
    )


def frd_stress(frd: Frd, step: int = None, occurrence: int = 0):
    """取 STRESS 数据集 → (node_ids, points, stress6, mises)。"""
    s = frd.find("STRESS", step=step, occurrence=occurrence)
    if s.values.shape[1] < 6:
        raise ValueError("STRESS 分量不足 6 个：%s" % (s.components,))
    sig = np.asarray(s.values[:, :6], dtype=float)
    return s.node_ids, frd.node_coords(s.node_ids), sig, von_mises(sig)


def frd_displacements(frd: Frd, step: int = None, occurrence: int = 0):
    """取 DISP 数据集 → (node_ids, points, disp3, 合位移)。"""
    s = frd.find("DISP", step=step, occurrence=occurrence)
    u = np.asarray(s.values[:, :3], dtype=float)
    return s.node_ids, frd.node_coords(s.node_ids), u, np.linalg.norm(u, axis=1)


def nodal_values_at(points: np.ndarray, values: np.ndarray, target: np.ndarray) -> float:
    """取离目标点最近的节点值。"""
    d = np.linalg.norm(points - np.asarray(target, dtype=float).reshape(1, 3), axis=1)
    return float(values[int(np.argmin(d))])


def hoop_stress(sig: np.ndarray, pts: np.ndarray, axis: int = 2) -> np.ndarray:
    """由整体坐标应力张量换算环向（切向）正应力 σθ。

    柱坐标轴向取 `axis`（默认 z = 2），θ 方向单位矢量 e_θ=(-sinθ, cosθ, 0)，
    所以 σθ = n·σ·n，展开后为

        σθ = (σxx·y² + σyy·x² − 2σxy·x·y) / r²

    只在轴线上取点时 r=0，σθ 无定义，结果填 NaN。
    """
    s = np.asarray(sig, dtype=float)
    p = np.asarray(pts, dtype=float)
    if s.ndim == 1:
        s = s.reshape(1, -1)
    a, b = [i for i in range(3) if i != axis][:2]
    xa, xb = p[:, a], p[:, b]
    r2 = xa * xa + xb * xb
    # frd 的 6 分量顺序为 xx,yy,zz,xy,yz,zx，剪切分量按下标对查
    idx = {(0, 1): 3, (0, 2): 5, (1, 2): 4}
    sa, sb = s[:, a], s[:, b]                     # σaa、σbb
    sab = s[:, idx[tuple(sorted((a, b)))]]
    out = np.full(s.shape[0], np.nan)
    ok = r2 > 1e-30
    out[ok] = (sa[ok] * xb[ok] ** 2 + sb[ok] * xa[ok] ** 2
               - 2.0 * sab[ok] * xa[ok] * xb[ok]) / r2[ok]
    return out


def band_mask(points: np.ndarray, r_lo: float, r_hi: float, axis: int = 2) -> np.ndarray:
    """按半径区间选点（r_lo ≤ r ≤ r_hi），用于分区域取峰值应力。"""
    p = np.asarray(points, dtype=float)
    a, b = [i for i in range(3) if i != axis][:2]
    r = np.hypot(p[:, a], p[:, b])
    return (r >= r_lo) & (r <= r_hi)


def peak(values: np.ndarray, points: np.ndarray, mask: np.ndarray = None):
    """在掩码内取峰值 → (最大值, 位置坐标, 节点下标)；掩码为空时返回 None。

    节点下标相对传入数组（与 frd 数据集的 node_ids 同序），上层据此回查节点号。
    """
    v = np.asarray(values, dtype=float)
    if mask is not None:
        v = np.where(mask, v, -np.inf)
    if v.size == 0 or not np.isfinite(v).any():
        return None
    k = int(np.argmax(v))
    return float(v[k]), np.asarray(points, dtype=float)[k], k
