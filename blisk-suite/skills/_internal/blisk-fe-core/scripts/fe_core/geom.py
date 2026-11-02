"""几何描述：以"扇区回转体"为统一抽象。

盘（或盘 + 榫头 + 叶片整体叶盘）在扇区层面都可退化为：内半径 r_in、外半径 r_out、
轴向高度 height、扇区角 angle、总扇区数 n_sectors、转轴。P0 只用这个抽象做链路校核；
真实盘的型线由上游技能从 STEP/NX 读取后装入同一结构。
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class SectorGeometry:
    """扇区回转体（SI）"""

    r_in: float          # 内半径 m
    r_out: float         # 外半径 m
    height: float        # 轴向厚度 m
    n_sectors: int       # 总扇区数（= 叶片数）
    axis_point: tuple = (0.0, 0.0, 0.0)
    axis_dir: tuple = (0.0, 0.0, 1.0)

    @property
    def angle(self) -> float:
        """扇区角（rad）。"""
        return 2.0 * math.pi / float(self.n_sectors)

    @property
    def angle_deg(self) -> float:
        return math.degrees(self.angle)

    @property
    def r_mid(self) -> float:
        return 0.5 * (self.r_in + self.r_out)

    def check(self) -> list:
        """几何自洽性检查，返回问题列表（空表示通过）。"""
        bad = []
        if self.r_in <= 0:
            bad.append("内半径必须 > 0（实心盘的轮心不能直接建扇区环，需上层先给定等效内半径）")
        if self.r_out <= self.r_in:
            bad.append("外半径必须大于内半径")
        if self.height <= 0:
            bad.append("轴向厚度必须 > 0")
        if self.n_sectors < 2:
            bad.append("扇区数必须 ≥ 2")
        norm = math.sqrt(sum(c * c for c in self.axis_dir))
        if abs(norm - 1.0) > 1e-6:
            bad.append("转轴方向必须归一化（当前模长 %.6f）" % norm)
        return bad


@dataclass(frozen=True)
class Tenon:
    """榫头：轮缘上的梯形棱柱（燕尾/直榫都可用同一组参数描述）。

    截面在 r–θ 平面内（梯形），沿轴向拉伸 `height`；顶部为平面，作为
    叶片离心拉力的加载面。`r_base` 必须 < 盘外缘半径，靠"嵌入轮缘"实现融合，
    **不做接触/摩擦/滑移**——榫头与叶片榫槽的连接按绑定处理，报告须声明。
    """

    r_base: float        # 榫头根部半径 m（应 < SectorGeometry.r_out）
    r_top: float         # 榫头顶部半径 m
    w_base: float        # 根部周向宽度 m（直榫取 w_top 相同；燕尾取 > w_top）
    w_top: float         # 顶部周向宽度 m
    height: float        # 轴向长度 m（≤ 盘轴向厚度，超过会被两侧切割面截断）

    def check(self, geo: "SectorGeometry") -> list:
        """与所属扇区几何一起做自洽性检查，返回问题列表。"""
        bad = []
        if self.r_base >= geo.r_out:
            bad.append("榫头根部半径必须小于盘外缘半径（否则无法与轮缘融合）")
        if self.r_base <= geo.r_in:
            bad.append("榫头根部半径必须大于盘内半径")
        if self.r_top <= self.r_base:
            bad.append("榫头顶部半径必须大于根部半径")
        if min(self.w_base, self.w_top) <= 0:
            bad.append("榫头宽度必须 > 0")
        if self.height <= 0:
            bad.append("榫头轴向长度必须 > 0")
        if self.height > geo.height:
            bad.append("榫头轴向长度不能超过盘轴向厚度（当前为 %.4g > %.4g）"
                       % (self.height, geo.height))
        # 顶部最大弧长必须落在单个扇区内，否则两侧切割面会切到榫头
        arc = self.r_top * geo.angle
        if self.w_top >= arc:
            bad.append("榫头顶部宽度 %.4g m 超过扇区顶部弧长 %.4g m"
                       % (self.w_top, arc))
        # 根部（更宽）同样要落在扇区内
        arc_b = self.r_base * geo.angle
        if self.w_base >= arc_b:
            bad.append("榫头根部宽度 %.4g m 超过扇区根部弧长 %.4g m"
                       % (self.w_base, arc_b))
        return bad

    @property
    def z_span(self) -> float:
        return self.height


@dataclass(frozen=True)
class BarGeometry:
    """长方体试件（校核用：单轴拉伸 / 悬臂梁）。"""

    length: float        # 沿 z 方向长度 m
    width: float         # x 向宽 m
    depth: float         # y 向厚 m
