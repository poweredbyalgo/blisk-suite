---
name: blisk-fe-core
description: 涡轮叶盘三维有限元内核：几何→gmsh C3D10 网格→CalculiX 扇区周期求解→.dat/.frd 结果解析→解析解校核。本 skill 不直接面向最终用户出结论，供 blisk-strength（强度）与 blisk-vibration（振动）两个技能调用。当需要建/验三维 FE 链路、查周期对称配对、排查 ccx 求解失败、或核对 CalculiX 关键字口径时使用。
agent_created: true
license: 内部自用
---

# 涡轮叶盘 FE 内核

本目录只做"算"，不做"判"、不出报告。强度与振动两个技能在其上各自实现判据、报告与插图。

## 何时使用

- 上层技能（`blisk-strength` / `blisk-vibration`）需要三维应力或固有频率
- 新机器/新环境首次部署，需要跑 P0 自检确认链路可用
- 排查 ccx 报错（DLL 缺失、周期对称 MPC 冲突、模态出现近零刚体频率）
- 核对某个 CalculiX 关键字的写法（不要凭记忆，查 `references/ccx_keywords.md`）

## 依赖

| 依赖 | 用途 | 说明 |
|---|---|---|
| numpy | 数组与后处理 | 必需 |
| scipy | `spatial.cKDTree` 周期面配对 | 必需 |
| gmsh | OCC 建环、切扇区、设周期面、导出 C3D10 | 必需，官方 wheel 自带 OCC |
| CalculiX `ccx` | 三维求解器 | **非 pip**；默认找 `BLISK_CCX` → `<项目根>/_vendor/ccx/bin/ccx.exe` → 上一级 `_vendor` |

已实测组合（Windows + Python 3.11）：numpy 2.4.6 / scipy 1.17.1 / gmsh 4.15.2 / **ccx 2.23**，
自检 10 组 22 项全绿（本机实测 46.5 s）。**meshio 不是依赖**——它 5.3.5 没有 frd 读取器。

```bash
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

ccx 的自建过程（conda-forge 包 → 解 zstd → 补 8 个运行期 DLL）与手工兜底路径见 `INSTALL.md` 第二节。

## 核心工作流

```bash
python scripts/run_selftest.py           # 全部自检（本机实测 46.5 s，8 次 ccx 求解）
python scripts/run_selftest.py --list    # 列检查项
python scripts/run_selftest.py --workdir D:\tmp\st   # 指定算例输出目录
```

上层调用顺序固定为：`geom` → `mesh` →（`cyc` 配对）→ `deck` → `runner` → `results`。
`verify` 只在自检里用，**不得**拿解析解冒充三维结果。

## 关键口径（必须如实转述）

1. **预应力模态必须写 `*STEP,PERTURBATION`**。手册 7.63（p516）原文："If the
   PERTURBATION parameter is used in the *STEP card, the load active in the last
   *STATIC step, if any, will be taken as preload. Otherwise, no preload will be
   active." 写错**不报错**，只是离心/预紧刚化静默失效。
   `deck.write_job` 按 `static is not None` 自动加，不要在别处另写。
2. **离心载荷是 `*DLOAD` 的 `CENTRIF`，第二字段是 ω²（rad²/s²）不是转速**，
   后面跟轴上一点与归一化方向共 6 个数（手册 7.44 p479）。
3. **周期对称三件套顺序固定**：两条 `*SURFACE,NAME=…,TYPE=NODE` → `*TIE,CYCLIC
   SYMMETRY` → `*CYCLIC SYMMETRY MODEL,N=,NGRAPH=1`；`*TIE` 第一行是 slave
   （从属面），第二行是 master（手册 7.133 p620 / 7.31 p455）。
4. **`POSITION TOLERANCE` 不要照抄官方示例的 `1.`**——那是 mm 模型的口径；本内核 SI，
   照抄等于 1 m 容差。`Cyclic.pos_tol` 默认 `None`（沿用 ccx 默认：10⁻¹⁰ × 主面平均节点间距）。
5. **从属面节点不能再被 `*BOUNDARY` 约束**（手册 7.133 p620），否则
   `*ERROR in cascade: ... dependent side of a MPC and a SPC`。
6. **纯模态步（无前序静力步）的 `*BOUNDARY` 必须写在频率步**，否则自由-自由会混进
   6 个近零刚体模态（周期对称下还按节径当有效模态输出）。
7. `.frd` 是**定宽格式**，数值 12 宽且可首尾相接（`1.92816E+07-1.36592E+06`），
   必须正则切分。
8. ccx 不带参数运行时只有 `Usage:`、**没有版本号**；取版本要带 `-i <不存在的算例>`
   先拿 banner（`runner.ccx_version`）。

## 能力边界（写报告时必须带上）

- 网格只有 **C3D10（二阶四面体）**；一阶 C3D4 在弯曲下偏刚，不提供。
- 材料只有**线弹性单材料**，无塑性、无蠕变、无温度相关 E。
- 未做 **Coriolis 力、失谐（mistuning）、接触/摩擦阻尼、摩擦接触**。
  带榫头（dovetail）模型的榫头接触面按**绑定/强制位移**处理，接触滑移与摩擦耗散不计。
- 周期对称要求两侧切割面**节点严格一一对应**（自检里达 100%、残差 2.1e-17 m）；
  配对率不足 100% 时**阻断**，不用 ccx 的"主面三角化"近似。
- 结果只有节点值（`.frd` 外推），不做积分点级校核；应力集中处需上层做网格无关性论证。

## 目录

```
scripts/fe_core/
  units.py     # 单位换算唯一入口（SI）
  geom.py      # SectorGeometry（扇区回转体）/ BarGeometry（校核件）
  mesh.py      # gmsh：扇区环、整环、长方体；导出 Abaqus/CalculiX .inp
  cyc.py       # 周期对称：左右切割面节点分类、旋转配对、残差与唯一性校验
  deck.py      # .inp 组装（PERTURBATION / CENTRIF / cyclic 三件套）
  runner.py    # ccx 子进程：路径解析、PATH 注入、日志、退出码
  results.py   # .dat 特征值/位移 + 自写 .frd 解析 + von Mises
  verify.py    # 解析解（单轴拉伸、悬臂梁、薄环环向应力）
scripts/run_selftest.py   # P0 自检
references/ccx_keywords.md # 关键字口径（手册节号/页号 + 实测坑）
references/units.md        # 单位表与量纲坑
```

## 自检基准值（换机器/换 ccx 构建后必须复现）

| 项目 | 基准 |
|---|---|
| 长方体 200×10×10 mm | 3064 单元 / 5539 节点 / 1 个 `TYPE=C3D10` 块 |
| 单轴拉伸 1000 N | σzz = 10.000 MPa（偏差 0.001%） |
| 悬臂梁端部挠度 | 解析 8.000e-05 m，FE 7.984e-05 m（0.20%） |
| 悬臂梁一阶 | 解析 204.50 Hz，FE 204.62 Hz（0.06%） |
| 预拉 500 N 后一阶 | 解析 209.54 Hz，FE 209.16 Hz（+2.22%，证明 PERTURBATION 生效） |
| 12 扇区切割面配对 | 235/235，残差 2.11e-17 m |
| 扇区周期 vs 整环 σθ | 6.06 vs 6.03 MPa（0.40%） |
| 节径分族 | ND0 13441.6 Hz / ND1 13245.4 Hz（差 1.5%） |

## 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-02 | 首版。P0 链路打通并固化 10 组 22 项自检；ccx 2.23 自建（conda-forge + 8 个 DLL）；`.frd` 改为自写解析（meshio 5.3.5 无 frd 读取器）；修正 `POSITION TOLERANCE=1.` 在 SI 下会误配节点；修正纯模态步缺 `*BOUNDARY` 导致近零刚体模态。 |
