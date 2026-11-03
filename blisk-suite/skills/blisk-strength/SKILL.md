---
name: blisk-strength
description: 涡轮叶盘（带榫头的涡轮盘/叶盘）静强度仿真：gmsh 建 1/N 扇区三维实体、CalculiX 周期对称静力求解（离心、叶片离心拉力、温度场）、各工况 von Mises 应力/环向应力/径向位移提取、许用应力与安全系数评定，输出 8 章 markdown / Word 报告（含超转与热应力工况）。当用户要做涡轮盘/叶盘强度、应力、超转、热应力、静强度校核、强度裕度、榫头承载分析，或问「这个盘强度够不够」时使用此技能。
agent_created: true
license: 内部自用
---

# 涡轮叶盘强度仿真

三维有限元路线的叶盘静强度：把整圈结构切成 1/N 扇区，两侧切割面强制节点一一对应，
由 CalculiX 的 `*TIE,CYCLIC SYMMETRY` + `*CYCLIC SYMMETRY MODEL` 引入周期约束，
轴孔面固支，逐工况施加离心（`*DLOAD…CENTRIF,ω²`）、叶片离心拉力（`*CLOAD` 径向分布力）
与温度场（`*TEMPERATURE` + 热膨胀），提取峰值 von Mises、分区带应力、轴孔环向应力与
径向位移，按材料许用应力 / σ0.2 / σb 评定。

数值全部由 `scripts/` 下的确定性代码完成：**建模与求解交给共享内核 `blisk-fe-core`**，
本技能只负责"强度口径"（工况矩阵、判据、报告）。不调用商业有限元软件，不凭记忆推导应力。

## 何时使用

- 用户要求涡轮盘 / 叶盘 / 涡轮叶片的静强度、应力、强度裕度计算
- 用户要求超转（overspeed）校核、塑性风险、轮缘/榫头承载
- 用户要求热应力 / 温度场下的强度评定
- 用户给出材料（GH4169 / TC4 / …）与额定转速，问峰值应力是否在许用范围内
- 用户需要一份 8 章格式固定的强度分析报告（markdown 或 Word docx）

振动（模态、坎贝尔、FSM）不在本技能内，用同级 `blisk-vibration`。

## 依赖

| 依赖 | 用途 | 缺失时 |
|---|---|---|
| Python 3.8+ | `from __future__ import annotations` | — |
| numpy | 结果后处理、节点集运算 | **阻断** |
| scipy | 周期面节点配对（`cKDTree`） | **阻断** |
| gmsh ≥ 4.11 | OCC 建扇区、划 C3D10 | **阻断** |
| CalculiX `ccx` 2.23 | 三维静力求解 | **阻断**（非 pip） |
| python-docx + lxml | `--out-docx` 才需要 | 只影响 Word 报告 |
| matplotlib（可选） | 报告插图（σ_vm / u_r 云图、lc 对照柱状图） | 自动跳过插图，正文表格照常 |

`ccx` 由共享内核 `blisk-fe-core` 自动定位：`BLISK_CCX` → 逐级向上 `env/ccx/bin/ccx.exe`
（交付包内即 `blisk-suite\env\ccx\bin\`）→ 开发布局 `_vendor/ccx/bin/` → PATH。
自建过程与手工兜底见 `blisk-fe-core/INSTALL.md` 第二节。

```bash
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

已实测组合（Windows + Python 3.11.0）：numpy 2.4.6 / scipy 1.17.1 / gmsh 4.15.2 /
ccx 2.23 / python-docx 1.2.0 / lxml 6.1.3，自检 **21 项全绿（13.5 s，粗网格 5 517 节点 /
3 175 单元，S1~S4 求解、S5 因无温度场跳过；Word 报告 49 段 / 7 表）**。

> 本机没有 `MML2OMML.XSL`（未装 Office）时，Word 报告公式自动降级为文本，其余内容照常生成。

## 与共享内核的关系（必须照此理解）

```
blisk-fe-core      只"算"：几何 / gmsh / 周期配对 / .inp / ccx / .dat/.frd 解析
   ├── blisk-strength    静力 + 判据 + 报告（S1~S6）
   └── blisk-vibration   预应力模态 + 坎贝尔/FSM + 报告（V1~Vn 转速点）
```

交付包布局（`blisk-suite\`）里内核是**内部技能**，放在 `skills\_internal\` 下、不暴露给用户：

```
blisk-suite\skills\
├── blisk-strength\            # 暴露
├── blisk-vibration\           # 暴露
└── _internal\blisk-fe-core\   # 内部：只被上面两个技能调用
```

`scripts/blisk_strength/core.py` 的搜索顺序：`BLISK_FE_CORE` → 逐级向上
`blisk-fe-core/scripts`、`_internal/blisk-fe-core/scripts`、`skills/_internal/blisk-fe-core/scripts`、
`vendor/blisk-fe-core/scripts`。搜索用的是 `os.path.realpath`，所以技能目录被做成
目录联接（junction）后照样命中。找不到时打印三种处置办法并退出 2，不抛裸 `ImportError`。

## 核心工作流

### 1. 环境自检（首次部署 / 改内核后）

```bash
python scripts/run.py selftest          # 21 项（粗网格 5 个工况）
python scripts/run.py selftest --quick  # 只跑环境/参数/判据，不做求解
```

最后一行必须是 `共 21 项检查，失败 0 项`。基准值见文末「自检基准值」。

### 2. 无参数直接跑（默认算例）

```bash
python scripts/run.py analyze --out 报告.md
```

默认算例：48 叶、轴孔 40 mm / 轮缘 150 mm / 厚 40 mm、带榫头（r 140→165 mm，宽 14→10 mm，
轴向 24 mm）、GH4169、额定 15 000 r/min、超转 1.15、叶片质量 60 g / 质心 200 mm。
**默认没有温度场**：S5 标记跳过，结论即便全部通过也封顶为 **"降级使用"**。

### 3. 工况矩阵（S1~S6）

| 代号 | 工况 | 转速 | 叶片拉力 | 温度场 | 说明 |
|---|---|---|---|---|---|
| S1 | 零载参考 | 0 | 否 | 否 | 只校验装卡与网格，位移应≈0 |
| S2 | 额定离心 | 1.0× | 否 | 否 | 盘体基本工况 |
| S3 | 超转离心 | 1.15× | 否 | 否 | 轮缘/榫头塑性风险 |
| S4 | 额定离心 + 叶片拉力 | 1.0× | 是 | 否 | 榫头承载与轮缘局部弯曲 |
| S5 | 工作工况（离心+拉力+温度） | 1.0× | 是 | 是 | 热应力与热变形；**无温度场时跳过** |
| S6 | 超转 + 拉力 + 温度 | 1.15× | 是 | 是 | 最恶劣组合；**仅在有温度场时生成** |

超转倍数由 `overspeed_factor` 控制（缺省 1.15）。`--no-tenon` 时叶片拉力也无从施加
（`Has_tenon=False` → 不建榫头，S4/S5/S6 的 `CLOAD` 为空）。

### 4. 给温度场（取消"降级使用"封顶的前提）

```bash
python scripts/run.py analyze --temp-bore 150 --temp-rim 480 --out 报告.md
```

温度场按半径**线性插值**（轮毂 → 轮缘，榫头区允许 1.5 倍外延），只给一个值时按均匀温度。
热应变按 `α(T − T_ref)` 计入，`t_ref` 缺省 20 ℃。**材料 E/ρ 不做高温折减**——
温度只带来热应力，不带材料软化，报告第 6 章会写明。

### 5. 判据覆盖（许用应力与安全系数）

```bash
python scripts/run.py analyze --sigma-y 1.0e9 --sigma-b 1.3e9 --out 报告.md
python scripts/run.py analyze --sigma-allow 6.0e8 --out 报告.md
python scripts/run.py analyze --criteria 判据.json --out 报告.md
```

许用应力取下列各口径的**最小值**：

- 材料库 `allow` × `sf_allow`（缺省 1.0）——`GH4169` 库值 900 MPa；
- `σ0.2 / sf_yield`（缺省 1.5），**仅在用户给出 σ0.2 时生效**；
- `σb / sf_ult`（缺省 2.4），**仅在用户给出 σb 时生效**；
- 超转工况（S3/S6）改用 `σ0.2 × overspeed_yield_ratio`（缺省 1.0，即允许到屈服边界）。

未给 σ0.2 / σb 时不参与评定，不会凭空假设强度值；报告"依据"列会写出实际用的口径。

### 6. 其它常用覆盖

```bash
python scripts/run.py preset --out 参数.json           # 26 项参数 + 6 项判据（含来源/置信度）
python scripts/run.py analyze --params 参数.json --out 报告.md
python scripts/run.py analyze --material TC4 --no-tenon --n-blades 40 --overspeed 1.2 ...
python scripts/run.py analyze --set lc=0.012 --set lc_tenon=0.004 ...   # 覆盖任意字段
```

`--params` 的 JSON 结构就是 `preset` 的输出（`{"r_bore": {"value": 0.04, "unit": "m",
"source": "用户给定", "confidence": "确定"}, ...}`），也接受裸值；兼容 impeller 版的
`{"_material": "GH4169"}` 写法。`--criteria` 可只给要覆盖的键。

### 7. 输出

- **markdown 报告**（`--out`）：结论摘要 + 8 个一级章节 —— 1 对象与输入条件 / 2 建模与假设 /
  3 分析方法与工况矩阵 / 4 网格与数值校核 / 5 计算结果 / 6 判据评定 / 7 适用边界与限制 /
  8 后续工作建议。含输入清单（来源 + 置信度）、工况矩阵表、各工况应力与变形表、判据表、
  逐工况评定表。
- **Word 报告**（`--out-docx`）：套 `assets/文档模板.docx` 的样式（`Title` / `heading 1` /
  `正文文` / `公式` / `表格` / `图片格式` / `Caption`），表格用 `Table Grid`，与 markdown 逐节对应。
  有插图时用 `图片格式` 样式 + `SEQ 图` 自动图号 + `REF` 交叉引用（图题后自动生成
  "……见图 N"的引用句），并调用 `fix_drawing_ids` 把正文图形的 `wp:docPr/@id` 避开
  页眉页脚已占用的 id（不撞号）。正文里的 `**强调**` 在 Word 中转为真正的加粗 run、
  反引号代码词去掉记号，不会出现 markdown 星号。
- **插图**（`--figs`，缺省 `<报告目录>\figs\`）：S3（无则最后成功工况）的 σ_vm 与 u_r
  三维云图（matplotlib，4 或 2 个扇区复制，仅用于形态展示）、`conv.png` 网格敏感性对照柱状图；
  `--no-figs` 关闭。没装 matplotlib 自动跳过。
- **推送独立前端**（`--viewer http://127.0.0.1:8123`，或环境变量 `BLISK_VIEWER`）：
  把网格（mm）、各工况 σ_vm/u_r/|u| 场量、汇总表推给 `blisk-viewer`（`POST /api/push`）；
  前端没起时静默落盘到 `blisk-viewer\data\state_strength.json`（`--no-dump` 关闭落盘）。
  推送失败**不影响**求解与报告。
- 参数阻断时 `--out` 仍会写一份"0 阻断说明"报告并列出全部问题。

退出码：`0` = 通过或降级使用；`1` = 不通过 / 参数阻断；`2` = 环境或依赖问题。
（本技能没有 `--json`；需要程序化消费时直接调用 `analysis.analyze()` 拿字典。）

## 关键口径（全部实测，改代码前必读）

1. **每个工况一个独立 ccx job**：单个 `*STATIC` 步（无频率步），离心载荷用
   `*DLOAD…CENTRIF,ω²,x0,y0,z0,nx,ny,nz`，第二字段是 **ω²（rad²/s²）不是转速**。
2. **周期对称三件套顺序固定**：两条 `*SURFACE,NAME=…,TYPE=NODE` → `*TIE,CYCLIC SYMMETRY`
   （第一行 slave）→ `*CYCLIC SYMMETRY MODEL,N=,NGRAPH=1`；`POSITION TOLERANCE` 在 SI 下
   必须显式给小值（本技能用 `2e-5 m`），照抄官方示例的 `1.` 等于 1 m 容差。
3. **轴孔固定集必须剔除左切割面（周期从面）节点**，否则报
   `*ERROR in cascade: … dependent side of a MPC and a SPC`（`blisk.nsets_for_deck` 已处理）。
4. **叶片拉力按径向分布力施加在榫头顶面**，合力大小 = `F = m·ω²·r_com`（自检校验合力误差 < 1e-9）。
   取节点坐标必须**按 `NTENON` 的 tags 顺序**，不能用 `np.isin`（按网格顺序返回会错位，
   径向方向整体偏转，实测 S4 峰值曾从 518 MPa 错误地偏到 752 MPa）。
5. **S3/S2 峰值应力比应 ≈ k²**（载荷都 ∝ ω²）：自检验收 ±5%；实测 1.323 vs 理论 1.322。
6. **轴孔面全固定会严重高估热应力**：径向热膨胀被完全约束，S5/S6 的轴孔热应力（本算例
   1365/1423 MPa，其中 σθ 只有 54/104 MPa）主要来自这一约束，不是真实热应力。
   报告第 7 章已写明：正式评定应改为轴-盘联合模型或径向弹簧支承。
7. **温度场线性插值、材料不折减**：只计入 `α(T−T_ref)`；E/ρ 与许用应力均为常温值，
   高温折减要用户显式给（`--sigma-y/--sigma-b/--sigma-allow` 或 `--set`）。
8. **结论等级**：`不通过`（任一工况 σ_vm > 许用，或位移超限）；`通过`（全部满足且无告警）；
   无温度场且本应"通过" → 封顶 **"降级使用"**（`params.capped_conclusion`）；工况被跳过
   也会把"通过"降为"降级使用"。

## 脚本布局

```
blisk-strength/
├── SKILL.md / INSTALL.md / requirements.txt
├── assets/文档模板.docx          # Word 报告样式卡片
├── references/
│   ├── params.md                # 26 项字段 / 缺省值 / 材料库 / 校验规则
│   ├── criteria.md              # 6 项判据、许用应力取值逻辑、结论等级
│   └── cases.md                 # S1~S6 工况矩阵、命令示例、实测记录、坑表
└── scripts/
    ├── run.py                   # CLI：preset / analyze / selftest
    └── blisk_strength/
        ├── core.py              # 定位并装载 blisk-fe-core、探测 ccx
        ├── params.py            # 字段规格、材料库、几何/拉力/温度场、校验、结论封顶
        ├── model.py             # 工况矩阵 + 逐工况 .inp + 求解 + 指标提取
        ├── criteria.py          # 判据（可配置）+ 评定
        ├── analysis.py          # 主流程（A 档参照 + B 档 FE + 评定）
        ├── report.py            # 结论摘要 + 8 章 markdown + Word（套模板）
        └── selftest.py          # 21 项回归自检
```

## 参数与判据明细

- 字段清单（26 项）、缺省值、材料库、校验规则：`references/params.md`
- 判据阈值、许用应力取值逻辑、结论等级：`references/criteria.md`
- 工况矩阵、命令与实测记录：`references/cases.md`

写报告或回答参数问题时**先查这几个文件**，不要凭记忆报数值。

## 自检基准值（换机器 / 换 ccx 构建后必须复现）

自检算例：N=48、默认几何与榫头、`lc=0.012`、`lc_tenon=0.004`、GH4169、15 000 r/min、
1.15 超转、无温度场（S5 跳过）。

| 项目 | 基准 |
|---|---|
| 单元类型 | 全为 C3D10 |
| 周期配对 | 100%（残差 1e-16 m 量级） |
| 节点集 | `NHOLE` / `NRIM` / `NTENON` 非空；固定集已剔除周期从面节点 |
| 榫头顶面 | 节点到 `r = r_top` 平面距离 max|Δ| = 0（≤1e-9 m） |
| S1 零载 | `u_max < 1e-9 m` |
| S2 轴孔 σθ | `0 < σθ ≤ 1.05 × ρω²r_out²`（实测 174.6 MPa，上界 457.5 MPa） |
| S3/S2 峰值比 | `≈ k²`（1.323 vs 1.322，偏差 < 5%） |
| S4 榫头顶 u_r | > 0（拉力已生效） |
| 榫头径向合力 | = `F_blade`（误差 < 1e-9） |
| 判据可配置 | `sf_allow=0.01` → 改判"不通过" |

**默认网格（`lc=0.006`）整盘细算实测**（6 个工况、21 742 节点 / 13 599 单元，
温度 150/480 ℃，σ0.2=1.0 GPa、σb=1.3 GPa）：

| 工况 | σ_vm,max / MPa | σθ 轴孔 / MPa | u_r 榫头顶 / mm | 许用 / MPa | 判定 |
|---|---|---|---|---|---|
| S2 额定离心 | 406.5 | 191.4 | 0.060 | 541.7 | 通过 |
| S3 超转离心 | 537.6 | 253.1 | 0.079 | 541.7 | 通过 |
| S4 额定 + 拉力 | 521.7 | 229.0 | 0.090 | 541.7 | 通过 |
| S5 工作工况 | 1365.2 | 53.7 | 0.991 | 541.7 | 不通过（轴孔全固定导致热应力虚高） |
| S6 超转 + 拉力 + 温度 | 1422.9 | 104.4 | 1.020 | 541.7 | 不通过 |

（S5/S6 的高应力是"轴孔全固定"约束造成，见关键口径第 6 条；不要当成材料失效结论。）

## 变更记录

| 日期 | 变更 |
|---|---|
| 2026-11-02 | 首版。21 项自检全绿；S1~S6 工况链路（含温度场）跑通；报告缺省项清单压缩为前 8 项 + 计数；新增"轴孔全固定会严重高估含温度场工况轴孔热应力"的适用边界说明。 |
