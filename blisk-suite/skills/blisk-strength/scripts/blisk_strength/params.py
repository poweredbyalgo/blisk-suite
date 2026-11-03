"""输入参数层：字段规格、材料库、三档置信度、几何与载荷换算。

口径与 `impeller-vibration` 一致：每个字段都带 `{value, unit, source,
confidence}`，置信度只有三档 **确定 / 估计 / 缺省**。缺省值的来源一律写
"缺省"，绝不允许把预置值冒充成"图纸"或"用户给定"。
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field

from .core import require_core

CONF_LEVELS = ("确定", "估计", "缺省")

# ---------------------------------------------------------------- 材料库
# E / ρ / ν / 线膨胀系数 α 为常用参考值；`allow` 是**许用应力缺省值**
# （不是屈服强度），只作为判据兜底，必须按材料规范与设计手册核定后再用。
MATERIALS = {
    "TC4": {
        "name": "TC4 (Ti-6Al-4V)", "E": 110e9, "rho": 4440.0, "nu": 0.34,
        "alpha": 8.6e-6, "allow": 550e6,
        "note": "钛合金，压气机盘/叶片常用；400℃ 时 E 约降 8%",
    },
    "TC11": {
        "name": "TC11 (Ti-6.5Al-3.5Mo-1.5Zr-0.3Si)", "E": 123e9, "rho": 4480.0,
        "nu": 0.33, "alpha": 9.0e-6, "allow": 640e6,
        "note": "高温钛合金，可用于压气机后几级",
    },
    "GH4169": {
        "name": "GH4169 (Inconel 718)", "E": 200e9, "rho": 8240.0, "nu": 0.30,
        "alpha": 17.5e-6, "allow": 900e6,
        "note": "镍基高温合金，涡轮盘/叶片常用",
    },
    "GH3044": {
        "name": "GH3044", "E": 190e9, "rho": 8890.0, "nu": 0.31,
        "alpha": 16.0e-6, "allow": 480e6,
        "note": "固溶强化镍基合金，高温承力件",
    },
    "30CrMnSiA": {
        "name": "30CrMnSiA", "E": 196e9, "rho": 7850.0, "nu": 0.30,
        "alpha": 11.5e-6, "allow": 835e6,
        "note": "高强度结构钢，轮盘类",
    },
    "2A12": {
        "name": "2A12 (2024 铝)", "E": 70e9, "rho": 2780.0, "nu": 0.33,
        "alpha": 6.5e-6, "allow": 320e6,
        "note": "铝合金，仅低速或试验件",
    },
}


@dataclass
class Param:
    key: str
    label: str
    value: object
    unit: str
    source: str = "缺省"
    confidence: str = "缺省"
    note: str = ""

    def as_dict(self) -> dict:
        return {"value": self.value, "unit": self.unit,
                "source": self.source, "confidence": self.confidence}


#: 字段规格：key -> (标签, 单位, 缺省值, 缺省说明)
SPECS = {
    # ---- 几何 ----
    "step_file": ("STEP 几何文件（空=参数化扇区）", "-", None,
                  "缺省：用参数化等厚扇区（叶身不建模，叶片拉力等效施加）"),
    "n_blades": ("叶片数（= 扇区数）", "-", 48, "缺省：整圈均布"),
    "r_bore": ("轴孔半径", "m", 0.040, "缺省：按盘类典型件"),
    "r_rim": ("轮缘半径", "m", 0.150, "缺省：按盘类典型件"),
    "height": ("轮盘轴向厚度", "m", 0.040, "缺省：按盘类典型件"),
    "has_tenon": ("是否带榫头", "-", True, "缺省：带榫头（按用户要求）"),
    "tenon_r_base": ("榫头根部半径", "m", 0.140, "缺省：取轮缘内侧 10 mm"),
    "tenon_r_top": ("榫头顶部半径", "m", 0.165, "缺省：轮缘外 15 mm"),
    "tenon_w_base": ("榫头根部周向宽度", "m", 0.014, "缺省：按扇区弧长 75%"),
    "tenon_w_top": ("榫头顶部周向宽度", "m", 0.010, "缺省：燕尾收窄 30%"),
    "tenon_height": ("榫头轴向长度", "m", 0.024, "缺省：盘厚的 60%"),
    # ---- 网格 ----
    "lc": ("盘体网格尺寸", "m", 0.006, "缺省：按扇区弧长的 1/2 取"),
    "lc_tenon": ("榫头网格尺寸", "m", 0.002, "缺省：lc 的 1/3"),
    "conv_lc": ("网格敏感性校核的第二套 lc（空=不做）", "m", None,
                "缺省：不做；给了则再建一套该尺寸的网格重跑工况矩阵，"
                "报告给出评定值随网格的变化（叶根相切线这类奇异点必须看这一项）"),
    # ---- 材料 ----
    "material": ("材料牌号", "-", "GH4169", "缺省：镍基高温合金"),
    "sigma_allow": ("许用应力（判据用）", "Pa", None, "缺省：取材料库 allow 值"),
    "sigma_y": ("屈服强度 σ0.2（判据用）", "Pa", None, "缺省：未知，不参与评定"),
    "sigma_b": ("抗拉强度 σb（判据用）", "Pa", None, "缺省：未知，不参与评定"),
    "alpha_override": ("线膨胀系数（覆盖材料库）", "1/K", None, "缺省：取材料库值"),
    # ---- 工况 ----
    "rpm_rated": ("额定转速", "r/min", 15000.0, "缺省：按典型涡轮盘"),
    "overspeed_factor": ("超转倍数", "-", 1.15, "缺省：型号规范常见 1.15"),
    "blade_mass": ("单个叶片质量", "kg", 0.060, "缺省：按典型叶片估算"),
    "blade_r_com": ("叶片质心半径", "m", 0.200, "缺省：轮缘外 50 mm"),
    "temp_bore": ("轮毂温度", "℃", None, "缺省：无温度场 → 降级使用"),
    "temp_rim": ("轮缘温度", "℃", None, "缺省：无温度场 → 降级使用"),
    "t_ref": ("无应力参考温度", "℃", 20.0, "缺省：装配状态 20℃"),
}

#: 必填（无缺省可用即阻断）的字段
REQUIRED = ("n_blades", "r_bore", "r_rim", "height", "material", "rpm_rated")


class Inputs:
    """一组带来源与置信度的输入。"""

    def __init__(self):
        self.p: dict = {}
        for k, (label, unit, default, note) in SPECS.items():
            self.p[k] = Param(k, label, default, unit, "缺省", "缺省", note)
        self.step: dict = None        # STEP 实测结果缓存（见 _ensure_step）

    # ---------- 读写 ----------
    def __getitem__(self, key):
        return self.p[key].value

    def __setitem__(self, key, value):
        self.set(key, value)

    def set(self, key, value, source="用户给定", confidence="确定"):
        if key not in self.p:
            raise KeyError("未知字段 %r（可用：%s）" % (key, ", ".join(sorted(self.p))))
        self.p[key].value = value
        self.p[key].source = source
        self.p[key].confidence = confidence

    def _derive(self, key, value, source, confidence):
        """由其它字段换算出的值（例如 rpm → ω），来源写清楚。"""
        self.set(key, value, source, confidence)

    # ---------- 派生 ----------
    @property
    def omega(self) -> float:
        return 2.0 * math.pi * float(self["rpm_rated"]) / 60.0

    @property
    def omega2(self) -> float:
        return self.omega ** 2

    @property
    def material(self) -> dict:
        key = self["material"]
        if key not in MATERIALS:
            raise KeyError("材料库无 %r（可用：%s）" % (key, ", ".join(MATERIALS)))
        m = dict(MATERIALS[key])
        m["key"] = key
        if self["alpha_override"] is not None:
            m["alpha"] = float(self["alpha_override"])
        if self["sigma_allow"] is not None:
            m["allow"] = float(self["sigma_allow"])
        return m

    def _ensure_step(self) -> dict:
        """STEP 模式：实测整圈尺寸并覆盖几何字段（来源写"STEP 实测"，置信度确定）。

        叶身是实体，离心载荷直接由 `*DLOAD CENTRIF` 作用在叶身上，不需要榫头
        加载面与等效拉力，因此 has_tenon 强制为 False，榫头参数标"不适用"。
        """
        path = self["step_file"]
        if not path:
            return {}
        if self.step is not None:
            return self.step
        require_core()
        from fe_core import stepmodel
        info = stepmodel.measure(path)
        self.step = info
        src = "STEP 实测"          # 文件名单独在 step_file 一行，来源列不必重复
        for key, val in (("n_blades", info["n_blades"]), ("r_bore", info["r_bore"]),
                         ("r_rim", info["r_rim"]), ("height", info["height"])):
            self.set(key, val, src, "确定")
        self.set("has_tenon", False, src, "确定")
        for k in ("tenon_r_base", "tenon_r_top", "tenon_w_base", "tenon_w_top",
                  "tenon_height", "blade_mass", "blade_r_com"):
            self.p[k].source = "不适用（实体）"
            self.p[k].confidence = "确定"
        return info

    def geometry(self):
        require_core()
        from fe_core.geom import SectorGeometry
        self._ensure_step()
        return SectorGeometry(
            r_in=float(self["r_bore"]), r_out=float(self["r_rim"]),
            height=float(self["height"]), n_sectors=int(self["n_blades"]),
        )

    def tenon(self):
        require_core()
        from fe_core.geom import Tenon
        if not bool(self["has_tenon"]):
            return None
        return Tenon(
            r_base=float(self["tenon_r_base"]), r_top=float(self["tenon_r_top"]),
            w_base=float(self["tenon_w_base"]), w_top=float(self["tenon_w_top"]),
            height=float(self["tenon_height"]),
        )

    def blade_force(self, rpm: float = None) -> float:
        """单叶片离心拉力 F = m·ω²·r_com（N）。"""
        rpm = float(rpm if rpm is not None else self["rpm_rated"])
        w = 2.0 * math.pi * rpm / 60.0
        return float(self["blade_mass"]) * w * w * float(self["blade_r_com"])

    def temperature(self):
        """返回 (t_ref, profile) 或 None；profile 为 r → ℃ 的函数。

        只有给了轮缘/轮毂温度才建温度场；只给一个值时按均匀温度处理，
        并在置信度上标"估计"（梯度未知）。
        """
        tb, tr = self["temp_bore"], self["temp_rim"]
        if tb is None and tr is None:
            return None
        t_ref = float(self["t_ref"]) if self["t_ref"] is not None else 20.0
        rb, rr = float(self["r_bore"]), float(self["r_rim"])
        if tb is None:
            tb = tr
        if tr is None:
            tr = tb
        tb, tr = float(tb), float(tr)

        def profile(r):
            if rr <= rb:
                return tr
            x = (r - rb) / (rr - rb)
            x = min(max(x, 0.0), 1.5)      # 允许榫头区按线性外延
            return tb + (tr - tb) * x

        return t_ref, profile

    def has_thermal(self) -> bool:
        return self.temperature() is not None

    # ---------- 校验 ----------
    def validate(self) -> list:
        bad = []
        for k, (label, unit, default, note) in SPECS.items():
            if k in REQUIRED and self.p[k].value is None:
                bad.append("%s（%s）缺失且无缺省值" % (label, k))
        if self["step_file"]:
            try:
                self._ensure_step()
            except Exception as e:
                bad.append("STEP 几何导入失败：%s" % e)
                return bad
        try:
            geo = self.geometry()
            bad += geo.check()
            ten = self.tenon()
            if ten is not None:
                bad += ten.check(geo)
        except Exception as e:
            bad.append("几何构造失败：%s" % e)
            return bad
        if float(self["rpm_rated"]) <= 0:
            bad.append("额定转速必须 > 0")
        if float(self["overspeed_factor"]) <= 1.0:
            bad.append("超转倍数必须 > 1")
        if bool(self["has_tenon"]) and float(self["blade_mass"]) <= 0:
            bad.append("带榫头时叶片质量必须 > 0（否则拉力为 0）")
        if float(self["blade_r_com"]) < float(self["r_rim"]):
            bad.append("叶片质心半径（%.4g m）必须 ≥ 轮缘半径（%.4g m）"
                       % (float(self["blade_r_com"]), float(self["r_rim"])))
        if float(self["lc"]) <= 0 or float(self["lc_tenon"]) <= 0:
            bad.append("网格尺寸必须 > 0")
        if float(self["lc"]) > 0.5 * (float(self["r_rim"]) - float(self["r_bore"])):
            bad.append("网格尺寸 %.4g m 超过盘体径向厚度的一半，单元过粗"
                       % float(self["lc"]))
        return bad

    # ---------- 序列化 ----------
    def to_json(self) -> dict:
        return {k: v.as_dict() for k, v in self.p.items()}

    def save(self, path: str) -> str:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_json(), fh, ensure_ascii=False, indent=2)
        return path

    def load(self, path: str) -> "Inputs":
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        for k, v in data.items():
            if k not in self.p:
                continue
            if isinstance(v, dict):
                self.set(k, v.get("value"), v.get("source", "用户给定"),
                         v.get("confidence", "确定"))
            else:
                self.set(k, v)
        if "_material" in data:            # 兼容 impeller 版的材料写法
            self.set("material", data["_material"])
        return self

    def rows(self) -> list:
        """报告用的输入清单（字段、取值、单位、来源、置信度）。"""
        out = []
        for k, p in self.p.items():
            unit = p.unit
            v = p.value
            if v is None:
                txt = "—"
            elif isinstance(v, bool):
                txt = "是" if v else "否"
            elif isinstance(v, float):
                if unit == "m":                    # 长度统一按 mm 显示，与正文一致
                    txt, unit = "%.4g" % (v * 1e3), "mm"
                else:
                    txt = "%.6g" % v
            else:
                txt = str(v)
                if txt.lower().endswith((".step", ".stp")):
                    txt = os.path.basename(txt.replace("\\", "/"))   # 表格放不下整条路径
            if p.source.startswith("不适用"):     # 不参与本模型计算的字段不显示缺省值
                txt, unit = "—", "—"
            out.append([p.label, txt, unit, p.source, p.confidence])
        return out

    def defaulting(self) -> list:
        """所有仍为缺省/估计的字段，报告里必须原样列出。"""
        return [[p.label, p.source, p.confidence] for p in self.p.values()
                if p.confidence != "确定"]

    def capped_conclusion(self, verdict: str) -> str:
        """按输入完整度封顶结论等级。

        无温度场时材料性能与热应力都未评估，即便静强度全部通过，
        结论也只能是"降级使用"（用户决策 3）。
        """
        if not self.has_thermal() and verdict == "通过":
            return "降级使用"
        return verdict
