---
name: blisk-vibration
description: 涡轮叶盘（带榫头的涡轮盘/叶盘）振动仿真：gmsh 建 1/N 扇区三维实体、CalculiX 周期对称预应力模态（离心刚化 + 叶片离心拉力 + 温度场）、各节径频率随转速拟合、坎贝尔图共振交点、频率分离裕度（FSM）评定，输出 8 章 markdown / Word 报告。当用户要做涡轮盘/叶盘固有频率、模态分析、节径（ND）分析、坎贝尔图、共振校核、频率分离裕度、共振避让，或问「这个盘会不会共振」时使用此技能。
agent_created: true
license: 内部自用
---

# 涡轮叶盘振动仿真

三维有限元路线的叶盘振动：把整圈结构切成 1/N 扇区，两侧切割面强制节点一一对应，
由 CalculiX 的 `*TIE,CYCLIC SYMMETRY` + `*CYCLIC SYMMETRY MODEL` 引入周期约束，
每个转速点先做静力步建立预应力（离心 `CENTRIF` + 叶片拉力 `CLOAD` + 可选温度场），
再用 `*STEP,PERTURBATION` 频率步逐节径取模态，最后做坎贝尔交点与 FSM 评定。

数值全部由 `scripts/` 下的确定性代码完成：**建模与求解交给共享内核 `blisk-fe-core`**，
本技能只负责"振动口径"（转速点、激励阶次、节径混叠、FSM、报告）。不凭记忆推导频率。

## 何时使用

- 用户要求涡轮盘 / 叶盘 / 涡轮叶片的整盘（节径）模态、固有频率计算
- 用户要求做共振校核、坎贝尔图、频率分离裕度（FSM）、共振避让评定
- 用户给出上下游静子叶片数（EO）与工作转速，问是否会落在共振点
- 用户需要带榫头（dovetail）盘的三维模态，而不是解析薄环估算
- 用户需要一份 8 章格式固定的振动分析报告（markdown 或 Word docx）

强度（静应力、超转、热应力）不在本技能内，用同级 `blisk-strength`。

## 依赖

| 依赖 | 用途 | 缺失时 |
|---|---|---|
| Python 3.8+ | `from __future__ import annotations` | — |
| numpy | 建模后处理、拟合 | **阻断** |
| scipy | 周期面节点配对（`cKDTree`） | **阻断** |
| gmsh ≥ 4.11 | OCC 建扇区、划 C3D10 | **阻断** |
| CalculiX `ccx` 2.23 | 三维静力 + 模态求解 | **阻断**（非 pip） |
| python-docx + lxml | `--out-docx` 才需要 | 只影响 Word 报告 |
| matplotlib（可选） | 报告插图（坎贝尔图 / FSM 条形图） | 自动跳过插图，正文表格照常 |

`ccx` 由共享内核 `blisk-fe-core` 自动定位：`BLISK_CCX` → 逐级向上 `env/ccx/bin/ccx.exe`
（交付包内即 `blisk-suite\env\ccx\bin\`）→ 开发布局 `_vendor/ccx/bin/` → PATH。
自建过程与手工兜底见 `blisk-fe-core/INSTALL.md` 第二节。

```bash
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

已实测组合（Windows + Python 3.11.0）：numpy 2.4.6 / scipy 1.17.1 / gmsh 4.15.2 /
ccx 2.23 / python-docx 1.2.0 / lxml 6.1.3，自检 **26 项全绿（约 115 s，3 个 ccx job，
每个 job 4 个频率步）**。

> 本机没有 `MML2OMML.XSL`（未装 Office）时，Word 报告公式自动降级为文本，其余内容照常生成。

## 与共享内核的关系（必须照此理解）

```
blisk-fe-core      只"算"：几何 / gmsh / 周期配对 / .inp / ccx / .dat/.frd 解析
   ├── blisk-strength    静力 + 判据 + 报告（S1~S6）
   └── blisk-vibration   预应力模态 + 坎贝尔/FSM + 报告（按转速点逐点求解）
```

交付包布局（`blisk-suite\`）里内核是**内部技能**，放在 `skills\_internal\` 下、不暴露给用户：

```
blisk-suite\skills\
├── blisk-strength\            # 暴露
├── blisk-vibration\           # 暴露
└── _internal\blisk-fe-core\   # 内部：只被上面两个技能调用
```

`scripts/blisk_vibration/core.py` 的搜索顺序：`BLISK_FE_CORE` → 逐级向上
`blisk-fe-core/scripts`、`_internal/blisk-fe-core/scripts`、`skills/_internal/blisk-fe-core/scripts`、
`vendor/blisk-fe-core/scripts`。搜索用的是 `os.path.realpath`，所以技能目录被做成
目录联接（junction）后照样命中。找不到时打印三种处置办法并退出 2，不抛裸 `ImportError`。

## 核心工作流

### 1. 环境自检（首次部署 / 改内核后）

```bash
python scripts/run.py selftest          # 26 项（约 115 s，3 个 ccx job）
python scripts/run.py selftest --quick  # 只跑环境/参数/判据，不做求解
```

最后一行必须是 `共 26 项检查，失败 0 项`。基准值见文末「自检基准值」。

### 2. 必须给 EO：缺省参数会被阻断

上下游静子叶片数是**硬口径**，缺省为 `None`、**不允许估算**（不许按"叶片数 ± 1"猜）。
只跑缺省参数会直接阻断并列出缺失字段：

```bash
python scripts/run.py analyze --out 报告.md
# → 阻断：上游静子叶片数（eo_upstream）缺失且无缺省值 …
```

正确的最小调用：

```bash
python scripts/run.py analyze --rpm 15000 --eo-up 50 --eo-down 49 --out 报告.md
```

### 3. 给出转速点与节径范围

```bash
python scripts/run.py analyze --rpm 15000 \
    --eo-up 50 --eo-down 49 --harmonics 1,2,3 \
    --nd-max 4 --n-modes 3 --rpm-points 0,1,1.15 \
    --out 报告.md --out-docx 报告.docx --json 结果.json
```

- `--rpm-points` 是**额定转速的倍数**（不是转速本身），至少 2 个不同值且**必须包含 1.0**；
  缺省 `0,1,1.15` 分别用于"拟合截距 / 评定点 / 超转点"。
- `--nd-max` 是节径上限（≤ N/2；N=48 时 ≤ 24）；`--n-modes` 是**每个节径目标阶数**（2~6）。
- `auto_nd`（缺省 `True`）：激励阶次的有效节径超出 `nd_max` 时自动扩展。N=48 + EO 16/20
  这类常见激励会扩到 nd=20，频率步数与用时显著增加；只想评一部分激励时用
  `--set auto_nd=false`，未覆盖项会写成告警（结论封顶为"降级使用"）。

### 4. 温度场：没有就降级使用

```bash
python scripts/run.py analyze --temp-bore 150 --temp-rim 480 ... --out 报告.md
```

只给一个温度时按均匀温度处理；两个都不给则**不建温度场**，热态预应力与材料高温折减
都未评估，结论即便全部通过也封顶为 **"降级使用"**（`params.capped_conclusion`）。
报告第 6 章与第 7 章会显式写明这条。

### 5. 其它常用覆盖

```bash
python scripts/run.py preset --out 参数.json          # 31 项参数 + 3 项判据（含来源/置信度）
python scripts/run.py analyze --params 参数.json --criteria 判据.json --out 报告.md
python scripts/run.py analyze --material TC4 --no-tenon --no-blade-pull ...
python scripts/run.py analyze --set lc=0.012 --set lc_tenon=0.004 ...   # 覆盖任意字段，值按 JSON 解析
```

`--params` 的 JSON 结构就是 `preset` 的输出：`{"rpm_rated": {"value": 15000, "unit": "r/min",
"source": "命令行", "confidence": "确定"}, ...}`；也接受裸值（`{"rpm_rated": 15000}`）。
`--criteria` 可只给要覆盖的键。

### 6. 输出

- **markdown 报告**（`--out`）：8 个一级章节 —— 结论摘要 / 1 对象与输入条件 / 2 建模与假设 /
  3 分析方法与工况矩阵 / 4 网格与数值校核 / 5 计算结果 / 6 判据评定 / 7 适用边界与限制 /
  8 后续工作建议。含输入清单（来源 + 置信度）、各转速频率表、坎贝尔交点表、FSM 表。
- **Word 报告**（`--out-docx`）：套 `assets/文档模板.docx` 的样式（`Title` / `heading 1` /
  `正文文` / `公式` / `表格` / `图片格式` / `Caption`），表格用 `Table Grid`，与 markdown 逐节对应；
  端到端 CLI 算例实测 60 段 / 11 表。有插图时用 `图片格式` 样式 + `SEQ 图` 自动图号 +
  `REF` 交叉引用（图题后自动生成"……见图 N"的引用句），并用 `fix_drawing_ids` 避开
  页眉页脚已占用的图形 id；正文 `**强调**` 转为真正加粗、反引号代码词去掉记号。
- **插图**（`--figs`，缺省 `<报告目录>\figs\`）：坎贝尔图（模态分支 + EO 射线 + 工作带 +
  共振交点）、FSM 条形图（阈值线 + 通过/不通过着色）；`--no-figs` 关闭，没装 matplotlib 自动跳过。
- **推送独立前端**（`--viewer http://127.0.0.1:8123` 或 `BLISK_VIEWER`）：网格 + 坎贝尔/FSM
  全量数据（分支、转速矩阵、交点、FSM 行）推给 `blisk-viewer`；前端没起时静默落盘
  （`--no-dump` 关闭）。推送失败不影响求解与报告。
- **结果 JSON**（`--json`）：`verdict` / `modes`（`"nd-order": {rpm: Hz}`）/ `branches`
  （`f0`、`slope`、`f_rated`、`resid`）/ `crossings` / `fsm` / `eval` / `band` / `thermal`。

退出码：`0` = 通过或降级使用；`1` = 不通过 / 参数阻断；`2` = 环境或依赖问题。

## 关键口径（全部实测，改代码前必读）

1. **一个转速点 = 一个 job = 1 个静力步 + 每节径 1 个 `*STEP,PERTURBATION` 频率步。**
   静力步给预应力（离心 `*DLOAD…CENTRIF,ω²`、叶片拉力 `*CLOAD`、可选温度场），
   频率步靠 `PERTURBATION` 读它。频率步写错成裸 `*STEP` **不报错**，只是离心刚化静默失效。
2. **转速为 0 也必须写一个"只有约束的空静力步"**。实测对比（同一网格、同一频率请求）：
   无静力步 → `[(nd=0, 4, 0.0 Hz), (1,3,0.0), (1,4,0.0), (2,1,1761.7), …]`，出现近零假模态且真实模态缺失；
   有空静力步 → `[(0,1,2081.8), (0,3,2480.6), (1,1,1894.5), (1,3,5293.0), (2,1,2342.2), (2,3,8705.7)]`。
   `modes.run_speed` 已固定这样写（`static` 永不为 `None`），不要"优化"成转速 0 时省略。
3. **`*FREQUENCY` 请求数 = 目标阶数 × 2**。ccx 对每个模态输出**前后行波一对（同频）**，
   请求 4 个只得到 2 个唯一模态。`modes.modal_cases` 已乘 2，`results.dedupe_modes` 按
   `(节径, 阶次, 频率相对容差 1e-4)` 去重。
4. **频率步不写 `*NODE FILE` 也照常输出特征值**。实测 `.dat` 里仍有
   `E I G E N V A L U E   O U T P U T` 表（8 244 B），所以 `write_mode_shapes` 缺省 `False`，
   避免 `.frd` 膨胀；需要振型时 `--set write_mode_shapes=true`。
5. **`.dat` 特征值表是两行表头**：首行含 `MODE NO` / `FREQUENCY`，第二行
   `DIAMETER / REAL PART / (RAD/TIME)`。解析器必须跳过表头续行——这一条曾导致
   `parse_eigen` 返回空列表（已修正，见 `blisk-fe-core/scripts/fe_core/results.py`）。
6. **离心刚化**：频率随转速上升，`f² = f₀² + c·ω²` 拟合。本算例 ND0 2079.9→2101.4 Hz、
   ND1 1892.5→1922.4 Hz、ND2 2340.7→2379.8 Hz（0 → 15000 r/min），拟合残差 0.00%。
   拟合只用于求**交点转速**；FSM 一律用额定转速的**实测**频率。
7. **节径混叠**：`nd = EO mod N`，`nd > N/2` 时折为 `N − nd`（`campbell.alias_nd`）。
   只有混叠后节径相同的 EO 才与该模态共振。
8. **FSM** = `|f_exc − f_n| / f_n × 100%`（额定转速逐 (节径, 阶次, EO)），缺省下限 5%；
   **坎贝尔交点** `ω_res = √[ f₀² / ((EO/2π)² − c) ]`，`rpm = 30·ω/π`，落在
   `额定 × (1 ± 5%)` 带内即判不通过（`resonance_check` 可关）。
9. **轴孔面按全固定处理**：径向热膨胀被完全约束，含温度场时应重点关注轴孔热应力；
   对振动而言这会抬高**热态预应力**刚度，热态频率可能偏高（报告第 7 章已写明）。

## 脚本布局

```
blisk-vibration/
├── SKILL.md / INSTALL.md / requirements.txt
├── assets/文档模板.docx          # Word 报告样式卡片
├── references/
│   ├── params.md                # 31 项字段 / 缺省值 / 材料库 / EO 与转速点口径
│   ├── criteria.md              # 3 项判据、评定逻辑、结论等级
│   └── cases.md                 # 转速点矩阵、命令示例、自检基准与实测记录
└── scripts/
    ├── run.py                   # CLI：preset / analyze / selftest
    └── blisk_vibration/
        ├── core.py              # 定位并装载 blisk-fe-core、探测 ccx
        ├── params.py            # 字段规格、材料库、激励阶次、转速点、校验、结论封顶
        ├── modes.py             # 建模 + 每转速点静力/模态 job + .dat 解析 + 模态矩阵
        ├── campbell.py          # 节径混叠、f²-ω² 拟合、交点转速、FSM 表
        ├── criteria.py          # 判据（可配置）+ 评定
        ├── analysis.py          # 主流程（auto_nd 扩展、逐转速求解、汇总）
        ├── report.py            # 8 章 markdown + Word（套模板）
        └── selftest.py          # 26 项回归自检
```

## 参数与判据明细

- 字段清单（31 项）、缺省值、材料库、EO/转速点规则：`references/params.md`
- 判据阈值与评定逻辑：`references/criteria.md`
- 工况矩阵与自检基准：`references/cases.md`

写报告或回答参数问题时**先查这几个文件**，不要凭记忆报数值。

## 自检基准值（换机器 / 换 ccx 构建后必须复现）

自检算例：N=48、`lc=0.012 m`、`lc_tenon=0.004 m`、`nd_max=2`、`auto_nd=False`、
每族 2 阶、转速点 `0/1/1.15 × 15000 r/min`、EO 50（上游）/49（下游）/1,2 谐波。

| 项目 | 基准 |
|---|---|
| 网格 | 5 517 节点 / 3 175 单元，全为 C3D10 |
| 周期配对 | 617/617，残差 1.67e-16 m |
| 每转速模态 | 8 个（去重前 16 行），节径 0..2 每族 2 阶且频率互异 |
| 0 r/min 频率 | ND0 2079.9 / ND1 1892.5 / ND2 2340.7 Hz（第 2 阶 2480.5 / 5292.0 / 8704.8） |
| 离心刚化 | 6/6 个模态随转速上升；`f²-ω²` 拟合残差 0.00% |
| 坎贝尔交点 | 均不在工作带（14250~15750 r/min），如 EO50→ND2 第 1 阶 2 811 r/min |
| 最小 FSM | 43.43%（ND2 第 2 阶 8714.9 Hz vs EO=50 12 500 Hz） |
| 结论 | 降级使用（未提供温度场） |

自检约 115 s；单转速点：3 个节径约 36~37 s（自检）、4 个节径约 48~51 s（端到端 CLI）。

## 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-02 | 首版。26 项自检全绿；修正 `parse_eigen` 表头续行导致频率解析为空；修正转速 0 缺静力步产生近零假模态；请求模态数改为目标阶数 × 2 并去重；新增 `auto_nd` 自动扩展节径上限；报告第 7 章补充"轴孔全固定会抬高热态预应力"的适用边界；端到端 CLI（md + docx + JSON）跑通。 |
