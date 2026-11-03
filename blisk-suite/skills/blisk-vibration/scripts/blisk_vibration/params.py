"""输入参数层（振动）：字段规格、材料库、三档置信度、激励阶次与转速点。

口径与 `blisk-strength` / `impeller-vibration` 一致：每个字段都带
`{value, unit, source, confidence}`，置信度只有 **确定 / 估计 / 缺省** 三档，
缺省值来源一律写"缺省"，绝不冒充"图纸"或"用户给定"。

两条硬口径（来自 impeller-vibration，必须照搬）：

1. **上下游静子叶片数必须由用户给出**，不允许按"叶片数 + 1"之类经验估算；
   缺这两项时直接阻断，不用缺省值兜底。
2. 低阶谐波 1/2/3 是固定来源（不平衡、不对中），与静子叶片数一起构成激励阶次。
"""
from __future__ import annotations

import json
import math
import os

from .core import require_core

CONF_LEVELS = ("确定", "估计", "缺省")

#: 振动分析只用到 E / ρ / ν / α；`allow` 仅供报告里引用（不参与振动判据）
MATERIALS = {
    "TC4": {
        "name": "TC4 (Ti-6Al-4V)", "E": 110e9, "rho": 4440.0, "nu": 0.34,
        "alpha": 8.6e-6, "note": "钛合金，压气机盘/叶片常用；400℃ 时 E 约降 8%",
    },
    "TC11": {
        "name": "TC11 (Ti-6.5Al-3.5Mo-1.5Zr-0.3Si)", "E": 123e9, "rho": 4480.0,
        "nu": 0.33, "alpha": 9.0e-6, "note": "高温钛合金，可用于压气机后几级",
    },
    "GH4169": {
        "name": "GH4169 (Inconel 718)", "E": 200e9, "rho": 8240.0, "nu": 0.30,
        "alpha": 17.5e-6, "note": "镍基高温合金，涡轮盘/叶片常用",
    },
    "GH3044": {
        "name": "GH3044", "E": 190e9, "rho": 8890.0, "nu": 0.31,
        "alpha": 16.0e-6, "note": "固溶强化镍基合金，高温承力件",
    },
    "30CrMnSiA": {
        "name": "30CrMnSiA", "E": 196e9, "rho": 7850.0, "nu": 0.30,
        "alpha": 11.5e-6, "note": "高强度结构钢，轮盘类",
    },
    "2A12": {
        "name": "2A12 (2024 铝)", "E": 70e9, "rho": 2780.0, "nu": 0.33,
        "alpha": 6.5e-6, "note": "铝合金，仅低速或试验件",
    },
}


class Param:
    """带来源与置信度的单值。"""

    __slots__ = ("key", "label", "value", "unit", "source", "confidence", "note")

    def __init__(self, key, label, value, unit, source="缺省",
                 confidence="缺省", note=""):
        self.key, self.label, self.value = key, label, value
        self.unit, self.source = unit, source
        self.confidence, self.note = confidence, note

    def as_dict(self) -> dict:
        return {"value": self.value, "unit": self.unit,
                "source": self.source, "confidence": self.confidence}


#: 字段规格：key -> (标签, 单位, 缺省值, 缺省说明)
SPECS = {
    # ---- 几何（与强度技能同口径）----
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
    # ---- 材料 ----
    "material": ("材料牌号", "-", "GH4169", "缺省：镍基高温合金"),
    "alpha_override": ("线膨胀系数（覆盖材料库）", "1/K", None, "缺省：取材料库值"),
    # ---- 转速与模态 ----
    "rpm_rated": ("额定转速", "r/min", 15000.0, "缺省：按典型涡轮盘"),
    "rpm_points": ("频率求解转速点（× 额定）", "-", [0.0, 1.0, 1.15],
                   "缺省：静止 / 额定 / 超转三点，用于拟合 f²(ω²)"),
    "nd_max": ("最大节径数", "-", 4, "缺省：覆盖前 5 个节径族"),
    "auto_nd": ("自动扩展节径上限", "-", True,
                "缺省：激励阶次的有效节径超出 nd_max 时自动扩展，代价是求解步数增加"),
    "n_modes_per_nd": ("每个节径的模态数", "-", 3,
                       "缺省：每族取最低 3 阶（ccx 输出前后行波对，实际请求 2×）"),
    "write_mode_shapes": ("写出振型（.frd 体积大）", "-", False,
                          "缺省：只取频率，不写振型"),
    # ---- 载荷（预应力）----
    "include_blade_pull": ("计叶片离心拉力", "-", True,
                           "缺省：榫头承受叶片离心力，作为预应力"),
    "blade_mass": ("单个叶片质量", "kg", 0.060, "缺省：按典型叶片估算"),
    "blade_r_com": ("叶片质心半径", "m", 0.200, "缺省：轮缘外 50 mm"),
    "temp_bore": ("轮毂温度", "℃", None, "缺省：无温度场 → 降级使用"),
    "temp_rim": ("轮缘温度", "℃", None, "缺省：无温度场 → 降级使用"),
    "t_ref": ("无应力参考温度", "℃", 20.0, "缺省：装配状态 20℃"),
    # ---- 激励（硬口径：必须用户给定）----
    "eo_upstream": ("上游静子叶片数（EO）", "-", None,
                    "必填：缺省不允许估算"),
    "eo_downstream": ("下游静子叶片数（EO）", "-", None,
                      "必填：缺省不允许估算"),
    "eo_harmonics": ("低阶谐波阶次", "-", [1, 2, 3],
                     "缺省：不平衡/不对中引起的 1/2/3 阶"),
    "rpm_op_band_pct": ("工作转速带（±%）", "%", 5.0,
                        "缺省：±5% 常驻转速带；须按设计点核定"),
}

#: 必填（无缺省可用即阻断）
REQUIRED = ("n_blades", "r_bore", "r_rim", "height", "material", "rpm_rated",
            "eo_upstream", "eo_downstream")


class Inputs:
    def __init__(self):
        self.p: dict = {}
        for k, (label, unit, default, note) in SPECS.items():
            # 可变缺省（列表）必须深拷贝，否则实例之间会串值
            if isinstance(default, list):
                default = list(default)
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

    # ---------- 派生 ----------
    @property
    def omega(self) -> float:
        return 2.0 * math.pi * float(self["rpm_rated"]) / 60.0

    @property
    def material(self) -> dict:
        key = self["material"]
        if key not in MATERIALS:
            raise KeyError("材料库无 %r（可用：%s）" % (key, ", ".join(MATERIALS)))
        m = dict(MATERIALS[key])
        m["key"] = key
        if self["alpha_override"] is not None:
            m["alpha"] = float(self["alpha_override"])
        return m

    def _ensure_step(self) -> dict:
        """STEP 模式：实测整圈尺寸并覆盖几何字段（来源写"STEP 实测"，置信度确定）。

        叶身是实体，离心载荷与离心刚化直接作用在叶身上，因此不需要榫头加载面
        与等效叶片拉力：has_tenon / include_blade_pull 强制为 False。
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
        self.set("include_blade_pull", False, src, "确定")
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

    def speeds(self) -> list:
        """转速点（r/min），按倍数因子换算后升序去重。

        与字段 `rpm_points` 的区别：字段存的是**倍数因子**（0.0 / 1.0 / 1.15），
        这里换算成实际转速，供求解与报告使用。
        """
        rated = float(self["rpm_rated"])
        vals = []
        for f in (self["rpm_points"] or []):
            v = round(rated * float(f), 6)
            if all(abs(v - u) > 1e-9 for u in vals):
                vals.append(v)
        return sorted(vals)

    @property
    def nd_limit(self) -> int:
        """允许的最大节径数：整圈 N 个扇区时 nd ≤ N/2。"""
        return int(self["n_blades"]) // 2

    def temperature(self):
        """返回 (t_ref, profile) 或 None；profile 为 r → ℃ 的函数。"""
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

    def excitations(self) -> list:
        """激励阶次表 → [{eo, source}]（升序、同阶次合并来源）。"""
        src = {}
        for eo in (self["eo_harmonics"] or []):
            src.setdefault(int(eo), []).append("低阶谐波")
        up, down = self["eo_upstream"], self["eo_downstream"]
        if up is not None:
            src.setdefault(int(up), []).append("上游静子")
        if down is not None:
            if up is not None and int(up) == int(down):
                # 同一阶次只写一条来源，避免报告里出现重复行
                src[int(down)] = ["上下游静子"]
            else:
                src.setdefault(int(down), []).append("下游静子")
        out = []
        for eo in sorted(src):
            out.append({"eo": eo, "source": " + ".join(src[eo])})
        return out

    def op_band(self) -> tuple:
        """工作转速带 (rpm_lo, rpm_hi)。"""
        rated = float(self["rpm_rated"])
        band = float(self["rpm_op_band_pct"]) / 100.0
        return rated * (1.0 - band), rated * (1.0 + band)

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

        n = int(self["n_blades"])
        if float(self["rpm_rated"]) <= 0:
            bad.append("额定转速必须 > 0")
        pts = self.speeds()
        if len(pts) < 2:
            bad.append("转速点至少需要 2 个不同值（用于拟合 f²-ω²）")
        elif min(pts) < 0:
            bad.append("转速点不得为负")
        if not any(abs(p - float(self["rpm_rated"])) < 1e-6 for p in pts):
            bad.append("转速点必须包含额定转速（频率分离裕度在该点评定）")
        nd_max = int(self["nd_max"])
        if nd_max < 0:
            bad.append("最大节径数不得为负")
        if nd_max > self.nd_limit:
            bad.append("最大节径数 %d 超过 N/2 = %d（整圈 %d 个扇区时高阶节径退化）"
                       % (nd_max, self.nd_limit, n))
        if int(self["n_modes_per_nd"]) < 2:
            bad.append("每个节径的模态数必须 ≥ 2（ccx 前后行波对会占掉一半输出）")
        if int(self["n_modes_per_nd"]) > 6:
            bad.append("每个节径的模态数 > 6 过高，求解代价大且高阶模态受网格影响大")
        up, down = self["eo_upstream"], self["eo_downstream"]
        for k, v in (("上游静子叶片数", up), ("下游静子叶片数", down)):
            if v is not None and (not isinstance(v, (int, float)) or int(v) < 1):
                bad.append("%s必须是 ≥ 1 的整数（当前 %r）" % (k, v))
        eos = [int(e) for e in (self["eo_harmonics"] or [])]
        if not eos:
            bad.append("低阶谐波阶次为空，无激励可用")
        if any(e < 1 for e in eos):
            bad.append("谐波阶次必须 ≥ 1")
        if bool(self["include_blade_pull"]) and float(self["blade_mass"]) <= 0:
            bad.append("计叶片拉力时叶片质量必须 > 0（否则预应力为 0）")
        if bool(self["include_blade_pull"]) and \
                float(self["blade_r_com"]) < float(self["r_rim"]):
            bad.append("叶片质心半径（%.4g m）必须 ≥ 轮缘半径（%.4g m）"
                       % (float(self["blade_r_com"]), float(self["r_rim"])))
        if float(self["lc"]) <= 0 or float(self["lc_tenon"]) <= 0:
            bad.append("网格尺寸必须 > 0")
        if float(self["lc"]) > 0.5 * (float(self["r_rim"]) - float(self["r_bore"])):
            bad.append("网格尺寸 %.4g m 超过盘体径向厚度的一半，单元过粗"
                       % float(self["lc"]))
        if float(self["rpm_op_band_pct"]) < 0:
            bad.append("工作转速带百分比不得为负")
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
        return self

    def rows(self) -> list:
        out = []
        for p in self.p.values():
            unit = p.unit
            v = p.value
            if v is None:
                txt = "—"
            elif isinstance(v, bool):
                txt = "是" if v else "否"
            elif isinstance(v, list):
                txt = "、".join("%g" % x if isinstance(x, (int, float)) else str(x)
                                for x in v)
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
        """所有仍为缺省/估计的字段（报告里必须原样列出）。"""
        return [[p.label, p.source, p.confidence] for p in self.p.values()
                if p.confidence != "确定"]

    def capped_conclusion(self, verdict: str) -> str:
        """无温度场时热态预应力未评估，结论封顶为"降级使用"（用户决策 3）。"""
        if not self.has_thermal() and verdict == "通过":
            return "降级使用"
        return verdict
