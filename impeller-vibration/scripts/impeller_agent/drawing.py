"""工程图解析层：PDF 工程图 → 候选几何参数（含证据、推导链与置信度）。

设计原则与 params.py 一致：

  * 只做**抽取**与**几何推导**，不做"看图猜"。每一个数都要指回图纸上的原文
    （第几页、什么原文），或指回一条可复算的推导式。
  * 图纸没写的量（叶片厚度、额定转速）不静默填值：要么按几何关系推，
    要么按经验估计并标「估计」，界面上一眼能看出哪些数不是图纸给的。
  * 分流叶片（Z₂）单独记录，不混进 blade_count —— 本模型叶片是全长板，
    扇区角由主叶片数决定；分流叶片未建模这件事必须报出来。

两类图纸都能吃：

  * 带参数表的（示例 离心叶轮工程图1.pdf）：直接读 Z₁ / D₂ / b₂ / D₁ₛ / D₁ₕ / L
  * 只有视图标注的（示例 离心叶轮工程图2.pdf）：从 φ/Ø 标注 + 技术要求的
    文字里抽，按"最大直径 = 出口直径""中心孔 = 轴孔"等显式规则归类，
    置信度降为「估计」，由用户裁决
"""
from __future__ import annotations

import hashlib
import math
import os
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

import numpy as np

try:                                    # PyMuPDF 新版直接叫 pymupdf
    import pymupdf as _mu
except ImportError:                      # 1.22 以前只提供 fitz
    import fitz as _mu  # type: ignore

from .geometry import ImpellerGeometry
from .params import MATERIALS, SPEC_BY_KEY, from_si

# 直径前缀符号（工程图里 φ / Φ / Ø / ⌀ 混用）
DIAM_CHARS = "φΦØ⌀∅Ф"
DIAM_RE = re.compile(r"[%s]\s*([0-9]+(?:\.[0-9]+)?)" % DIAM_CHARS)
NUM_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)")
ANGLE_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*°")

# 图纸「含义」→ 系统语义键。按顺序匹配，先命中先用。
MEANING_RULES: list[tuple[str, str]] = [
    (r"出口叶尖直径|出口直径|外径", "tip_diameter"),
    (r"进口叶尖直径|进口.*叶尖.*直径|叶尖进口直径", "shroud_inlet_diameter"),
    (r"进口叶根直径|进口.*叶根.*直径|进口轮毂直径", "hub_inlet_diameter"),
    (r"出口叶片高度|出口.*叶片高度|叶片出口高度", "outlet_blade_height"),
    (r"轴向总长|轴向长度|轴向宽度|总长", "axial_length"),
    (r"主叶片数|长叶片数|大叶片数", "blade_count"),
    (r"分流叶片数|短叶片数|小叶片数", "splitter_count"),
    (r"进口安装角|进口构造角", "beta1"),
    (r"出口后弯角|出口安装角|出口构造角", "beta2"),
    (r"叶片包角|包角", "wrap_angle"),
    (r"中心孔|轴孔|内孔", "bore_diameter"),
    (r"轮盘厚度|盘厚", "disc_thickness"),
]

# 语义键 → 物理类型：diameter 要除以 2，angle 记度，count 记个数
SEMANTIC_KIND = {
    "tip_diameter": "diameter",
    "shroud_inlet_diameter": "diameter",
    "hub_inlet_diameter": "diameter",
    "bore_diameter": "diameter",
    "outlet_blade_height": "length",
    "axial_length": "length",
    "disc_thickness": "length",
    "blade_count": "count",
    "splitter_count": "count",
    "beta1": "angle",
    "beta2": "angle",
    "wrap_angle": "angle",
}

SEMANTIC_LABEL = {
    "tip_diameter": "出口直径 D₂",
    "shroud_inlet_diameter": "进口叶尖直径 D₁ₛ",
    "hub_inlet_diameter": "进口叶根直径 D₁ₕ",
    "bore_diameter": "中心孔/轴孔",
    "outlet_blade_height": "出口叶片高度 b₂",
    "axial_length": "轴向长度 L",
    "disc_thickness": "轮盘厚度",
    "blade_count": "主叶片数 Z₁",
    "splitter_count": "分流叶片数 Z₂",
    "beta1": "进口安装角 β₁",
    "beta2": "出口后弯角 β₂",
    "wrap_angle": "叶片包角 θ",
}

MATERIAL_PATTERNS = [
    (r"TC4|Ti-6Al-4V|Ti6Al4V", "TC4"),
    (r"TC11", "TC11"),
    (r"GH4169|Inconel\s*718", "GH4169"),
    (r"GH3044", "GH3044"),
    (r"30CrMnSiA", "30CrMnSiA"),
    (r"2A12|2024", "2A12"),
]


# --------------------------------------------------------------------------
# 数据结构
# --------------------------------------------------------------------------

@dataclass
class Evidence:
    """一条可回溯的图纸证据。"""
    kind: str                       # 参数表 / 视图标注 / 技术要求 / 标题栏 / 推导 / 经验
    text: str
    page: int
    bbox: tuple | None = None

    def to_dict(self) -> dict:
        return {"kind": self.kind, "text": self.text, "page": self.page,
                "bbox": [round(v, 1) for v in self.bbox] if self.bbox else None}


@dataclass
class Reading:
    """图纸上读到的一条原始量：符号 + 含义 + 数值 + 出处。"""
    symbol: str
    meaning: str
    semantic: str
    value: float
    unit: str
    evidence: Evidence
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"symbol": self.symbol, "meaning": self.meaning,
                "semantic": self.semantic, "value": self.value,
                "unit": self.unit, "evidence": self.evidence.to_dict(),
                **self.extra}


@dataclass
class Derived:
    """送给系统的候选参数（一个字段一条）。"""
    key: str
    value: float
    unit: str
    source: str
    confidence: str                 # 确定 / 估计 / 缺省
    derivation: str
    evidence: list[Evidence] = field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict:
        return {"key": self.key, "value": round(self.value, 4), "unit": self.unit,
                "source": self.source, "confidence": self.confidence,
                "derivation": self.derivation, "note": self.note,
                "evidence": [e.to_dict() for e in self.evidence]}


# --------------------------------------------------------------------------
# 单页证据提取
# --------------------------------------------------------------------------

def _clean(cell: Any) -> str:
    return re.sub(r"\s+", " ", str(cell or "")).strip()


def _pick_semantic(meaning: str, symbol: str) -> str | None:
    for pat, key in MEANING_RULES:
        if re.search(pat, meaning):
            return key
    # 名称没命中时退一步看符号：D₂ / D2 / b2 / Z1 这类通用写法
    sym = symbol.replace("₂", "2").replace("₁", "1").replace(" ", "")
    table = {"D2": "tip_diameter", "D1s": "shroud_inlet_diameter",
             "D1h": "hub_inlet_diameter", "b2": "outlet_blade_height",
             "L": "axial_length", "Z1": "blade_count", "Z2": "splitter_count"}
    return table.get(sym)


def _numbers_in(value: str) -> list[float]:
    """从单元格里取值：φ150 → 150；φ30H7 → 30；32° → 32；38°/58° → [38, 58]。"""
    if not value:
        return []
    hits = DIAM_RE.findall(value)
    if hits:
        return [float(x) for x in hits]
    hits = NUM_RE.findall(value)
    return [float(x) for x in hits]


def _table_readings(page, pageno: int) -> list[Reading]:
    """识别「代号 / 参数名称 / 数值 / 单位」参数表。"""
    out: list[Reading] = []
    try:
        found = page.find_tables()
    except Exception:
        return out
    for t in getattr(found, "tables", []):
        rows = t.extract()
        if not rows or len(rows) < 3:
            continue
        # 表头定位：含"参数名称"或"代号"的行
        head_i = None
        for i, row in enumerate(rows[:3]):
            joined = " ".join(_clean(c) for c in row)
            if "参数名称" in joined or ("代号" in joined and "数值" in joined):
                head_i = i
                break
        if head_i is None:
            continue
        cols = {"sym": 0, "name": 1, "val": 2, "unit": 3}
        for i, cell in enumerate(rows[head_i]):
            c = _clean(cell)
            if "代号" in c or "符号" in c:
                cols["sym"] = i
            elif "参数名称" in c or "名称" in c:
                cols["name"] = i
            elif "数值" in c:
                cols["val"] = i
            elif "单位" in c:
                cols["unit"] = i
        for row in rows[head_i + 1:]:
            if len(row) <= max(cols.values()):
                continue
            symbol = _clean(row[cols["sym"]])
            name = _clean(row[cols["name"]])
            raw = _clean(row[cols["val"]])
            unit = _clean(row[cols["unit"]])
            if not raw:
                continue
            semantic = _pick_semantic(name, symbol)
            if semantic is None:
                continue
            vals = _numbers_in(raw)
            if not vals:
                continue
            kind = SEMANTIC_KIND[semantic]
            out.append(Reading(
                symbol=symbol or SEMANTIC_LABEL[semantic],
                meaning=name, semantic=semantic, value=vals[0],
                unit="mm" if kind in ("diameter", "length") else
                     ("°" if kind == "angle" else "片"),
                evidence=Evidence("参数表", f"{symbol} {name} {raw} {unit}".strip(),
                                  pageno, tuple(t.bbox)),
                # 一个单元格两个值（如 "38°/58° 根/尖"）时保留全部，value 取第一个
                extra={"values": vals} if len(vals) > 1 else {},
            ))
    return out


def _callout_readings(page, pageno: int, text: str) -> list[Reading]:
    """无参数表时：从视图标注与技术要求的文字里抽。"""
    out: list[Reading] = []

    # 1) 技术要求的成句描述：叶片数
    for pat, sem in ((r"(\d+)\s*片\s*长叶片", "blade_count"),
                     (r"(\d+)\s*片\s*主叶片", "blade_count"),
                     (r"(\d+)\s*片\s*分流叶片", "splitter_count")):
        for m in re.finditer(pat, text):
            out.append(Reading("技", m.group(0), sem, float(m.group(1)), "片",
                               Evidence("技术要求", _ctx(text, m.start(), 30), pageno)))

    # 2) 中心孔 / 轴孔带公差：φ30H7、Ø22H7
    for m in re.finditer(r"(?:中心孔|轴孔|内孔)[^φΦØ⌀]{0,6}[φΦØ⌀]\s*([0-9]+(?:\.[0-9]+)?)", text):
        out.append(Reading("Ø", _ctx(text, m.start(), 12), "bore_diameter",
                           float(m.group(1)), "mm",
                           Evidence("技术要求", _ctx(text, m.start(), 30), pageno)))

    # 3) 视图上的直径标注（全文，带坐标）
    for d in _diameter_marks(page, pageno):
        out.append(d)

    # 4) 图上未带直径前缀的裸尺寸：只列出来给人工判断，不归类
    for d in _loose_dimensions(page, pageno):
        out.append(d)
    return out


def _diameter_marks(page, pageno: int) -> list[Reading]:
    """带坐标的直径标注：从 words 里找 φ/Ø + 数字。

    带公差代号的配合孔（φ30H7、φ22H7）直接判为轴孔 —— H7 是基准孔公差带，
    工程图上只有轴孔会这么标，比"中心孔"三个字更可靠（很多图不写这三个字）。
    """
    out: list[Reading] = []
    for w in page.get_text("words"):
        x0, y0, x1, y1, tok = w[0], w[1], w[2], w[3], w[4]
        m = DIAM_RE.search(tok)
        if not m:
            continue
        ev = Evidence("视图标注", tok, pageno, (x0, y0, x1, y1))
        if re.search(r"[Hh]\d{1,2}\b", tok):
            out.append(Reading("Ø", tok, "bore_diameter", float(m.group(1)), "mm", ev))
            continue
        out.append(Reading("Ø", tok, "_unclassified", float(m.group(1)), "mm", ev,
                           extra={"pos": [round((x0 + x1) / 2, 1), round((y0 + y1) / 2, 1)]}))
    return out


def _loose_dimensions(page, pageno: int) -> list[Reading]:
    """不带 φ/R/° 的裸尺寸（如剖视图上的 50、34）。只记录，不参与合成。"""
    out: list[Reading] = []
    for w in page.get_text("words"):
        x0, y0, x1, y1, tok = w[0], w[1], w[2], w[3], w[4]
        if not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]+)?", tok):
            continue
        v = float(tok)
        if v <= 0 or v > 2000:
            continue
        out.append(Reading("—", tok, "_loose", v, "mm",
                           Evidence("裸尺寸", tok, pageno, (x0, y0, x1, y1)),
                           extra={"pos": [round((x0 + x1) / 2, 1), round((y0 + y1) / 2, 1)]}))
    return out


def _ctx(text: str, pos: int, half: int = 24) -> str:
    a = max(0, pos - half)
    b = min(len(text), pos + half)
    return re.sub(r"\s+", " ", text[a:b]).strip()


def _title_meta(page, text: str) -> dict:
    """标题栏：图号、比例、重量、材料、名称。"""
    meta: dict[str, Any] = {}
    m = re.search(r"(?:图号|图样代号)\s*[:：]?\s*([A-Za-z0-9][A-Za-z0-9\-_.]{3,})", text)
    if m:
        meta["drawing_no"] = m.group(1)
    m = re.search(r"比例\s*[:：]?\s*1\s*[:：]\s*(\d+(?:\.\d+)?)", text)
    if m:
        meta["scale"] = f"1:{m.group(1)}"
    m = re.search(r"重量\s*[:：]?\s*(约\s*)?([0-9.]+)\s*kg", text)
    if m:
        meta["weight_kg"] = float(m.group(2))
    m = re.search(r"额定转速[^0-9]{0,6}([0-9]+(?:\.[0-9]+)?)\s*(?:r\s*/\s*min|rpm)", text)
    if m:
        meta["rpm_rated"] = float(m.group(1))
    for pat, key in MATERIAL_PATTERNS:
        if re.search(pat, text, re.I):
            meta["material"] = key
            break
    m = re.search(r"离\s*心\s*叶\s*轮", text)
    if m:
        meta["title"] = "离心叶轮"
    return meta


# --------------------------------------------------------------------------
# 归类：把散落的直径标注落到语义上
# --------------------------------------------------------------------------

def _classify_diameters(reads: list[Reading]) -> list[Reading]:
    """无参数表时的直径归类（显式规则，全部标「估计」）。

    规则：
      1. 技术要求里点名"中心孔/轴孔"的 → bore
      2. 全部直径里最大的 → 出口直径（离心叶轮最大外径即出口直径）
      3. 其余直径里最小的非中心孔 → 进口叶尖（叶轮进口最小，中心孔通常更小）
      4. 同值多标注合并，只留一条
    """
    unclassified = [r for r in reads if r.semantic == "_unclassified"]
    if not unclassified:
        return reads
    known = {r.semantic for r in reads}
    bore_vals = [r.value for r in reads if r.semantic == "bore_diameter"]

    seen: dict[float, Reading] = {}
    for r in unclassified:
        seen.setdefault(round(r.value, 3), r)
    pool = sorted(seen.items())
    rest = [(v, r) for v, r in pool if not any(abs(v - b) < 1e-6 for b in bore_vals)]

    out = [r for r in reads if r.semantic != "_unclassified"]
    tags: dict[float, str] = {}
    if rest and "tip_diameter" not in known:
        v, r = rest[-1]
        tags[v] = "tip_diameter"
        r.evidence.kind = "视图标注"
    candidates = [(v, r) for v, r in rest if v not in tags]
    if candidates and "shroud_inlet_diameter" not in known:
        v, r = candidates[0]
        tags[v] = "shroud_inlet_diameter"

    for v, r in rest:
        sem = tags.get(v)
        if sem is None:
            continue
        r.semantic = sem
        r.meaning = SEMANTIC_LABEL[sem] + "（按标注位置推断）"
        out.append(r)
    # 剩下的直径只作参考，不参与合成
    for v, r in rest:
        if v not in tags:
            r.semantic = "_extra"
            r.meaning = "未归类直径（仅记录）"
            out.append(r)
    return out


# --------------------------------------------------------------------------
# 合成：语义量 → 系统参数（带推导链）
# --------------------------------------------------------------------------

def _one(reads: Iterable[Reading], semantic: str) -> Reading | None:
    vals = [r for r in reads if r.semantic == semantic]
    if not vals:
        return None
    return vals[0]


def _all(reads: Iterable[Reading], semantic: str) -> list[Reading]:
    return [r for r in reads if r.semantic == semantic]


def _preview_geo(mid: dict) -> ImpellerGeometry:
    """用解析出的半径构造一份型线（供弦长弧长、质量估算用）。

    缺的盘厚按与 agent._fill_geometry 相同的比例补，保证"预览几何"和
    "真正求解用的几何"是同一套假设，不会一个按 0.36 一个按别的。
    """
    root = mid["root_radius"]
    return ImpellerGeometry(
        blade_count=int(mid.get("blade_count", 9)),
        r_bore=mid.get("bore_radius", 0.21 * root) * 1e-3,
        r_hub_in=mid["hub_inlet_radius"] * 1e-3,
        r_hub_out=root * 1e-3,
        r_shroud_in=mid["shroud_inlet_radius"] * 1e-3,
        r_shroud_out=mid["tip_radius"] * 1e-3,
        axial_length=mid["axial_length"] * 1e-3,
        thick_bore=0.36 * root * 1e-3,
        thick_rim=0.10 * root * 1e-3,
        chord_root=0.0, chord_tip=0.0,
        thick_root=min(max(0.06 * root, 4.0), 12.0) * 1e-3,
        thick_tip=min(max(0.02 * mid["tip_radius"], 1.2), 3.0) * 1e-3,
        beta2=math.radians(float(mid.get("beta2", 90.0))),
    )


def _meridional_arc(geo: ImpellerGeometry, which: str, n: int = 400) -> float:
    s = np.linspace(0.0, 1.0, n)
    r, z = (geo.hub(s) if which == "hub" else geo.shroud(s))
    return float(np.sum(np.hypot(np.diff(r), np.diff(z))))


def _estimate_mass(geo: ImpellerGeometry, rho: float, n_blade: int,
                   n_xi: int = 6) -> dict:
    """用子午几何估算转子质量（供与图纸标称重量交叉校验）。

    轮盘：轴对称旋转体 V = 2π∫ r·t(r) dr，t(r) 走 geometry.disc_thick
    叶片：子午面内的板，逐四边形 面积 × 该处厚度，再乘叶片数

    这个值只用来判断"缺省的盘厚/型线是否跑偏"，不进入求解。
    """
    _trapz = getattr(np, "trapezoid", None) or np.trapz

    r = np.linspace(geo.r_bore, geo.r_hub_out, 400)
    v_disc = float(2.0 * math.pi * _trapz(r * geo.disc_thick(r), r))

    root_r = np.linspace(geo.r_hub_in, geo.r_hub_out, 24)
    nodes, quads = geo.blade_mesh(root_r, n_xi)
    # 叶片体积按展开面积算（= 子午投影面积 / sin β₂），β₂ = 90° 时两者相同
    dev = geo.blade_nodes_dev if geo.blade_nodes_dev is not None else nodes
    xi_c = (np.arange(n_xi) + 0.5) / n_xi          # 每条 xi 带的中心
    thick = geo.blade_thick(xi_c)
    v_blade = 0.0
    for qi, q in enumerate(quads):
        p = dev[q]
        x, y = p[:, 0], p[:, 1]
        area = 0.5 * abs(x[0] * (y[1] - y[3]) + x[1] * (y[2] - y[0])
                         + x[2] * (y[3] - y[1]) + x[3] * (y[0] - y[2]))
        v_blade += area * float(thick[qi % n_xi])

    v_total = v_disc + n_blade * v_blade
    return {
        "v_disc_cm3": round(v_disc * 1e6, 1),
        "v_blade_cm3": round(float(n_blade * v_blade) * 1e6, 1),
        "mass_kg": round(float(v_total) * rho, 3),      # V 是 m³，rho 是 kg/m³
    }


def synthesize(reads: list[Reading], meta: dict) -> tuple[list[Derived], list[dict], dict]:
    """把语义量组装成系统参数。返回 (参数, 提示, 中间量)。"""
    params: list[Derived] = []
    issues: list[dict] = []
    mid: dict[str, Any] = {}

    def add(key: str, value: float, unit: str, source: str, conf: str,
            derivation: str, ev: list[Evidence] | None = None, note: str = ""):
        params.append(Derived(key, value, unit, source, conf, derivation, ev or [], note))

    def warn(msg: str, rule: str = "图纸解析"):
        issues.append({"level": "warn", "rule": rule, "field": "工程图", "message": msg})

    def err(msg: str, rule: str = "图纸解析"):
        issues.append({"level": "error", "rule": rule, "field": "工程图", "message": msg})

    # ---- 1. 直径类 → 半径 -----------------------------------------
    tip = _one(reads, "tip_diameter")
    shroud_in = _one(reads, "shroud_inlet_diameter")
    hub_in = _one(reads, "hub_inlet_diameter")
    bore = _one(reads, "bore_diameter")
    b2 = _one(reads, "outlet_blade_height")

    conf_of = lambda r: "确定" if r.evidence.kind == "参数表" else "估计"

    tip_r = hub_r = None
    if tip:
        tip_r = tip.value / 2.0
        mid["tip_radius"] = tip_r
        add("tip_radius", tip_r, "mm", f"图纸 · {tip.evidence.kind} {tip.symbol}".strip(),
            conf_of(tip), f"{tip.value:g} / 2 = {tip_r:g}", [tip.evidence])

    if shroud_in:
        v = shroud_in.value / 2.0
        mid["shroud_inlet_radius"] = v
        add("shroud_inlet_radius", v, "mm",
            f"图纸 · {shroud_in.evidence.kind} {shroud_in.symbol}".strip(),
            conf_of(shroud_in), f"{shroud_in.value:g} / 2 = {v:g}", [shroud_in.evidence])

    if hub_in:
        v = hub_in.value / 2.0
        mid["hub_inlet_radius"] = v
        add("hub_inlet_radius", v, "mm",
            f"图纸 · {hub_in.evidence.kind} {hub_in.symbol}".strip(),
            conf_of(hub_in), f"{hub_in.value:g} / 2 = {v:g}", [hub_in.evidence])

    if bore:
        v = bore.value / 2.0
        mid["bore_radius"] = v
        add("bore_radius", v, "mm", f"图纸 · {bore.evidence.kind} {bore.symbol}".strip(),
            conf_of(bore), f"{bore.value:g} / 2 = {v:g}", [bore.evidence])

    # 出口叶根半径：D₂/2 − b₂（图纸只给出口直径和出口叶片高度）
    if tip_r is not None and b2 is not None:
        hub_r = tip_r - b2.value
        mid["root_radius"] = hub_r
        add("root_radius", hub_r, "mm", "图纸推导（出口直径 − 出口叶片高度）",
            "确定" if conf_of(b2) == "确定" else "估计",
            f"D₂/2 − b₂ = {tip.value:g}/2 − {b2.value:g} = {hub_r:g}",
            [tip.evidence, b2.evidence],
            note="出口叶高 b₂ 为图纸给定值，叶根半径由出口直径扣减得到")
    elif hub_in is not None and tip_r is not None:
        warn("图纸未给出口叶片高度 b₂，出口叶根半径无法由 D₂ 直接扣减，"
             "已回落到进口叶根半径，请确认出口叶高")

    # ---- 2. 轴向长度 ---------------------------------------------
    ax = _one(reads, "axial_length")
    if ax:
        mid["axial_length"] = ax.value
        add("axial_length", ax.value, "mm",
            f"图纸 · {ax.evidence.kind} {ax.symbol}".strip(),
            conf_of(ax), ax.symbol and f"{ax.symbol} = {ax.value:g}" or f"L = {ax.value:g}",
            [ax.evidence])

    # ---- 3. 叶片数 -------------------------------------------------
    z1 = _one(reads, "blade_count")
    z2 = _one(reads, "splitter_count")
    if z1:
        mid["blade_count"] = int(round(z1.value))
        add("blade_count", float(round(z1.value)), "-",
            f"图纸 · {z1.evidence.kind} {z1.symbol}".strip(), conf_of(z1),
            f"{z1.symbol} = {z1.value:g} 片（主叶片）", [z1.evidence],
            note="整圈主叶片数，决定循环对称扇区角 360°/Z₁")
    if z2:
        mid["splitter_count"] = int(round(z2.value))
        add("splitter_count", float(round(z2.value)), "-",
            f"图纸 · {z2.evidence.kind} {z2.symbol}".strip(), conf_of(z2),
            f"{z2.symbol} = {z2.value:g} 片（分流叶片）", [z2.evidence],
            note="分流（短）叶片数：不计入循环对称扇区角 360°/Z₁，"
                 "振动模型不单独建模，仅作记录")
        warn(f"图纸含 {int(round(z2.value))} 片分流叶片（Z₂），本模型叶片为全长板，"
             f"未单独建分流叶片；扇区角仍按主叶片 "
             f"{int(round(z1.value)) if z1 else '?'} 片取，"
             f"分流叶片的质量与刚度贡献未计入振动模态")

    # ---- 3b. 出口安装角（后弯角） ----------------------------------
    # 图纸参数表常给「β₂ 出口后弯角 32°」。该角度是叶片展开面的唯一角度参数：
    # 展开弦长 = 叶根子午弧长 / sin β₂，包角 θ = ∫ds/(r·tan β₂)。
    b2r = _one(reads, "beta2")
    if b2r is not None:
        mid["beta2"] = float(b2r.value)
        add("beta2", float(b2r.value), "°",
            f"图纸 · {b2r.evidence.kind} {b2r.symbol}".strip(), conf_of(b2r),
            f"{b2r.symbol} = {b2r.value:g}°（出口安装角 / 后弯角）", [b2r.evidence],
            note="叶片按展开面建模：展开弦长 = 叶根子午弧长 / sin β₂，"
                 "叶片质量与面内刚度随之修正")
        if b2r.value < 20.0:
            warn(f"出口安装角 β₂ = {b2r.value:g}° 属强后弯，叶片展开长度为子午弧长的 "
                 f"{1.0 / math.sin(math.radians(b2r.value)):.2f} 倍，"
                 f"等角叶型近似（β 沿程取出口值）的误差需复核")
    else:
        warn("图纸未给出口安装角 β₂，将按 90°（径向出口）处理。"
             "后弯叶片若按径向处理，叶片质量偏低、展开长度偏短，叶片阶频率偏高，"
             "请从参数表或三维数模补齐 β₂")
    b1r = _all(reads, "beta1")
    if b1r:
        vals = "、".join(f"{r.value:g}°" for r in b1r)
        issues.append({"level": "info", "rule": "图纸解析", "field": "工程图",
                       "message": f"图纸给出进口安装角 β₁ = {vals}；本模型以出口安装角 β₂ "
                                  f"为唯一叶型角度参数（等角叶型近似），进口角仅作记录"})

    # ---- 4. 材料与额定转速 -----------------------------------------
    if meta.get("material"):
        add("_material", 1.0, "-", f"图纸 · 技术要求 {meta['material']}",
            "确定", "材料牌号直接取自图纸技术要求", [], note=meta["material"])
    if meta.get("rpm_rated"):
        add("rpm_rated", float(meta["rpm_rated"]), "r/min",
            "图纸 · 技术要求（额定转速）", "确定",
            f"技术要求给出额定转速 {meta['rpm_rated']:g} r/min")

    # ---- 5. 图纸未给但计算必需：弦长与厚度 -------------------------
    geo = None
    if all(mid.get(k) for k in ("tip_radius", "root_radius", "shroud_inlet_radius",
                                "hub_inlet_radius", "axial_length")):
        geo = _preview_geo(mid)
        cr = _meridional_arc(geo, "hub") * 1e3
        ct = _meridional_arc(geo, "shroud") * 1e3
        add("chord_root", cr, "mm", "图纸未给 · 几何推导（叶根沿轮毂型线弧长）", "估计",
            f"轮毂型线 (r {mid['hub_inlet_radius']:g}→{mid['root_radius']:g} mm, "
            f"z 0→{mid['axial_length']:g} mm) 数值积分弧长 = {cr:.1f} mm",
            note="叶片在子午面内的弦长，由型线求弧长；真实三维叶片的展开弦长会更长")
        add("chord_tip", ct, "mm", "图纸未给 · 几何推导（叶尖沿轮盖型线弧长）", "估计",
            f"轮盖型线 (r {mid['shroud_inlet_radius']:g}→{mid['tip_radius']:g} mm, "
            f"z 0→{mid['axial_length']:g} mm) 数值积分弧长 = {ct:.1f} mm")

        tr = min(max(0.06 * mid["root_radius"], 4.0), 12.0)
        tt = min(max(0.02 * mid["tip_radius"], 1.2), 3.0)
        add("thick_root", tr, "mm", "图纸未给 · 经验估计", "估计",
            f"0.06 × 叶根半径 {mid['root_radius']:g}，限幅 [4, 12] → {tr:.2f} mm",
            note="叶轮图纸通常只标进排气边圆角，不给厚度；须以三维数模实测替换")
        add("thick_tip", tt, "mm", "图纸未给 · 经验估计", "估计",
            f"0.02 × 叶尖半径 {mid['tip_radius']:g}，限幅 [1.2, 3] → {tt:.2f} mm")
        warn("叶片厚度（叶根/叶尖）图纸未给出，按半径比例经验估计，"
             "会直接影响叶片板的质量与弯曲刚度，须以三维数模或剖视图替换")

    # ---- 6. 与图纸标称重量的交叉校验 -------------------------------
    if geo is not None and meta.get("weight_kg"):
        rho = float(MATERIALS.get(meta.get("material") or "", {}).get("rho", 7850.0))
        mass = _estimate_mass(geo, rho, int(mid.get("blade_count", 9)))
        dev = (mass["mass_kg"] - meta["weight_kg"]) / meta["weight_kg"] * 100.0
        mid["mass_kg"] = mass["mass_kg"]
        mid["mass_dev_pct"] = round(dev, 1)
        mid["mass_parts"] = mass
        detail = (f"轮盘 {mass['v_disc_cm3']:.0f} cm³ + 叶片 {mass['v_blade_cm3']:.0f} cm³，"
                  f"ρ={rho:.0f} kg/m³")
        if abs(dev) > 25:
            warn(f"几何模型估算质量 {mass['mass_kg']:.2f} kg（{detail}），"
                 f"图纸标称 {meta['weight_kg']:.2f} kg，偏差 {dev:+.0f}%。"
                 f"轮盘厚度与子午型线目前是缺省推算值，偏差主要来自盘厚；"
                 f"建议按剖视图补齐 disc_thick_bore / disc_thick_rim 后复算", "交叉校验")
        else:
            issues.append({"level": "info", "rule": "交叉校验", "field": "工程图",
                           "message": f"几何模型估算质量 {mass['mass_kg']:.2f} kg 与图纸标称 "
                                      f"{meta['weight_kg']:.2f} kg 相差 {dev:+.0f}%，"
                                      f"缺省型线量级合理（{detail}）"})

    # ---- 7. 缺口与硬性阻断 -----------------------------------------
    missing = [k for k in ("tip_radius", "root_radius", "shroud_inlet_radius",
                           "hub_inlet_radius", "axial_length", "blade_count")
               if not mid.get(k)]
    if missing:
        label = {"tip_radius": "出口直径 D₂", "root_radius": "出口叶根半径（D₂ 与 b₂）",
                 "shroud_inlet_radius": "进口叶尖直径 D₁ₛ",
                 "hub_inlet_radius": "进口叶根直径 D₁ₕ",
                 "axial_length": "轴向长度 L", "blade_count": "主叶片数 Z₁"}
        err("图纸未解析出：" + "、".join(label[k] for k in missing) +
            "。这些量不接受推断，请在参数表补齐或换更完整的图纸")

    if not mid.get("bore_radius"):
        warn("图纸未给中心孔直径，轴孔半径将按 0.21×叶根半径缺省")
    if not ax:
        warn("图纸未解析出轴向长度，子午流道将按 0.43×叶根半径缺省")

    return params, issues, mid


# --------------------------------------------------------------------------
# 对外入口
# --------------------------------------------------------------------------

def parse_pdf(path: str, preview_dir: str | None = None,
              dpi: int = 130) -> dict:
    """解析一份工程图 PDF，返回候选参数 + 证据 + 提示。

    不会抛异常给上层：读不了就返回 ok=False 与原因。
    """
    if not os.path.isfile(path):
        return {"ok": False, "error": f"文件不存在：{path}"}
    try:
        doc = _mu.open(path)
    except Exception as exc:
        return {"ok": False, "error": f"无法打开 PDF：{exc}"}

    stem = hashlib.sha1(os.path.abspath(path).encode("utf-8")).hexdigest()[:12]
    pages: list[dict] = []
    readings: list[Reading] = []
    meta: dict[str, Any] = {}
    texts: list[str] = []

    for pno in range(doc.page_count):
        page = doc[pno]
        text = page.get_text()
        texts.append(text)
        if pno == 0:
            meta.update(_title_meta(page, text))

        readings.extend(_table_readings(page, pno + 1))
        readings.extend(_callout_readings(page, pno + 1, text))

        entry = {"page": pno + 1, "width": round(page.rect.width, 1),
                 "height": round(page.rect.height, 1),
                 "chars": len(text), "drawings": len(page.get_drawings()),
                 "images": len(page.get_images())}
        if preview_dir:
            os.makedirs(preview_dir, exist_ok=True)
            png = os.path.abspath(os.path.join(preview_dir, f"{stem}_p{pno + 1}.png"))
            if not os.path.isfile(png):
                page.get_pixmap(dpi=dpi).save(png)
            entry["preview"] = png
        pages.append(entry)

    full_text = "\n".join(texts)
    # 扫描件：没有文本层、只有位图
    if not re.sub(r"\s", "", full_text) and any(p["images"] for p in pages):
        doc.close()
        return {"ok": False, "error": "该 PDF 为扫描件（无文本层），需 OCR 后才能解析几何参数；"
                                      "本层不做图像识别", "pages": pages, "meta": meta}

    reads = _classify_diameters(readings)
    params, issues, mid = synthesize(reads, meta)
    doc.close()

    return {
        "ok": True,
        "file": os.path.basename(path),
        "stem": stem,
        "meta": meta,
        "pages": pages,
        "readings": [r.to_dict() for r in reads],
        "params": [p.to_dict() for p in params],
        "issues": issues,
        "intermediate": {k: round(float(v), 3) if isinstance(v, (int, float)) else v
                         for k, v in mid.items()},
    }


def to_payload(result: dict) -> dict:
    """把解析结果转成 ParamSet.from_payload 能吃的字典（供「应用到参数」用）。

    材料牌号会连带把材料库的 E / ρ / ν 一起带进 payload —— 否则只给一个
    `_material` 字符串，跑分析时会因缺 E、ρ 被校验层直接挡下来。
    """
    payload: dict[str, Any] = {}
    mat: str | None = None
    for p in result.get("params", []):
        key = p["key"]
        if key == "_material":
            mat = p.get("note") or None
            continue
        payload[key] = {"value": p["value"], "unit": p["unit"],
                        "source": p["source"], "confidence": p["confidence"],
                        "note": (p.get("derivation") or "")[:120]}

    if mat:
        payload["_material"] = mat
        ref = MATERIALS.get(mat)
        if ref:
            for k in ("E", "rho", "nu", "damping"):
                spec = SPEC_BY_KEY[k]
                payload[k] = {
                    "value": round(from_si(ref[k], spec.unit, spec.dimension), 4),
                    "unit": spec.unit, "source": f"材料库（{mat}）", "confidence": "确定",
                }
    return payload
