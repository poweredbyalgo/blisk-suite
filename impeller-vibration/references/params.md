# 参数与缺省值明细

> 供回答用户参数问题、撰写报告时查询。数值以 `impeller_agent/params.py` 为准，本文件为镜像。

## 1. 默认参数（`preset_example()`，即 `run.py preset` 输出）

| 字段 | 键 | 默认值 | 单位 | 来源 | 置信度 |
|---|---|---|---|---|---|
| 叶片数 | `blade_count` | 14 | - | 图纸 | 确定 |
| 叶根半径 | `root_radius` | 140.0 | mm | 图纸 | 确定 |
| 叶尖半径 | `tip_radius` | 255.0 | mm | 图纸 | 确定 |
| 叶根弦长 | `chord_root` | 50.0 | mm | 图纸 | 确定 |
| 叶尖弦长 | `chord_tip` | 32.0 | mm | 图纸 | 确定 |
| 叶根厚度 | `thick_root` | 8.0 | mm | 图纸 | 确定 |
| 叶尖厚度 | `thick_tip` | 2.5 | mm | 图纸 | 确定 |
| 额定转速 | `rpm_rated` | 12000 | r/min | 任务描述 | 确定 |
| 上游静子叶片数 | `upstream_blades` | 16 | - | 图纸 | 确定 |
| 下游静子叶片数 | `downstream_blades` | 20 | - | 图纸 | 确定 |
| 气动阻尼比 | `aero_damping` | 0.002 | - | 经验估算 | 估计 |
| 激励压力幅值 | `pressure_amp` | 5.0 | kPa | 经验推理 | 估计 |
| 求解阶数 | `n_modes` | 5 | - | 缺省 | 确定 |
| 裕度阈值 | `fsm_limit` | 5.0 | % | 缺省 | 确定 |
| 材料 | `_material` | TC4 | - | 材料库 | 确定 |

6 项子午型线按第 2 节比例推算（叶根 140 / 叶尖 255 时）：

| 键 | 值 | 单位 |
|---|---|---|
| `hub_inlet_radius`（进口轮毂半径） | 64.4 | mm |
| `shroud_inlet_radius`（进口轮盖半径） | 99.45 | mm |
| `bore_radius`（轴孔半径） | 29.4 | mm |
| `axial_length`（子午流道轴向长度） | 60.2 | mm |
| `disc_thick_bore`（轮盘轴孔厚度） | 50.4 | mm |
| `disc_thick_rim`（轮盘外缘厚度） | 14.0 | mm |

## 2. 缺省比例（`MERIDIONAL_RATIOS`）

子午型线无图纸值时按出口尺寸比例推算，置信度标「缺省」，报告/界面黄底提示：

| 键 | 比例 | 基准 |
|---|---|---|
| `hub_inlet_radius` | 0.46 | × 叶根半径 |
| `shroud_inlet_radius` | 0.39 | × 叶尖半径 |
| `bore_radius` | 0.21 | × 叶根半径 |
| `axial_length` | 0.43 | × 叶根半径 |
| `disc_thick_bore` | 0.36 | × 叶根半径 |
| `disc_thick_rim` | 0.10 | × 叶根半径 |

联动规则：改叶根/叶尖半径 → 仍标「缺省」的项按同一比例重算；用户手填（confidence 非「缺省」）的项不覆盖。

## 3. 材料库（`MATERIALS`）

| 键 | 名称 | E / GPa | ρ / kg·m⁻³ | ν | 阻尼 | 备注 |
|---|---|---|---|---|---|---|
| TC4 | Ti-6Al-4V | 110 | 4440 | 0.34 | 0.002 | 钛合金，压气机叶片常用；E 随温度下降，400℃ 约降 8% |
| TC11 | Ti-6.5Al-3.5Mo-1.5Zr-0.3Si | 123 | 4480 | 0.33 | 0.0025 | 高温钛合金 |
| GH4169 | Inconel 718 | 200 | 8240 | 0.30 | 0.0015 | 镍基高温合金，涡轮与高温端叶轮 |
| GH3044 | GH3044 | 190 | 8890 | 0.31 | 0.0018 | 固溶强化镍基合金 |
| 30CrMnSiA | 30CrMnSiA | 196 | 7850 | 0.30 | 0.003 | 高强度结构钢，轮盘类 |
| 2A12 | 2024 铝 | 70 | 2780 | 0.33 | 0.004 | 铝合金，仅低速/试验件 |

材料牌号经 `_material` 传入后，E/ρ/ν 由材料库自动带入，无需手填。

## 4. 字段清单（30 项，`FIELD_SPECS`）

| 键 | 标签 | 单位 | 类别 | 必填 |
|---|---|---|---|---|
| blade_count | 叶片数 | - | geometry | 是 |
| splitter_count | 分流叶片数 | - | geometry | 否 |
| root_radius | 叶根半径 | mm | geometry | 是 |
| tip_radius | 叶尖半径 | mm | geometry | 是 |
| chord_root | 叶根弦长 | mm | geometry | 是 |
| chord_tip | 叶尖弦长 | mm | geometry | 是 |
| thick_root | 叶根厚度 | mm | geometry | 是 |
| thick_tip | 叶尖厚度 | mm | geometry | 是 |
| bore_radius | 轴孔半径 | mm | geometry | 否 |
| hub_inlet_radius | 进口轮毂半径 | mm | geometry | 否 |
| shroud_inlet_radius | 进口轮盖半径 | mm | geometry | 否 |
| axial_length | 子午流道轴向长度 | mm | geometry | 否 |
| disc_thick_bore | 轮盘轴孔厚度 | mm | geometry | 否 |
| disc_thick_rim | 轮盘外缘厚度 | mm | geometry | 否 |
| beta2 | 出口安装角 | ° | geometry | 否（缺省 90°，即径向出口；缺省时标注并提示） |
| E | 弹性模量 | GPa | material | 是 |
| rho | 密度 | kg/m³ | material | 是 |
| nu | 泊松比 | - | material | 否 |
| damping | 结构阻尼比 | - | material | 否 |
| rpm_rated | 额定转速 | r/min | condition | 是 |
| rpm_min | 最低转速 | r/min | condition | 否 |
| temp | 工作温度 | ℃ | condition | 否 |
| root_fixity | 叶根约束 | - | boundary | 否 |
| upstream_blades | 上游静子叶片数 | - | excitation | 是 |
| downstream_blades | 下游静子叶片数 | - | excitation | 是 |
| aero_damping | 气动阻尼比 | - | excitation | 否 |
| pressure_amp | 激励压力幅值 | kPa | excitation | 否 |
| n_elem | 分析单元数 | - | solver | 否 |
| n_modes | 求解阶数 | - | solver | 否 |
| fsm_limit | 裕度阈值 | % | solver | 否 |

## 5. 分析结果关键字段（`analyze()` 返回）

| 键 | 含义 |
|---|---|
| `ok` | 是否完成（False 时看 `error` / `blocked_by`） |
| `verification.verdict.grade` | 结论等级（可用 / 降级使用 / 不可用） |
| `verification.health.checks` | 三级验证健康度逐项 |
| `blisk.primary` | 轮盘参与度最高的模态 `{nd, mode, f, alpha, type}`（不再要求 alpha ≥ 0.7） |
| `blisk.rows` | 各节径（ND）模态表 |
| `resonance` | 共振交点列表 |
| `fsm.worst` / `fsm.limit` / `fsm.n_danger` | 最小裕度 / 阈值 / 不足项数 |
| `checklist` | 输入清单（每项含 label/value/unit/source/confidence） |
| `issues` | 校验提示（error 阻断 / warn 提示） |
| `stages` | 六层流水线各阶段状态与耗时 |

报告由 `report.build_markdown(result)` 生成，章节：建模思路 → 整盘模态 → 坎贝尔图/共振 → 安全裕度 → 结果验证 → 适用边界 → 输入清单 → 校验提示。
