# blisk-suite 进展记录

> 最后更新：2026-11-03 01:00 ｜ 交付形态：**单个文件夹**，自带几何 / 求解器 / 模板 / 样例 / 报告
> 本文只记事实与实测数字；口径细节写在各自技能的 `SKILL.md` / `references/`。

## 1 架构与交付形态

```
blisk-suite\                          ← 整个文件夹即交付物（除全局 pip 库外全部自带）
├── skills\blisk-strength\            ★ 暴露给用户
├── skills\blisk-vibration\           ★ 暴露给用户
├── skills\_internal\blisk-fe-core\   ✗ 内部技能，不暴露
├── env\ccx\bin\                      CalculiX 2.23（ccx.exe + 9 DLL，约 39 MB）
├── samples\turbine_blisk.step        样例几何（10.7 MB）
└── reports\{strength,vibration}\     两份实测报告
```

三层分工（沿用已批准的三段式）：

| 层 | 职责 | 边界 |
|---|---|---|
| `blisk-fe-core`（内部） | STEP 导入 / gmsh 建扇区 / 周期配对 / `.inp` 组装 / 调 ccx / 解析 `.dat`·`.frd` / Word 卡片 | **只算，不出结论** |
| `blisk-strength`（暴露） | S1~S6 工况矩阵、判据、8 章报告 | 不写求解代码 |
| `blisk-vibration`（暴露） | 预应力模态、坎贝尔图、FSM、判据、报告 | 不写求解代码 |

六项既定决策的落地位置：

| 决策 | 落地 |
|---|---|
| 允许共享内核 | `skills\_internal\blisk-fe-core`，两个上层技能用 `core.find_core()` 定位（`os.path.realpath` 逐级向上，兼容目录联接） |
| 做成可配置项 | 强度 26 项参数 + 6 项判据、振动 31 项参数 + 3 项判据，全部走 `--params/--criteria/--set`，每字段带 `{value, unit, source, confidence}`（确定/估计/缺省） |
| 无温度场降级 | 强度跳过 S5/S6 且结论封顶"降级使用"；振动热态预应力未评估同样封顶 |
| ccx 可自建 | conda-forge 2.23 → 解 zstd → 补 9 个运行期 DLL，落在 `env\ccx\bin\`，`runner.find_ccx()` 逐级向上命中，无需环境变量 |
| 带榫头 | 参数化分支默认 `has_tenon=True`（燕尾榫头 + 顶面径向分布力 `F=mω²r_c`）；STEP 分支自动置 `False`（叶身是实体） |
| 复用 Word 模板 | `skills\<技能>\assets\文档模板.docx`（35.6 KB），`run.py` 现优先取技能自带、再回落到上一级 `assets` |

## 2 自检状态（换机器/换 ccx 构建后必须复现）

| 自检 | 项数 | 耗时（本机实测） | 结果 |
|---|---|---|---|
| `skills\_internal\blisk-fe-core\scripts\run_selftest.py` | 22 | 40.3 ~ 104.7 s（随负载） | 全部通过 |
| `skills\blisk-strength\scripts\run.py selftest` | 21 | 13.2 ~ 28.3 s（随负载） | 全部通过 |
| `skills\blisk-vibration\scripts\run.py selftest` | 26 | 115.0 ~ 118.9 s | 全部通过 |

（三项均在 `blisk-suite` 交付包内原地执行；内核 40.3 s 为 2026-11-03 重启后空载复测，
104.7 s 为与强度分析并行时的实测，判据与项数不变。）

内核自检的关键基准（解析 vs FE）：单轴拉伸 10.000 MPa（偏差 0.001%）、悬臂梁挠度 0.20%、
悬臂梁一阶频率 204.50 vs 204.62 Hz（0.06%）、预拉 500 N 后频率抬升 2.22%、
12 扇区环 235/235 配对（残差 2.11e-17 m）、扇区周期解 vs 整环解 σθ 偏差 0.40%。

## 3 STEP 真实几何支持（本轮新增的能力）

### 3.1 导入链路

`occ.importShapes`（实测 STEP 单位 mm）→ B-rep 顶点实测整圈尺寸 → 只留"轮盘 + 1 叶" →
`occ.dilate` 折成 SI → 旋转到 θ∈[0, 2π/N] → 两次半平面切割 → `fuse` 成单一实体 →
`setPeriodic` → 划 C3D10。叶身是**实体**，离心载荷与离心刚化直接作用其上，
不再需要"榫头 + 等效叶片拉力"（`has_tenon` / `include_blade_pull` 自动置 False）。

### 3.2 `turbine_blisk.step` 实测

| 项 | 值 |
|---|---|
| 单位 / 实体数 | mm / 33（1 盘 + 32 叶） |
| 体积 | 盘 120 035.1 mm³；单叶 240.68 mm³ |
| 半径 | 轴孔 8.000 mm、轮缘 58.000 mm、**叶尖 80.103 mm** |
| 轴向 | 0 ~ 20 mm；叶身 z 5.99 ~ 14.74 mm |
| 叶片 | 角向跨度 10.88°、节距 11.25°（=360/32） |
| 叶身厚度 | **2V/A = 0.839 mm**（薄壳，A = 574.03 mm²，59 个面） |
| 盘面构成 | 136 面（120 Cone + 10 Cylinder + 6 Plane） |

### 3.3 网格与周期配对（`lc = 3 mm`）

- 5 806 节点 / 2 312 C3D10 单元；扇区体积自检偏差 **2.74e-14**（期望 3 991.777 796 mm³）
- 周期配对 **932/932**，残差最大 **1.27e-05 m**；节点集 NHOLE 21 / NRIM 161 / NLEFT = NRIGHT 932
- `minSICN` 最小 **8.46e-04**，负值单元 **0 个**（ccx 无 `nonpositive jacobian`）

四条必须记住的口径（踩过坑，写在 `stepmodel.py` / `cyc.py` 的 docstring 里）：

1. **`Mesh.OptimizeNetgen` 必须取 0**。取 1（netgen 质量优化）在薄叶身 + 周期面上会
   **随机崩进程**：同一条命令连跑 3 次挂 1 次，报
   `terminate called after throwing an instance of 'std::runtime_error'` /
   `what(): Failed to reach critical value in pass 1 for measure(s): ScaledJac`，
   属 gmsh 内部 C++ 异常，Python 侧 `try/except` 抓不到，直接把建模进程带走（退出码 3）。
   关掉后由 `Mesh.Optimize=1` + `HighOrderOptimize=1` 兜底，得到上表的网格，ccx 跑通。
   （对照实测：netgen 开 → 7 556/3 750 单元、155 s 建模；netgen 关 → 5 806/2 312、155 s。）
2. `Mesh.HighOrderOptimize` **只能取 1**。取 2（全局弹性优化）会挪动周期面高阶节点，
   配对从 932/932 掉到 894/932，残差超容差，且仍修不好薄叶身。
3. 雅可比体检用 `getElementQualities(tags, "minSICN")`（带符号）；`getJacobians` 口径不对，
   实测会把 2 306 762 个正常单元全判成负值。
4. 周期配对用 `gmsh.model.mesh.getPeriodicNodes(2, face, True)` 的**权威映射**，
   容差按 **`2.5e-4 × r_tip`（本例 2.0e-05 m，与 ccx 的 `POSITION TOLERANCE = 2e-05 m` 同一量）**
   校验。原先写 `1e-4 × r_tip`（8 µm），在 netgen-off 网格（残差 1.27e-05 m）下会把
   932/932 全配对误判成"配对不完整"，故改为与 ccx 对齐。
   不用坐标 KD 树反推：高阶节点被优化挪动 ≤1e-5 m，最近邻会撞车（实测只配上 661/932）。

## 4 样例几何实测结果

（详见 `reports\strength\` 与 `reports\vibration\` 下的 markdown / Word 报告）

### 4.1 强度（主网格 `lc = 3 mm`，GH4169，15 000 r/min，1.15 超转，无温度场）

| 工况 | σ_vm 评定 / MPa | σ_vm 叶根奇异带 / MPa | σ_vm 轴孔带 / MPa | σ_vm 轮缘带 / MPa | σ_vm 叶身 / MPa | σθ 轴孔 / MPa | u_r 叶尖 / mm |
|---|---|---|---|---|---|---|---|
| S1 零载 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.000 |
| S2 额定离心 | 645.5 | 3 065.2 | 51.7 | 123.9 | 645.5 | 20.3 | 0.143 |
| S3 超转离心 | 853.7 | 4 053.8 | 68.4 | 163.9 | 853.7 | 26.9 | 0.189 |
| S4 额定离心+叶片拉力 | 跳过（STEP 模式下与 S2 等价） | — | — | — | — | — | — |
| S5 工作工况（含温度） | 跳过（无温度场） | — | — | — | — | — | — |

逐工况判据：S1/S2/S3 **全部通过**（S3 裕度 5.1%，许用 900 MPa）；S3/S2 峰值比 1.322 = k²（1.15²），自检通过。
结论等级 **降级使用**：① 无温度场（S5 跳过、热应力未评估）；② 网格敏感性校核显示评定值不是网格无关值。

**叶根奇异点 → 网格敏感性**（叶身最低点恰好 `r = 58.000 mm` 与轮缘圆柱面**相切**，二面角 ≈ 0）：

| `lc` | 节点 / 单元 | 配对（残差） | S2 评定 / 奇异带 | S3 评定 / 奇异带 |
|---|---|---|---|---|
| 3 mm（报告主网格） | 5 806 / 2 312 | 932/932（1.27e-05 m） | 645.5 / 3 065.2 | 853.7 / 4 053.8 |
| 2 mm（`conv_lc` 对照） | 6 518 / 2 662 | 1 038/1 038（5.71e-06 m） | 930.4 / 3 704.3 | 1 230.4 / 4 898.9 |

加密 1.5×：奇异带峰值 +21%，**评定峰值 +44% 并越过许用 900 MPa** → 仅把 `±0.6 lc` 带排除在
评定之外不足以消除网格相关性（该奇异场衰减很慢）。报告已把这条写进结论摘要、结论摘要下方的
bullet、第 5 节末的对照网格表、第 6 节告警与第 7 节限制；处置办法是改几何（过渡圆角/真实榫槽）或改成
接触建模，并证明峰值稳定后才能给最终判定。
这项校核由参数 `conv_lc` 触发（命令加 `--set conv_lc=0.002`），不设该参数时报告不会出现对照表。

### 4.2 振动（`lc = 3 mm`，转速 0 / 15 000 / 17 250 r/min，节径 0..4，EO = 1/2/3 + 28/36）

| 项 | 实测 |
|---|---|
| 网格 / 配对 | 5 806 节点 / 2 312 单元；932/932（残差 1.27e-05 m） |
| 模态数 | 每转速 15 个（去重后），3 个转速点共 45 个；节径 0..4，每族目标 3 阶 |
| 频率范围 | 606 Hz（nd0 一阶，0 r/min）~ 8 673 Hz（nd4 三阶，17 250 r/min） |
| f²–ω² 拟合 | 15 个模态族，最大相对残差 0.01% |
| 最小 FSM | **3.86%**（nd4 第 3 阶 8 665.6 Hz vs EO=36 的 9 000 Hz），低于下限 5% |
| 带内共振 | nd4 第 3 阶 × EO=36 交于 **14 442 r/min**，落在工作带 14 250~15 750 |
| A 档 | 薄环近似**不适用**（t/r_m = 1.52 > 0.25），报告只写"不适用"、不给数字 |
| 结论 | **不通过**（2 项不满足，见下）；无温度场封顶无效（结论本已不通过） |

不满足项：① 节径 4 第 3 阶与 EO=36 的 FSM 3.86% < 5.00%；② 同一模态与 EO=36 共振于
14 442 r/min，落在工作带内。次不利项：nd3 第 1 阶 791.3 Hz vs EO=3 的 750 Hz，FSM 5.22%。

**同一个 `lc` 下换网格质量优化口径，低阶族就差 5%**：旧口径（`Mesh.OptimizeNetgen=1`，
7 556 节点 / 3 750 单元，角点最大偏 4.4 µm）该族 750.5 Hz、FSM 0.07%；现在 netgen 关闭
（5 806 节点 / 2 312 单元）为 791.3 Hz、FSM 5.22% —— 结论的"通过/不通过"直接翻转。
故振动频率也必须做网格无关性检查（本报告未做，只给单套网格）。
用时：三个转速点各 462.4 / 466.2 / 438.9 s，整条链路（STEP 实测 + 建模 + 3 个 ccx job + 出报告）约 26 min。

## 5 待办与已知限制

**已完成**：两份样例报告均由**交付包内的最终代码**原地跑出——强度 2026-11-03 00:38
（md/docx，含 `conv_lc=0.002` 对照网格）、振动 2026-11-03 00:09（md/docx/json），
数字见第 4 节；三套技能自检在交付包内原地执行、全部通过（见第 2 节）。
中间目录（`reports\_work`、内核 `_selftest` 与全部 `__pycache__`）已清理，交付包 50.2 MB。

**待办 / 已知限制**

- **评定值不是网格无关值**（最重要的一条）：强度评定峰值 `lc` 3 → 2 mm 由 645.5 涨到 930.4 MPa
  （越过许用 900），振动 nd3 一阶在同一 `lc` 下仅换网格质量口径就由 750.5 变 791.3 Hz。
  正式评定前必须做网格无关性检查（强度可加 `--set conv_lc=...` 自动出对照表；振动尚未做）。
- 叶根-轮缘**相切**（二面角 ≈ 0）是几何奇异点：应改几何（过渡圆角/真实榫槽）或改接触建模，
  不能只靠"排除奇异带"来评定。
- 轴孔面按**全固定**处理：含温度场工况的轴孔热应力会被大幅高估，正式评定应改轴-盘联合
  模型或径向弹簧支承（强度报告第 7 章已写明）。
- 材料 E/ρ 与许用应力不做高温折减；高温工况需用户显式给 `--sigma-y/--sigma-b/--sigma-allow`。
- 振动激励阶次 `--eo-up/--eo-down` 为**必填**，不按"叶片数 ± 1"估算；缺省直接阻断。
- 本机缺 `MML2OMML.XSL`（未装 Office），Word 报告公式降级为纯文本，其余内容照常生成。
- 样例叶身很薄（0.839 mm），叶片自身模态频率远高于盘体；这不是通用涡轮盘的频率量级，
  报告中已提示该样例仅用于验证链路。
- 残留一个 2026-11-02 23:12 的 `python.exe`（PID 18988，退出码记录为 3、CPU 0、无命令行），
  属前一次 gmsh 崩溃留下的僵尸进程，`Stop-Process` 无效，重启机器即消失；不影响结果与目录。

## 6 本轮验收记录（2026-11-03）

全部命令都在 `blisk-suite` 目录下、用包内代码与包内 ccx 执行（`py -3.11`，Python 不在 PATH）。

| 项 | 命令 | 结果 |
|---|---|---|
| 内核自检 | `py -3.11 skills\_internal\blisk-fe-core\scripts\run_selftest.py` | 22 项 / 0 项不通过 / 104.7 s |
| 强度自检 | `py -3.11 skills\blisk-strength\scripts\run.py selftest` | 21 项 / 失败 0 / 28.3 s |
| 振动自检 | `py -3.11 skills\blisk-vibration\scripts\run.py selftest` | 26 项 / 失败 0 / 118.9 s |
| 强度报告 | `… run.py analyze --step samples\turbine_blisk.step --set lc=0.003 --set conv_lc=0.002 --out reports\strength\strength_turbine_blisk.md --out-docx …docx` | 结论"降级使用"，853.7 MPa / 裕度 5.1%，对照网格 1 230.4 MPa |
| 振动报告 | `… run.py analyze --step samples\turbine_blisk.step --set lc=0.003 --eo-up 28 --eo-down 36 --out reports\vibration\vibration_turbine_blisk.md --out-docx … --json …` | 结论"不通过"，最小 FSM 3.86%，带内共振 14 442 r/min |

验收检查项（逐条人工核对，非自动断言）：

- 强度 md/docx：结论 callout 含"网格敏感性校核…已超许用 900.0 MPa"；摘要第 5 条为 lc 3→2 mm 对照；
  第 5 节末有"网格敏感性校核（lc = 2 mm 的对照网格）"表；第 6 节两条网格敏感性告警；
  第 7 节第 2 条为"评定值不是网格无关值"；**无**"周期配对不完整"误报；无 `nan`。
- 振动 md：结论"不通过"、最小 FSM 3.86%、A 档写"不适用（t/r_m = 1.52）"、
  第 7 节保留"叶身-轮盘按共节点"而删掉重复的榫头条目。
- 参数口径实测：`preset` 输出 strength 26 参数 + 6 判据、vibration 31 参数 + 3 判据。
- 一致性：开发目录三套技能与 `skills\` 副本 MD5 全等（除 `__pycache__`）；
  `%USERPROFILE%\.trae-cn\skills` 下只有 `blisk-strength` / `blisk-vibration` 两条 junction，
  内核 `_internal` 未暴露。

## 7 结果展示与 Word 版式（2026-11-03 第三轮）

### 7.1 独立前端 `blisk-viewer`（与 `blisk-suite` 平级）

- **零依赖**：纯浏览器（手写 WebGL + Canvas），不引 three.js、不需要 node/npm；后端只是
  `server.py` 的标准库 `ThreadingHTTPServer`，只做静态页 + 三个 JSON 接口，不含任何求解逻辑。
- **两侧解耦**：技能侧只有 `fe_core\viewer.py` 的 `push()`（`urllib` POST，4 s 超时；失败静默
  落盘 `blisk-viewer\data\state_<工程>.json`）。前端不读技能代码，只轮询 `/api/rev`（轻量）
  + 拉 `/api/state`，两边唯一耦合是 JSON 契约（`blisk-viewer\README.md`）。
- **三维**：只上传一个扇区几何，前端按 `uRot` 绕 z 轴复制成整盘（`drawArrays` 每扇区一次）；
  显示模式有 σ_vm / u_r / |u| / 半径 r，配 5 种色标、等值线分层、平滑着色、网格线、扇区剖切、
  自动旋转；`MAX/MIN` 标记随视角投影到极值节点，拾取框给出坐标/节点号。
- **信息密度**：左栏结论等级 + 工况/场量/色标策略（评定峰值、P1–P99、全范围、全工况统一）
  + 当前指标 + 模型信息；中栏三维 HUD；右栏坎贝尔图（模态分支 + EO 射线 + 工作带 + 交点）、
  FSM 条形图、各工况应力柱状图、汇总表、共振交点表。振动页 3D 按半径着色，工况列表列出
  各节径模态族。
- 启动（页面可先开，等技能推送自动刷新）：

```powershell
py -3.11 ..\blisk-viewer\server.py --port 8123 --open
```

### 7.2 Word 报告与 impeller 模板对齐

- 两个技能与 impeller 用**同一份** `assets\文档模板.docx`（SHA256 相同），样式卡片
  `fe_core\docx_card.py` 的能力与 `impeller_agent\report_docx.py` 对齐：`Title` /
  `heading 1` / `正文文` / `列项` / `公式` / `表格` / `Caption` / `图片格式` / `图片编号`；
  表格 `Table Grid` + 表头重复（`tblHeader`）+ 行不跨页（`cantSplit`）+ 列宽按比例。
- 本轮补齐的版式能力：
  - 图题 `SEQ 图` 自动编号 + 书签，正文用 `REF` 域交叉引用（图题后自动生成"……见图 N"），
    Word 里增删图后按 F9 可更新；三张图的 `wp:docPr/@id` 为 1/2/5，避开页眉页脚 3/4。
  - 正文 `**强调**` 转成真正的加粗 run，反引号代码词（`*DLOAD`、`fuse`）去掉记号——Word 里
    不再出现 markdown 星号。
  - markdown 的表/图题也带序号（`表 4`、`图 1`），与 Word 一一对应；表分隔行按表头列数修正。
- 实测（本轮重跑）：强度 **66 段 / 8 表 / 3 图**（drawings 3、`SEQ 图` 3、`REF` 3）；
  振动 **65 段 / 12 表 / 2 图**（坎贝尔、FSM，图后均有引用句，数值指向表 7 / 表 8）。

### 7.3 本轮实测与验证

| 项 | 结果 |
|---|---|
| 强度（`lc=3 mm` + `conv_lc=2 mm`） | S3 评定 **853.7 MPa** / 许用 900 / 裕度 5.1%；lc=2 mm 对照 **1230.4 MPa**（越过许用）；结论"降级使用" |
| 振动（转速 0/15000/17250，节径 0..4） | 最小 FSM **3.86%**（ND4 第 3 阶 × EO36，8665.6 Hz vs 9000 Hz）；带内共振 **14442 r/min**；结论"不通过" |
| 耗时 | 强度约 7 min（含加密对照网格）；振动约 23 min（与强度并发执行） |
| 前端 | `/api/rev` rev=12；`?proj=strength` 三维 σ_vm、MAX 4053.8 / MIN 0.2 MPa、色标 0.2~853.7；`?proj=vibration` 半径着色、坎贝尔交点、FSM 与两张表均正常（headless Edge 截图核对） |

本轮修复：`plots.campbell_png` 交点频率字段兼容 `f` / `f_n` 并跳过 `rpm=None`（否则
`插图生成失败：'f'`）；振动那次的图由结果 JSON 重建后回填 md/docx（正式流程下会直接生成，
下次跑振动即原生带图）。

### 7.4 其它

- `blisk-viewer\data\` 是运行期缓存（推送兜底落盘），已加入 `.gitignore`。
- 本轮临时脚本、截图、`reports\_work` 已清理，仓库只保留最终 md/docx/json/figs。
