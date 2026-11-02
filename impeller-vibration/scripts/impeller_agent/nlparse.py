"""输入理解层：把自然语言任务描述与图纸说明抽取为固定模式的结构化候选字段。

约束（对应报告 2.3 节）：
  * 数值与单位必须成对出现，只有数值没有单位的字段判为无效；
  * 同一字段出现多个候选值时不自动取舍，全部保留并标为冲突；
  * 抽取结果允许为空，不允许用常识填补空缺。
"""
from __future__ import annotations

import math
import re

from .params import FIELD_SPECS, MATERIALS, SPEC_BY_KEY, UNIT_SCALE

NUM = r"([-+]?\d+(?:\.\d+)?)"
U = r"\s*(mm|毫米|cm|m|米|GPa|MPa|kPa|kg/m3|kg/m³|g/cm3|r/min|rpm|转/分|转每分|%)?"
SEP = r"[为是:：=约]?\s*"

# (字段, 正则, 缺省单位)
PATTERNS: list[tuple[str, str, str]] = [
    ("blade_count", rf"(?:叶片数|叶片总数|叶片个数|叶数){SEP}{NUM}\s*(?:片|个)?", "-"),
    ("blade_count", rf"{NUM}\s*(?:片|个)\s*叶片", "-"),
    ("root_radius", rf"叶根(?:半径|处半径){SEP}{NUM}{U}", "mm"),
    ("tip_radius", rf"叶尖(?:半径|处半径){SEP}{NUM}{U}", "mm"),
    ("span", rf"(?:叶高|叶片高度|叶片长度){SEP}{NUM}{U}", "mm"),
    ("chord_root", rf"叶根(?:弦长|宽度){SEP}{NUM}{U}", "mm"),
    ("chord_tip", rf"叶尖(?:弦长|宽度){SEP}{NUM}{U}", "mm"),
    ("thick_root", rf"叶根(?:厚度|厚){SEP}{NUM}{U}", "mm"),
    ("thick_tip", rf"叶尖(?:厚度|厚){SEP}{NUM}{U}", "mm"),
    # 出口安装角（后弯角）：图纸与任务描述里都常见「β₂ 32°」「出口安装角 32°」两种写法
    ("beta2", rf"(?:出口安装角|出口后弯角|出口构造角|后弯角){SEP}{NUM}\s*(?:°|度|deg)?", "°"),
    ("beta2", rf"[βΒ]\s*[₂2](?:\s*[^0-9，,。;；\n]{{0,4}}){SEP}{NUM}\s*(?:°|度|deg)?", "°"),
    ("E", rf"(?:弹性模量|杨氏模量|弹性模数){SEP}{NUM}{U}", "GPa"),
    ("rho", rf"(?:密度|材料密度){SEP}{NUM}{U}", "kg/m^3"),
    ("rpm_rated", rf"(?:额定转速|设计转速|工作转速|最大转速){SEP}{NUM}{U}", "r/min"),
    ("upstream_blades", rf"上游(?:静子|导叶|叶片|叶栅)?(?:数|个数|叶片数){SEP}{NUM}", "-"),
    ("upstream_blades", rf"上游(?:静子|导叶|叶片|叶栅)[^0-9]{{0,4}}{NUM}", "-"),
    ("downstream_blades", rf"下游(?:静子|导叶|叶片|叶栅)?(?:数|个数|叶片数){SEP}{NUM}", "-"),
    ("downstream_blades", rf"下游(?:静子|导叶|叶片|叶栅)[^0-9]{{0,4}}{NUM}", "-"),
    ("damping", rf"(?:结构)?阻尼比{SEP}{NUM}", "-"),
    ("aero_damping", rf"气动阻尼比{SEP}{NUM}", "-"),
    ("temp", rf"(?:工作温度|温度){SEP}{NUM}\s*(?:℃|°C|C)?", "℃"),
]

# 弦长 / 厚度成对给出："弦长 50 mm 至 32 mm"
# 成对数值之间不允许跨越逗号、分号等分隔符，避免把远处的无关数值误配为一对
GAP0 = r"[^0-9，,；;。、\.\n]{0,6}"
GAP1 = r"[^0-9，,；;。、\.\n]{1,6}"
PAIR_PATTERNS = [
    ("chord_root", "chord_tip", rf"弦长{GAP0}{NUM}{U}{GAP1}{NUM}{U}", "mm"),
    ("thick_root", "thick_tip", rf"厚度{GAP0}{NUM}{U}{GAP1}{NUM}{U}", "mm"),
]

UNIT_ALIAS = {
    "毫米": "mm", "米": "m", "转/分": "r/min", "转每分": "r/min",
    "kg/m³": "kg/m^3", "kg/m3": "kg/m^3", "g/cm3": "g/cm^3", "℃": "℃",
    "度": "°", "deg": "°",
}

INTENT_RULES = [
    ("batch", r"批量|扫描|参数化|优化|多个方案|批量评估|快速评估"),
    ("resonance", r"共振|坎贝尔|Campbell|裕度|危险转速"),
    ("field", r"振型|应力场|云图|场量|模态振型"),
    ("flutter", r"颤振|气弹|稳定性"),
    ("fatigue", r"疲劳|寿命|损伤"),
]


def _to_field_unit(value: float, unit: str | None, default_unit: str,
                   key: str) -> float | None:
    """把抽取值换算到该字段的录入单位；单位不可换算时返回 None（判为无效）。"""
    spec = SPEC_BY_KEY[key]
    u = (unit or "").strip()
    u = UNIT_ALIAS.get(u, u)
    if not u:
        # 无单位：无量纲 / 温度 / 角度字段可接受，其余判无效
        if spec.dimension in ("dimensionless", "temperature", "angle"):
            return value
        return None
    if spec.dimension == "length":
        if u not in ("mm", "cm", "m", "毫米", "米"):
            return None
        return value * UNIT_SCALE[u] / UNIT_SCALE[spec.unit]
    if spec.dimension == "stress":
        if u not in ("GPa", "MPa", "kPa", "Pa"):
            return None
        return value * UNIT_SCALE[u] / UNIT_SCALE[spec.unit]
    if spec.dimension == "density":
        if u not in ("kg/m^3", "g/cm^3"):
            return None
        return value * UNIT_SCALE[u] / UNIT_SCALE[spec.unit]
    if spec.dimension == "speed":
        if u in ("r/min", "rpm", "转/分", "转每分"):
            return value
        return None
    if spec.dimension == "pressure":
        if u in ("kPa", "MPa", "Pa"):
            return value * UNIT_SCALE[u] / UNIT_SCALE["kPa"]
        return None
    if spec.dimension == "dimensionless":
        if u in ("%",):
            return value / 100.0
        return value
    if spec.dimension == "temperature":
        return value
    if spec.dimension == "angle":
        if u in ("°", "度", "deg"):
            return value
        if u == "rad":
            return math.degrees(value)
        return None
    return None


def parse_task(text: str) -> dict:
    """返回候选字段、冲突字段、意图与未识别片段。"""
    text = (text or "").strip()
    found: dict[str, list[dict]] = {}
    consumed: list[tuple[int, int]] = []

    for key, pat, default_unit in PATTERNS:
        for m in re.finditer(pat, text):
            raw = float(m.group(1))
            unit = m.group(2) if m.lastindex and m.lastindex >= 2 else None
            unit = unit or default_unit
            if key == "span":
                # 叶高：内部统一换算到 mm，稍后用于推导叶尖半径
                uu = UNIT_ALIAS.get((unit or "").strip(), (unit or "").strip())
                if uu not in ("mm", "cm", "m", "毫米", "米"):
                    continue
                val = raw * UNIT_SCALE[uu] / UNIT_SCALE["mm"]
            else:
                val = _to_field_unit(raw, unit, default_unit, key)
            if val is None:
                continue
            found.setdefault(key, []).append({
                "value": val,
                "unit": "mm" if key == "span" else SPEC_BY_KEY[key].unit,
                "raw": m.group(0).strip(), "source": "任务描述",
            })
            consumed.append((m.start(), m.end()))

    for k1, k2, pat, default_unit in PAIR_PATTERNS:
        for m in re.finditer(pat, text):
            for idx, key in enumerate((k1, k2)):
                raw = float(m.group(1 + 2 * idx))
                unit = m.group(2 + 2 * idx) or default_unit
                val = _to_field_unit(raw, unit, default_unit, key)
                if val is None:
                    continue
                found.setdefault(key, []).append({
                    "value": val, "unit": SPEC_BY_KEY[key].unit,
                    "raw": m.group(0).strip(), "source": "任务描述",
                })
            consumed.append((m.start(), m.end()))

    # 叶高 → 叶尖半径
    if "span" in found:
        span = found["span"][0]["value"]
        if "root_radius" in found and "tip_radius" not in found:
            found["tip_radius"] = [{
                "value": found["root_radius"][0]["value"] + span,
                "unit": "mm", "raw": "由叶根半径 + 叶高推导", "source": "任务描述（推导）",
            }]
        found.pop("span", None)

    # 材料名
    material = None
    for key, ref in MATERIALS.items():
        if key.lower() in text.lower():
            material = key
            break
    if material is None:
        for kw, key in (("钛合金", "TC4"), ("镍基", "GH4169"), ("铝合金", "2A12")):
            if kw in text:
                material = key
                break

    # 激励阶次
    eos: list[int] = []
    m = re.search(r"(?:激励阶次|阶次|EO)\s*[为是:：=]?\s*([0-9,，、~\-\s]+)", text)
    if m:
        for part in re.split(r"[,，、]", m.group(1)):
            part = part.strip()
            if not part:
                continue
            if "~" in part or "-" in part:
                a, b = re.split(r"[~\-]", part)[:2]
                try:
                    eos.extend(range(int(float(a)), int(float(b)) + 1))
                except ValueError:
                    pass
            else:
                try:
                    eos.append(int(float(part)))
                except ValueError:
                    pass

    fields = {}
    conflicts = []
    for key, cands in found.items():
        vals = {round(c["value"], 9) for c in cands}
        if len(vals) > 1:
            conflicts.append(key)
            fields[key] = {
                "value": cands[0]["value"], "unit": SPEC_BY_KEY[key].unit,
                "source": "任务描述（多值冲突）", "confidence": "冲突",
                "candidates": cands,
            }
        else:
            fields[key] = {
                "value": cands[0]["value"], "unit": SPEC_BY_KEY[key].unit,
                "source": cands[0]["source"], "confidence": "确定",
                "candidates": cands,
            }

    intent = "modal"
    for name, pat in INTENT_RULES:
        if re.search(pat, text, re.I):
            intent = name
            break

    return {
        "fields": fields,
        "conflicts": conflicts,
        "material": material,
        "eos": eos,
        "intent": intent,
        "recognized": sorted({c["raw"] for cs in found.values() for c in cs}),
    }
