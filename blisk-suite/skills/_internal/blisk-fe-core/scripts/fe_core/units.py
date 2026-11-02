"""单位换算唯一入口。

内部统一 SI：长度 m、力 N、应力 Pa、密度 kg·m⁻³、角速度 rad·s⁻¹、频率 Hz。
所有外部输入（图纸 mm、材料 MPa、转速 r/min）在此转换成 SI，其余模块只见 SI。
"""
from __future__ import annotations

import math

#: 单位 → 换算到 SI 的系数
UNIT_TO_SI = {
    "m": 1.0,
    "mm": 1e-3,
    "cm": 1e-2,
    "N": 1.0,
    "kN": 1e3,
    "Pa": 1.0,
    "kPa": 1e3,
    "MPa": 1e6,
    "GPa": 1e9,
    "kg/m3": 1.0,
    "g/cm3": 1e3,
    "rad/s": 1.0,
    "Hz": 1.0,
    "s": 1.0,
}

#: 常见一致单位制组合，便于文档与校验
CONSISTENT_SETS = {
    "SI": ("m", "N", "Pa", "kg/m3"),
    "mm-N-MPa": ("mm", "N", "MPa", "g/cm3"),
}


def to_si(value: float, unit: str) -> float:
    """把带单位量换成 SI。未知单位直接报错，避免静默用错量纲。"""
    u = unit.strip()
    if u not in UNIT_TO_SI:
        raise ValueError("未知单位：%r（可用：%s）" % (unit, ", ".join(sorted(UNIT_TO_SI))))
    return float(value) * UNIT_TO_SI[u]


def rpm_to_omega(rpm: float) -> float:
    """r/min → rad/s。"""
    return float(rpm) * 2.0 * math.pi / 60.0


def rpm_to_omega2(rpm: float) -> float:
    """r/min → ω²（ccx 的 CENTRIF 载荷直接吃 ω²）。"""
    return rpm_to_omega(rpm) ** 2


def hz_to_rad(freq_hz: float) -> float:
    return 2.0 * math.pi * float(freq_hz)


def rad_to_hz(omega: float) -> float:
    return float(omega) / (2.0 * math.pi)
