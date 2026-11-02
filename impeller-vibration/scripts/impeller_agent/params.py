"""输入条件处理层：单位体系、材料库、字段规格、结构化参数集合与四类校验。

设计约束（对应总结报告第 2 章）：
  * 语义抽取输出固定模式对象：字段名 / 数值 / 单位 / 来源 / 置信度
  * 校验不通过即阻断计算，不允许以推断值静默替代
  * 缺省推理仅对激励类与阻尼类参数启用，几何与材料类一律不推理
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

# --------------------------------------------------------------------------
# 单位体系：内部一律用 SI（m / kg / Pa / rad/s），显示与录入用工程单位
# --------------------------------------------------------------------------

DIMENSION_OF_UNIT = {
    "mm": "length", "m": "length", "cm": "length",
    "GPa": "stress", "MPa": "stress", "Pa": "stress", "N/mm^2": "stress",
    "kg/m^3": "density", "kg/m3": "density", "g/cm^3": "density",
    "r/min": "speed", "rpm": "speed", "rad/s": "angular",
    "-": "dimensionless", "": "dimensionless", "%": "dimensionless",
    "kN": "force", "N": "force", "kPa": "pressure",
    "℃": "temperature", "°C": "temperature",
    "°": "angle", "deg": "angle", "rad": "angle",
}

UNIT_SCALE = {
    "mm": 1e-3, "cm": 1e-2, "m": 1.0,
    "GPa": 1e9, "MPa": 1e6, "Pa": 1.0, "N/mm^2": 1e6,
    "kg/m^3": 1.0, "kg/m3": 1.0, "g/cm^3": 1e3,
    "r/min": 1.0, "rpm": 1.0,
    "kN": 1e3, "N": 1.0, "kPa": 1e3,
    "℃": 1.0, "°C": 1.0,
    "-": 1.0, "": 1.0, "%": 1.0,
}


def to_si(value: float, unit: str, dimension: str) -> float:
    """把工程单位换算到 SI。转速保持 r/min（求解时再换算），角度保持无量纲。"""
    u = (unit or "-").strip()
    if dimension == "speed":
        if u in ("r/min", "rpm"):
            return value
        if u == "rad/s":
            return value * 60.0 / (2 * math.pi)
        raise ValueError(f"转速单位不可识别：{unit}")
    if dimension == "temperature":
        return value
    if dimension == "angle":
        if u in ("-", "", "rad"):
            return value
        if u in ("deg", "°"):
            return math.radians(value)
        raise ValueError(f"角度单位不可识别：{unit}")
    if u not in UNIT_SCALE:
        raise ValueError(f"单位不可识别：{unit}")
    return value * UNIT_SCALE[u]


def from_si(value: float, unit: str, dimension: str) -> float:
    if dimension == "speed":
        return value
    u = (unit or "-").strip()
    if dimension == "temperature":
        return value
    if dimension == "angle":
        return math.degrees(value) if u in ("deg", "°") else value
    return value / UNIT_SCALE.get(u, 1.0)


# --------------------------------------------------------------------------
# 材料库
# --------------------------------------------------------------------------

MATERIALS: dict[str, dict[str, Any]] = {
    "TC4": {
        "name": "TC4 (Ti-6Al-4V)", "E": 110e9, "rho": 4440.0, "nu": 0.34,
        "damping": 0.002, "allow_stress": 550e6,
        "note": "钛合金，压气机叶片常用；E 随温度下降，400℃ 时约降 8%",
    },
    "TC11": {
        "name": "TC11 (Ti-6.5Al-3.5Mo-1.5Zr-0.3Si)", "E": 123e9, "rho": 4480.0,
        "nu": 0.33, "damping": 0.0025, "allow_stress": 640e6,
        "note": "高温钛合金，可用于压气机后几级",
    },
    "GH4169": {
        "name": "GH4169 (Inconel 718)", "E": 200e9, "rho": 8240.0, "nu": 0.30,
        "damping": 0.0015, "allow_stress": 900e6,
        "note": "镍基高温合金，涡轮与高温端叶轮",
    },
    "GH3044": {
        "name": "GH3044", "E": 190e9, "rho": 8890.0, "nu": 0.31,
        "damping": 0.0018, "allow_stress": 480e6,
        "note": "固溶强化镍基合金",
    },
    "30CrMnSiA": {
        "name": "30CrMnSiA", "E": 196e9, "rho": 7850.0, "nu": 0.30,
        "damping": 0.003, "allow_stress": 835e6,
        "note": "高强度结构钢，轮盘类",
    },
    "2A12": {
        "name": "2A12 (2024 铝)", "E": 70e9, "rho": 2780.0, "nu": 0.33,
        "damping": 0.004, "allow_stress": 320e6,
        "note": "铝合金，仅用于低速或试验件",
    },
}


# --------------------------------------------------------------------------
# 字段规格
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    category: str          # geometry / material / condition / boundary / excitation / solver
    unit: str
    dimension: str
    lo: float | None = None
    hi: float | None = None
    inferable: bool = False       # 是否允许缺省推理（仅激励、阻尼类）
    required: bool = True
    help: str = ""
    integer: bool = False


FIELD_SPECS: list[FieldSpec] = [
    # 几何
    FieldSpec("blade_count", "叶片数", "geometry", "-", "dimensionless", 3, 200, integer=True,
              help="整圈叶片数，决定扇区角与叶片通过频率"),
    FieldSpec("splitter_count", "分流叶片数", "geometry", "-", "dimensionless", 0, 200,
              integer=True, required=False,
              help="分流（短）叶片数；不从图纸给出时按 0 处理。振动模型叶片为全长板，"
                   "分流叶片不单独建模，仅作记录"),
    FieldSpec("root_radius", "叶根半径", "geometry", "mm", "length", 20, 2000,
              help="出口处轮毂半径，即叶根在出口的安装半径；进口叶根半径另见 hub_inlet_radius"),
    FieldSpec("tip_radius", "叶尖半径", "geometry", "mm", "length", 30, 3000,
              help="出口处轮盖半径；与叶根半径之差即出口叶高"),
    FieldSpec("chord_root", "叶根弦长", "geometry", "mm", "length", 2, 400),
    FieldSpec("chord_tip", "叶尖弦长", "geometry", "mm", "length", 2, 400),
    FieldSpec("thick_root", "叶根厚度", "geometry", "mm", "length", 0.3, 80),
    FieldSpec("thick_tip", "叶尖厚度", "geometry", "mm", "length", 0.2, 80),
    FieldSpec("beta2", "出口安装角", "geometry", "°", "angle", 5, 90,
              required=False,
              help="叶片出口处叶型中线与切向的夹角（后弯角 β₂），90° 为径向出口。"
                   "决定叶片展开长度、包角与叶片质量：展开长度 = 子午弧长 / sin β₂。"
                   "缺省取 90°，此时展开面与子午投影重合，与旧版模型完全一致"),
    FieldSpec("bore_radius", "轴孔半径", "geometry", "mm", "length", 3, 1000,
              required=False, help="轮盘中心轴孔半径，作为固支边界"),
    FieldSpec("hub_inlet_radius", "进口轮毂半径", "geometry", "mm", "length", 5, 2000,
              required=False, help="叶根曲线起点半径，缺省时按叶根半径的比例估算"),
    FieldSpec("shroud_inlet_radius", "进口轮盖半径", "geometry", "mm", "length", 5, 3000,
              required=False, help="叶尖曲线起点半径"),
    FieldSpec("axial_length", "子午流道轴向长度", "geometry", "mm", "length", 2, 2000,
              required=False, help="进口到出口的轴向跨度"),
    FieldSpec("disc_thick_bore", "轮盘轴孔厚度", "geometry", "mm", "length", 1, 500,
              required=False, help="轮盘在轴孔处的厚度"),
    FieldSpec("disc_thick_rim", "轮盘外缘厚度", "geometry", "mm", "length", 1, 500,
              required=False, help="轮盘在外缘处的厚度，决定整盘弯曲刚度"),
    # 材料
    FieldSpec("E", "弹性模量", "material", "GPa", "stress", 5, 400),
    FieldSpec("rho", "密度", "material", "kg/m^3", "density", 1000, 20000),
    FieldSpec("nu", "泊松比", "material", "-", "dimensionless", 0.1, 0.49, required=False),
    FieldSpec("damping", "结构阻尼比", "material", "-", "dimensionless", 0.0, 0.2,
              inferable=True, required=False),
    # 工况
    FieldSpec("rpm_rated", "额定转速", "condition", "r/min", "speed", 100, 200000),
    FieldSpec("rpm_min", "最低转速", "condition", "r/min", "speed", 0, 200000, required=False),
    FieldSpec("temp", "工作温度", "condition", "℃", "temperature", -60, 1200, required=False),
    # 边界
    FieldSpec("root_fixity", "叶根约束", "boundary", "-", "dimensionless", required=False),
    # 激励
    FieldSpec("upstream_blades", "上游静子叶片数", "excitation", "-", "dimensionless", 1, 200,
              inferable=False, required=True, integer=True,
              help="上游静子（导叶）叶片数，决定主激励阶次，必须按实际设计值给出"),
    FieldSpec("downstream_blades", "下游静子叶片数", "excitation", "-", "dimensionless", 1, 200,
              inferable=False, required=True, integer=True,
              help="下游静子（扩压器）叶片数，决定主激励阶次，必须按实际设计值给出"),
    FieldSpec("aero_damping", "气动阻尼比", "excitation", "-", "dimensionless", 0.0, 0.1,
              inferable=True, required=False,
              help="缺省时按经验区间 0.001~0.003 取中值并标注为估计"),
    FieldSpec("pressure_amp", "激励压力幅值", "excitation", "kPa", "pressure", 0.0, 500,
              inferable=True, required=False,
              help="用于动应力的绝对量换算，缺省时按经验值估算"),
    # 求解设置
    FieldSpec("n_elem", "分析单元数", "solver", "-", "dimensionless", 10, 400,
              required=False, integer=True),
    FieldSpec("n_modes", "求解阶数", "solver", "-", "dimensionless", 2, 20,
              required=False, integer=True),
    FieldSpec("fsm_limit", "裕度阈值", "solver", "%", "dimensionless", 0.5, 50,
              required=False),
]

SPEC_BY_KEY = {s.key: s for s in FIELD_SPECS}
CATEGORY_LABEL = {
    "geometry": "几何", "material": "材料", "condition": "工况",
    "boundary": "边界", "excitation": "激励", "solver": "求解设置",
}


# --------------------------------------------------------------------------
# 子午型线缺省：缺图纸型线时按出口尺寸比例推算
#
# 比例只在这一处定义，后端 analyze 与前端「几何尺寸」默认值共用，
# 避免界面上预填的数与求解时用的数偷偷不一致。
# 置信度标「缺省」——既不是用户给定，也不是经验推理，须以图纸型线复核。
# --------------------------------------------------------------------------

MERIDIONAL_RATIOS: dict[str, tuple[float, str]] = {
    "hub_inlet_radius": (0.46, "root_radius"),     # × 叶根半径
    "shroud_inlet_radius": (0.39, "tip_radius"),   # × 叶尖半径
    "bore_radius": (0.21, "root_radius"),          # × 叶根半径
    "axial_length": (0.43, "root_radius"),         # × 叶根半径
    "disc_thick_bore": (0.36, "root_radius"),      # × 叶根半径
    "disc_thick_rim": (0.10, "root_radius"),       # × 叶根半径
}
MERIDIONAL_ORDER = list(MERIDIONAL_RATIOS)
DEFAULT_SOURCE = "缺省（按出口尺寸比例推算）"


def meridional_defaults(root_radius_m: float, tip_radius_m: float) -> dict[str, float]:
    """按出口尺寸推算 6 项子午型线的缺省值，返回 {key: mm}。"""
    base = {"root_radius": root_radius_m, "tip_radius": tip_radius_m}
    return {k: round(base[ref] * ratio * 1e3, 2)
            for k, (ratio, ref) in MERIDIONAL_RATIOS.items()}


def meridional_note(key: str) -> str:
    ratio, ref = MERIDIONAL_RATIOS[key]
    which = "叶尖" if ref == "tip_radius" else "叶根"
    return f"未给图纸型线，按 {ratio:g}×{which}半径推算，须以图纸型线替换后复核"


@dataclass
class Param:
    """固定模式的输入字段：数值、单位、来源、置信度。"""
    key: str
    value: float | None
    unit: str
    source: str = "用户给定"
    confidence: str = "确定"     # 确定 / 估计 / 缺省 / 冲突 / 缺失
    candidates: list[dict] = field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "value": self.value,
            "unit": self.unit,
            "source": self.source,
            "confidence": self.confidence,
            "note": self.note,
        }


class ParamSet:
    """结构化参数集合。所有取值经 to_si 后统一为 SI。"""

    def __init__(self) -> None:
        self.items: dict[str, Param] = {}
        self.trace: list[str] = []
        self.material_key: str | None = None

    def apply_material(self, key: str, override: bool = False) -> None:
        """从材料库带入 E / rho / nu / 阻尼，来源标注为材料库。"""
        ref = MATERIALS.get(key)
        if ref is None:
            raise KeyError(f"材料库中无此材料：{key}")
        self.material_key = key
        src = f"材料库（{key}）"
        for k, v in (("E", ref["E"]), ("rho", ref["rho"]),
                     ("nu", ref["nu"]), ("damping", ref["damping"])):
            if override or not self.has(k):
                unit = SPEC_BY_KEY[k].unit
                self.set(k, from_si(v, unit, SPEC_BY_KEY[k].dimension), unit,
                         src, "确定")

    # ---- 构造 -------------------------------------------------------
    def set(self, key: str, value: float, unit: str | None = None,
            source: str = "用户给定", confidence: str = "确定", note: str = "") -> None:
        spec = SPEC_BY_KEY[key]
        u = unit if unit is not None else spec.unit
        self.items[key] = Param(key, value, u, source, confidence, note=note)

    def set_meta(self, key: str, source: str | None = None,
                 confidence: str | None = None, note: str | None = None) -> None:
        if key in self.items:
            if source is not None:
                self.items[key].source = source
            if confidence is not None:
                self.items[key].confidence = confidence
            if note is not None:
                self.items[key].note = note

    def has(self, key: str) -> bool:
        p = self.items.get(key)
        return p is not None and p.value is not None

    # ---- 取值 -------------------------------------------------------
    def si(self, key: str, default: float | None = None) -> float:
        p = self.items.get(key)
        if p is None or p.value is None:
            if default is not None:
                return default
            raise KeyError(f"缺少必需输入：{SPEC_BY_KEY[key].label}")
        spec = SPEC_BY_KEY[key]
        return to_si(float(p.value), p.unit, spec.dimension)

    def raw(self, key: str, default: float | None = None) -> float:
        p = self.items.get(key)
        if p is None or p.value is None:
            if default is not None:
                return default
            raise KeyError(f"缺少必需输入：{SPEC_BY_KEY[key].label}")
        return float(p.value)

    def get(self, key: str, default: float | None = None) -> float | None:
        p = self.items.get(key)
        return None if p is None else p.value

    # ---- 导出 -------------------------------------------------------
    def checklist(self) -> list[dict]:
        rows = []
        for spec in FIELD_SPECS:
            p = self.items.get(spec.key)
            if p is None:
                continue
            rows.append({
                "key": spec.key, "label": spec.label,
                "category": CATEGORY_LABEL[spec.category],
                "value": p.value, "unit": p.unit,
                "source": p.source, "confidence": p.confidence,
                "note": p.note,
            })
        return rows

    def to_payload(self) -> dict:
        payload = {k: v.to_dict() for k, v in self.items.items()}
        if self.material_key:
            payload["_material"] = self.material_key
        return payload

    @classmethod
    def from_payload(cls, payload: dict) -> "ParamSet":
        ps = cls()
        for key, rec in (payload or {}).items():
            if key == "_material":
                ps.material_key = rec
                continue
            if key not in SPEC_BY_KEY:
                continue
            if rec is None:
                continue
            if isinstance(rec, (int, float)):
                ps.set(key, float(rec))
                continue
            val = rec.get("value")
            if val is None or val == "":
                continue
            ps.set(key, float(val), rec.get("unit") or SPEC_BY_KEY[key].unit,
                   rec.get("source") or "用户给定",
                   rec.get("confidence") or "确定",
                   rec.get("note") or "")
        return ps


# --------------------------------------------------------------------------
# 校验：四类规则，任一 error 阻断计算
# --------------------------------------------------------------------------

@dataclass
class Issue:
    level: str        # error / warn / info
    rule: str         # 量纲 / 范围 / 几何自洽 / 参数交叉 / 缺失
    field: str
    message: str

    def to_dict(self) -> dict:
        return {"level": self.level, "rule": self.rule,
                "field": self.field, "message": self.message}


def validate(ps: ParamSet) -> list[Issue]:
    issues: list[Issue] = []

    # 1) 缺失
    for spec in FIELD_SPECS:
        if spec.required and not ps.has(spec.key):
            issues.append(Issue("error", "缺失", spec.label,
                                f"必需输入缺失：{spec.label}，几何与材料类不接受推断，请补充"))

    # 2) 量纲一致性
    for spec in FIELD_SPECS:
        p = ps.items.get(spec.key)
        if p is None or p.value is None:
            continue
        dim = DIMENSION_OF_UNIT.get(p.unit)
        if dim is None:
            issues.append(Issue("error", "量纲", spec.label,
                                f"单位「{p.unit}」不可识别，期望 {spec.unit}"))
        elif dim != spec.dimension and not (spec.dimension == "temperature" and dim == "dimensionless"):
            issues.append(Issue("error", "量纲", spec.label,
                                f"单位「{p.unit}」与物理含义不符（{spec.dimension}），期望 {spec.unit}"))

    # 3) 数值范围
    for spec in FIELD_SPECS:
        p = ps.items.get(spec.key)
        if p is None or p.value is None or spec.lo is None:
            continue
        v = p.value
        if v < spec.lo or (spec.hi is not None and v > spec.hi):
            issues.append(Issue(
                "error", "范围", spec.label,
                f"{spec.label} = {v:g} {p.unit} 超出工程合理区间 "
                f"[{spec.lo:g}, {spec.hi:g}] {spec.unit}，请确认"))

    # 4) 几何自洽
    if ps.has("root_radius") and ps.has("tip_radius"):
        r0, r1 = ps.si("root_radius"), ps.si("tip_radius")
        if r0 >= r1:
            issues.append(Issue("error", "几何自洽", "叶根半径/叶尖半径",
                                f"叶根半径 {r0*1e3:.1f} mm 不小于叶尖半径 {r1*1e3:.1f} mm，"
                                f"叶高为负，几何不成立"))
        elif (r1 - r0) < 1e-3:
            issues.append(Issue("error", "几何自洽", "叶高",
                                f"叶高 {(r1-r0)*1e3:.2f} mm 过小，不足以建立梁模型"))
        else:
            span = (r1 - r0) / r0
            if span < 0.05:
                issues.append(Issue("warn", "几何自洽", "叶高",
                                    f"叶高与叶根半径之比 {span:.3f} 偏小，梁模型的细长假设需复核"))
    for k in ("chord_root", "chord_tip", "thick_root", "thick_tip"):
        if ps.has(k) and ps.si(k) <= 0:
            issues.append(Issue("error", "几何自洽", SPEC_BY_KEY[k].label,
                                f"{SPEC_BY_KEY[k].label} 必须为正"))
    if ps.has("thick_root") and ps.has("thick_tip") and ps.si("thick_tip") > ps.si("thick_root"):
        issues.append(Issue("warn", "几何自洽", "厚度分布",
                            "叶尖厚度大于叶根厚度，与常规叶型相反，请确认"))
    if ps.has("blade_count"):
        n = int(ps.raw("blade_count"))
        if n < 3:
            issues.append(Issue("error", "几何自洽", "叶片数",
                                "叶片数小于 3，循环对称扇区模型不成立"))

    # 4c) 出口安装角：后弯越强，展开长度越长，等角叶型近似与展开面建模的
    #     误差随之放大；β₂ = 90°（径向出口）时展开面与子午投影重合。
    if ps.has("beta2"):
        b2 = ps.si("beta2")                       # rad
        deg = math.degrees(b2)
        if b2 >= math.pi / 2 - 1e-9:
            issues.append(Issue("info", "几何自洽", "出口安装角",
                                "β₂ = 90°，按径向出口叶片处理，叶片展开面与子午投影重合"))
        elif deg < 20.0:
            issues.append(Issue("warn", "几何自洽", "出口安装角",
                                f"β₂ = {deg:.1f}° 属强后弯，叶片展开长度为子午弧长的 "
                                f"{1.0 / math.sin(b2):.2f} 倍；等角叶型（β 沿程取出口值）近似"
                                f"与展开面建模的误差随 β₂ 减小而放大，建议同时给出进口安装角复核"))

    # 4b) 子午型线自洽（叶根是一条沿轮毂型线变化的曲线，不是等半径圆弧）
    if all(ps.has(k) for k in ("hub_inlet_radius", "root_radius")):
        hi, ho = ps.si("hub_inlet_radius"), ps.si("root_radius")
        if hi >= ho:
            issues.append(Issue("error", "几何自洽", "进口/出口轮毂半径",
                                f"进口轮毂半径 {hi*1e3:.1f} mm 不小于出口 {ho*1e3:.1f} mm，"
                                f"子午流道无法从进口展开到出口"))
        elif ho - hi < 5e-3:
            issues.append(Issue("warn", "几何自洽", "叶根半径变化量",
                                f"叶根半径沿子午方向仅变化 {(ho-hi)*1e3:.1f} mm，"
                                f"接近等半径，请确认是否为径向叶轮"))
    if all(ps.has(k) for k in ("shroud_inlet_radius", "tip_radius")):
        si_, so = ps.si("shroud_inlet_radius"), ps.si("tip_radius")
        if si_ >= so:
            issues.append(Issue("error", "几何自洽", "进口/出口轮盖半径",
                                f"进口轮盖半径 {si_*1e3:.1f} mm 不小于出口 {so*1e3:.1f} mm"))
    if ps.has("shroud_inlet_radius") and ps.has("hub_inlet_radius"):
        if ps.si("shroud_inlet_radius") <= ps.si("hub_inlet_radius"):
            issues.append(Issue("error", "几何自洽", "进口叶高",
                                "进口轮盖半径不大于轮毂半径，进口叶高为负"))
    if ps.has("bore_radius") and ps.has("hub_inlet_radius"):
        if ps.si("bore_radius") >= ps.si("hub_inlet_radius"):
            issues.append(Issue("error", "几何自洽", "轴孔半径",
                                f"轴孔半径 {ps.si('bore_radius')*1e3:.1f} mm 不小于进口轮毂半径，"
                                f"轮盘无材料"))
    if ps.has("disc_thick_bore") and ps.has("disc_thick_rim"):
        if ps.si("disc_thick_rim") > ps.si("disc_thick_bore"):
            issues.append(Issue("warn", "几何自洽", "轮盘厚度分布",
                                "轮盘外缘厚度大于轴孔处厚度，与常规轮盘相反，请确认"))
    # 缺省值与「未给出」同等对待：界面上预填了数，但不代表它来自图纸
    for k in MERIDIONAL_ORDER:
        p = ps.items.get(k)
        given = p is not None and p.value is not None
        if given and p.confidence != "缺省":
            continue
        state = "为缺省推算值" if given else "未给出"
        issues.append(Issue("warn", "缺失", SPEC_BY_KEY[k].label,
                            f"{SPEC_BY_KEY[k].label}{state}，按叶根/叶尖半径比例建立子午型线，"
                            f"整盘几何应以图纸型线替换后复核"))

    # 5) 参数交叉：材料参数与材料库比对
    mat_key = ps.material_key
    if mat_key in MATERIALS:
        ref = MATERIALS[mat_key]
        for k, tol in (("E", 0.15), ("rho", 0.10)):
            if ps.has(k):
                got = ps.si(k)
                exp = ref[k]
                dev = abs(got - exp) / exp
                if dev > tol:
                    issues.append(Issue(
                        "warn", "参数交叉", SPEC_BY_KEY[k].label,
                        f"输入 {from_si(got, SPEC_BY_KEY[k].unit, SPEC_BY_KEY[k].dimension):.4g} "
                        f"{SPEC_BY_KEY[k].unit} 与材料库 {mat_key} 的参考值 "
                        f"{from_si(exp, SPEC_BY_KEY[k].unit, SPEC_BY_KEY[k].dimension):.4g} "
                        f"{SPEC_BY_KEY[k].unit} 相差 {dev*100:.1f}%，请裁决以哪个为准"))

    # 6) 冲突候选值
    for key, p in ps.items.items():
        if p.confidence == "冲突" and len(p.candidates) > 1:
            vals = "、".join(f"{c['value']:g} {c['unit']}（{c['source']}）" for c in p.candidates)
            issues.append(Issue("error", "参数交叉", SPEC_BY_KEY[key].label,
                                f"同一字段存在多个来源取值：{vals}，请指定采用值"))

    # 7) 细长比提示（梁模型适用边界）
    if ps.has("thick_root") and ps.has("chord_root"):
        t = ps.si("thick_root")
        L = ps.si("tip_radius") - ps.si("root_radius") if ps.has("tip_radius") else None
        if L:
            sl = L / t
            if sl < 10:
                issues.append(Issue("warn", "适用边界", "叶根长细比",
                                    f"叶根长细比 {sl:.1f} < 10，Euler-Bernoulli 梁假设偏弱，"
                                    f"剪切变形影响可能超过 1%，建议改用壳模型复核"))

    return issues


def blocking(issues: list[Issue]) -> list[Issue]:
    return [i for i in issues if i.level == "error"]
