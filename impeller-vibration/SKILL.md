---
name: impeller-vibration
description: 航空发动机离心叶轮/叶盘（叶轮盘、离心叶轮）的整盘振动与模态分析：整盘模态求解、坎贝尔图共振校核、安全裕度（FSM）计算、三级验证与报告生成，以及从离心叶轮工程图 PDF 提取几何参数（直径、叶片数、弦长、厚度等）、读取 NX prt / Parasolid x_t 的盘体尺寸（本机装有 NX 时可自动调用 NX 直读 B-rep 并顺带导出 x_t）。当用户需要做叶轮/叶盘/离心叶轮振动计算、模态分析、共振校核、共振裕度、坎贝尔图，或从工程图 PDF / prt 模型解析叶轮几何参数后计算振动时使用此技能。
agent_created: true
license: 内部自用
---

# 离心叶轮振动计算

以整盘叶轮为主体的确定性振动分析：轮盘按轴对称实体 + 傅里叶节径展开，叶片按展开面内的板（出口安装角决定展开弦长与包角），二者在同一扇区内耦合求解，输出伞形（0 节径）及各阶节径模态、盘-叶耦合模态、共振交点和安全裕度。单叶片梁模型保留为参考解，用于与《开发总结报告》基准值对照。

数值全部由 `scripts/` 下的确定性代码完成，不调用商业有限元软件，不凭记忆推导。语言层只负责组织输入、调用脚本、转述结果。

## 何时使用

- 用户要求对离心叶轮 / 叶盘 / 叶轮盘做振动分析、模态分析、固有频率计算
- 用户要求做共振校核、坎贝尔图、节径（ND）分析、共振裕度（FSM）评估
- 用户提供离心叶轮工程图 PDF，要求提取几何参数并据此计算
- 用户需要一份格式固定的振动分析报告（markdown 或 Word docx）
- 用户要看振型图 / 坎贝尔图（Word 报告自带三张插图，也可 `--fig-dir` 单独导出 PNG）

## 依赖

- **Python 3.8+**（代码带 `from __future__ import annotations`）
- **numpy**（必需，核心计算）
- **PyMuPDF**（图纸解析必需；`fitz`。1.24.11 ~ 1.26.4 实测可用，**勿装 2.x**，2.x 会拖 onnxruntime）
- **olefile**（读 NX prt 必需；只用图纸/默认参数时不装也能跑）
- **python-docx + lxml**（仅生成 Word 报告需要；`--out-docx` 才触发）
- **matplotlib**（仅 Word 报告插图需要；缺失时报告照常生成、只是不含图；需 ≥3.7，3.11 实测可用）
- **Office 的 `MML2OMML.XSL`**（Word 报告公式转 OMML 需要；机器没装 Office 时公式自动降级为文本，其余内容照常生成）

已实测组合（Windows + Python 3.13）：numpy 2.5.4 / PyMuPDF 1.26.4 / matplotlib 3.11.2 / python-docx 1.1.2 / lxml 5.3.0 / olefile 0.47，自检 28 项全绿。依赖缺失时按此顺序安装：

```bash
pip install numpy pymupdf            # 核心 + 图纸解析
pip install olefile                  # 读 prt 时
pip install python-docx lxml         # 仅需 Word 报告时
pip install matplotlib               # 仅需 Word 报告插图时
```

离线内网：把 wheel 拷到本机，用 `pip install --no-index --find-links <wheel目录> numpy pymupdf ...`。

`run.py` 已内置依赖检查：缺 numpy 立即报错退出，缺 pymupdf 仅在走图纸解析时提示，缺 python-docx 仅在 `--out-docx` 时提示，缺 matplotlib 时只在 `--out-docx` 且未加 `--no-figs` 时给一行提示、报告仍正常生成。

装机（放到 `.workbuddy/skills/`）、依赖清单 `requirements.txt`、以及各类报错处置，见同级 `INSTALL.md`。

## 核心工作流

### 1. 环境自检（首次或改代码后）

```bash
python scripts/run.py selftest
```

全绿（28 项 / 6 组）才继续。基准值（默认 14 叶）：单叶片一阶 632.009 Hz，整盘主模态（α_d 最大）ND0 第 5 阶 3034 Hz，最小裕度 5.14%（激励阶次为低阶 1/2/3 + 上下游静子叶片数 16/20）；整盘共 40 个模态（8 节径 × 5 阶）。

### 2. 无图纸：直接用默认参数

```bash
python scripts/run.py analyze --out 报告.md
```

默认参数见 `references/params.md` 第 1 节。默认算例：14 叶片、叶根/叶尖半径 140/255 mm、TC4、额定 12000 r/min。

### 3. 有图纸：先解析，再分析

```bash
python scripts/run.py parse 某叶轮工程图.pdf          # 查看候选参数与置信度
python scripts/run.py analyze --pdf 某叶轮工程图.pdf --rpm 12000 \
    --upstream 16 --downstream 20 --out 报告.md
```

图纸解析对每个参数标注来源与置信度（确定/估计/缺省）。**工程图一般不标额定转速**，必须用 `--rpm` 显式指定，或明确告知用户"转速沿用默认值，需按设计点确认"。

**静子叶片数必须用 `--upstream` / `--downstream` 显式给出**：叶轮图纸不含静子，激励阶次无法从图上读取。缺这两项时程序直接阻断并列出缺失字段，不会沿用默认算例的数值，也不会把预置值标成"图纸"来源。若用户未提供，应向用户索取上下游静子（导叶/扩压器）叶片数。

### 4. 有 3D 模型：从 prt / x_t 读盘体尺寸

```bash
python scripts/run.py analyze --prt 盘体.prt --rpm 30000 --upstream 16 --downstream 18 --out 报告.md
```

**三条读取路径，程序按优先级自动选择，不需要用户手工导中间文件：**

| 优先级 | 情况 | 做法 | 精度 |
|---|---|---|---|
| 1 | 本机装了 NX（读 `UGII_BASE_DIR`，或扫 `X:\Program Files\Siemens\NX *`） | 自动调 `run_journal.exe`，让 NX 打开部件、遍历 B-rep 读圆柱面半径 / 平面 / 包围盒 | **精确**；同时把 Parasolid 文本导出到 `<prt同名>.x_t`，并附 `<x_t>.json` 旁注 |
| 2 | 无 NX，但手上有 `.x_t` + 同名 `.json` 旁注 | 直接读旁注 | 与 NX 直读**完全一致**（可移植：有 NX 的机器上导一次，无 NX 的机器照样用） |
| 3 | 无 NX，只有 `.x_t` 纯文本 | 从文本中的子午面点云反推 | 近似值（confidence=估计） |

**NX 直读的实测 API（NX 11.0.0.33 验证过，改之前必须重测）**

- `ufs.Modeling.AskFaceData(face_tag)` → `(type, point[3], dir[3], box[6], radius, rad_data, norm_dir)`，面类型 16=圆柱 17=锥 18=球 19=环 22=平面 43=BSurf
- `ufs.ModlGeneral.AskBoundingBox(body_tag)` → `[xmin, ymin, zmin, xmax, ymax, zmax]`
- `ufs.Ps.ExportData([body_tag, ...], out_path)` → 写出 `FORMAT=text` 的 `.x_t`
- 坑：`ufs.Modl` 里**没有** `AskFaceData`（NX 11 把 Modl 拆成 Modl / ModlGeneral / Modeling），放错会报 `AttributeError`

实现位置：`scripts/impeller_agent/nx_bridge.py` + `assets/nx/extract_geom.py`（journal 模板）。

**两个易错的判定规则，务必照此**

- **回转轴** = 包围盒中"某一维 min=0、另两维关于 0 对称"的那一维。**不能用"最长跨度"判断** —— 薄盘的轴向跨度恰恰是最短的。
- **轴孔半径** = **轴线上**圆柱面半径的最小值。偏心孔（螺栓孔/油孔）的 axis point 横向不为零，误当轴孔会把 2 mm 偏心孔报成孔径。

**能力边界（必须如实告知，不要承诺"什么 prt 都能读"）**

| 文件类型 | 无 NX 时 | 说明 |
|---|---|---|
| NX `.prt`（NX 能打开） | 取决于本机有无 NX | 有 NX 精确；无 NX 且内嵌 Parasolid 为 binary 时**不能**（变长编码，实测扫 double/float 精确值命中 0 个） |
| `.x_t` + 同名 `.json` 旁注 | 能 | 与 NX 直读一致 |
| `.x_t` 纯文本 | 能（近似） | 坐标明文；但对非 Y 轴向的回转体，反推会失败 |
| `.x_b` 二进制 | 不能 | 需转 `.x_t` |

**只读出 3 个盘体尺寸**：`bore_radius` / `tip_radius`（外缘半径）/ `axial_length`。**不读**叶片数、叶根半径 `hub_radius`、进口轮盖半径、转速、材料。

盘体外缘常小于默认算例的叶根半径（默认 140 mm），此时输入校验会直接阻断并报"叶高为负"——这是**参数不全**，不是读取出错，须用 `--params` 补上叶片侧半径。

`IMPELLER_NO_NX=1` 可强制跳过 NX、只走纯 Python（批量或离线环境用）。

### 5. 自定义参数覆盖

用 `--params params.json` 覆盖任意字段。JSON 结构参考 `run.py preset` 的输出：`{"blade_count": {"value": 14, "unit": "-", "source": "…", "confidence": "确定"}, …}`。材料牌号用键 `"_material"` 传字符串（如 `"TC4"`），会连带带入材料库的 E/ρ/ν。

### 6. 输出

- 报告 markdown：`build_markdown(result)` 生成，与网页版「导出报告」逐字一致，含结论等级、建模思路、整盘模态表、共振表、安全裕度、三级验证、输入清单（来源+置信度）。
- **Word 报告**：`--out-docx 报告.docx` 生成，套用模板样式卡片（`assets/文档模板.docx`，遵循 608word 规则）：段落只套模板样式零直接格式、公式走 Word 原生 OMML（MathType 同源）、表格题注可交叉引用（caption + SEQ 域 + `_Ref` 书签）、表格外框与表头下边 1.5 磅内部 0.5 磅、文字水平+垂直居中、跨页表头自动重复。内容与 markdown 版逐节对应。
- **插图**（需 matplotlib，`--no-figs` 可关）：三张图与网页版同源同数据，300 dpi 内嵌，图题用 `caption` 样式 + `SEQ 图` 域 + 书签，正文用 `REF` 域交叉引用。

  | 图 | 内容 | 位置 |
  |---|---|---|
  | 图 1 | 轮盘子午剖面振型（取最低阶轮盘主导模态；`coolwarm` 色标读轴向位移正负，变形放大 5%·r，前表面/背面分开画） | 第 2 章表 2 之后 |
  | 图 2 | 各节径整盘振型（每节径取轮盘参与度最高阶，极坐标云图 + 节径线） | 第 2 章图 1 之后 |
  | 图 3 | 坎贝尔图（前三阶模态曲线 + EO 激励线 + 共振点 + 额定转速线） | 第 3 章共振表之后 |

  插图默认写临时目录、生成后即删；`--fig-dir 目录` 可保留 PNG 供单独复用。
- 完整结果 JSON：`--json out.json`，供程序化消费（键：`blisk`/`resonance`/`fsm`/`verification`/`checklist`/`shapes`/`campbell`/`stages` 等）。

```bash
python scripts/run.py analyze --out-docx 报告.docx                 # 默认参数 -> Word 报告（含 3 张图）
python scripts/run.py analyze --pdf 图.pdf --rpm 12000 \
    --out-docx 报告.docx --template 我的模板.docx                  # 图纸 -> 自定义模板 Word 报告
python scripts/run.py analyze --out-docx 报告.docx --no-figs       # 纯文字报告（无需 matplotlib）
python scripts/run.py analyze --out-docx 报告.docx --fig-dir figs  # 同时保留 PNG
```

Word 报告公式编号按排版顺序 1..3（离心刚化、坎贝尔判据、频率分离裕度），正文变量（如 α_d、f_n）行内公式化，下标缩放与斜体与显示式一致。

**排版陷阱（改报告生成器时勿踩）**：模板 `caption` 样式自带 `keepNext`，表题靠它绑定下方表格；图题必须显式 `keep_with_next=False`，否则「图-题-下一张图-下一题-正文」会被连成一条不可分链，整块被推到下一页、腾出大片空白。图片段则要 `keep_with_next=True` + 图题 `keep_together=True`，保证图与题同页、题注不劈两页。

## 关键口径（必须如实转述，不得含糊）

- **激励阶次来源（硬口径）**：行波共振的激励阶次 EO 由**低阶 1/2/3**（不平衡、不对中等固定来源）与**上下游静子叶片数**构成，二者缺一不可。上下游静子叶片数是共振判据的输入，**必须由用户按实际设计值给出，不允许按「叶片数 + 1」之类经验估算**；其余激励只看实际设计的静子叶片数。每个 EO 经叶片数差拍混叠到有效节径 nd = EO mod B（若 nd > B//2 取 nd = B − nd）后再与模态频率相交。
- **置信度三档**：`确定`（图纸/材料库/用户给定）、`估计`（经验推理/几何推导）、`缺省`（按出口尺寸比例推算）。报告第 7 节输入清单逐字段标注，「估计」「缺省」项须提示用户以三维数模复核。
- **6 项子午型线缺省值**：进口轮毂/轮盖半径、轴孔半径、轴向长度、盘轴孔/外缘厚度，按出口尺寸比例推算（比例见 `references/params.md` 第 2 节），改叶根/叶尖半径会联动重算；用户手填过的项不覆盖。
- **叶根半径可能是推导值**：图纸常只给出口直径 D₂ 与出口叶高 b₂，叶根半径 = D₂/2 − b₂，属「图纸推导」，不是直接读数。
- **图纸解析边界**：仅处理带文本层的 PDF；扫描件（无文本层、纯位图）返回 `ok=False` 并说明需 OCR，本层不做图像识别。裸尺寸（无参数表、无直径符号归类依据的）只列出不归类，不猜。
- **结论等级**：`降级使用` 是部件级（叶片单件试验/阻尼数据）未完成时的正常初步结论，不是计算失败；判定依据看 `verification.verdict` 与 `fsm`。

## 脚本布局

```
scripts/
├── run.py                    # CLI 入口（preset / parse / analyze / selftest）
├── omml_lib.py               # MathML -> OMML 转换器（规则源自 608word，代码已内联自包含）
├── fix_drawing_ids.py        # 正文图片 docPr id 重排，避开页眉占用（备用）
└── impeller_agent/           # 计算内核（与网页版同源，只缺 gui.py / server.py 两个界面层）
    ├── agent.py              # 编排：analyze() 六层流水线，preset_example() 默认参数
    ├── drawing.py            # 工程图解析：parse_pdf() / to_payload()
    ├── params.py             # 字段规格、材料库、缺省比例、校验
    ├── geometry.py model.py diskfe.py bladefe.py blisk.py   # 几何 + 有限元
    ├── verify.py analysis.py  # 三级验证 + 解析解
    ├── report.py              # build_markdown()（markdown 报告）
    ├── report_docx.py         # build_docx()（Word 报告，套模板样式 + OMML 公式 + 插图）
    ├── figures.py             # 插图：子午剖面振型 / 各节径整盘振型 / 坎贝尔图（matplotlib 可选）
    └── selftest.py            # 回归自检
assets/
├── 文档模板.docx              # Word 报告样式卡片模板（heading/正文文/公式/表格/caption/Table Grid）
├── nx/extract_geom.py        # NX journal 模板（nx_bridge 调用，从 B-rep 直读盘体尺寸）
└── sample_drawings/          # 示例工程图（YLT-260-01-00.pdf 等）
```

## 参数与缺省值明细

字段清单（30 项）、默认参数、缺省比例、材料库，见 `references/params.md`。写报告或回答用户参数问题时，优先查该文件，不要凭记忆报数值。

## 变更记录（figures.py 整盘振型俯视绘制）

2026-10-29：整盘俯视振型（`_draw_mode_panel` / `fig_circumferential` / `fig_modes_by_order` 共用 `_blade_wedge`）修三处历史问题：

1. **叶片不越界**：`blade_geom.r` 铺到叶尖（YLT 例 130 mm），而盘面云图只到盘缘（112 mm），叶尖必然露到盘外。`_blade_wedge` 新增 `r_clip`，`_draw_mode_panel` 默认 `blade_clip=True` 按盘缘 ×0.995 截断，视图范围也只框到盘缘，不再被叶尖撑大。
2. **叶片与盘面同色相「隐身」**：叶片位移场与同半径处盘面轴向位移同源，同一 coolwarm 色标下带内颜色与背景完全一致，只剩边线可见（看起来「没画叶片」）。新增 `darken`（默认 0.30）把叶片填充向深蓝灰压深一档，分离「盘面振型」与「叶片几何」两个语义层，红蓝含义不变。
3. **叶片边界难辨**：轮廓线新增白色晕圈（`halo_lw`）再压深灰细线（`edge_lw`），在 9 片 × 大包角重叠近 5 层的场合也能看出每片的前后与走向。

口径不变：叶片着色仍按第 j 片相位 `cos(n·2πj/B)` 分组，n=0 伞形时全部同相；叶片位移场出口段（r 约 88 mm 以外）为零、该段灰白，属计算结果非渲染缺陷，正文与图注须照实说明。包角由常数 β₂ 从径向量积分得到，会高估（YLT 例达 193°），使俯视呈环向弧而非辐射状螺旋；修正须动几何内核并重算全部频率，故暂不改，报告注明即可。

## 变更记录（prt 直读：本机 NX 桥）

2026-11-02：`.prt` 此前只能读元数据 —— 内嵌 Parasolid 为 `FORMAT=binary`，纯 Python 实测不可解（扫 double/float 精确值命中 0 个、JT 流位打包压缩），必须由用户手工在 NX 里导 `.x_t`。现改为**程序自己调 NX**：

1. 新增 `scripts/impeller_agent/nx_bridge.py` + `assets/nx/extract_geom.py`（journal 模板）。`read_part()` 遇二进制 prt 时自动找本机 NX，把 prt 复制到纯 ASCII 临时目录（NX 的 Python 2.7 对中文路径不稳），跑 `run_journal.exe` 打开部件读 B-rep。
2. 顺带导出 Parasolid 文本到 `<prt同名>.x_t`，并写 `<x_t>.json` 旁注。旁注使 x_t 可移植到无 NX 的机器：读 x_t 时优先取旁注，值与 NX 直读一致。
3. 实测（NX 11.0.0.33 + `离心盘体_草图旋转.prt`）：轴 X、外缘 R 104.2 mm、轴向 94.6 mm、轴孔 R 8.5 mm（已正确排除 r=2.0 的偏心孔）；`analyze --prt` 端到端注入参数成功。
4. 修正两处判定规则：轴向用"某一维 min=0 且另两维关于 0 对称"，**不是"最长跨度"**（薄盘轴向恰恰最短）；轴孔只取**轴线上**的圆柱面（偏心孔不算）。
5. `prt_reader` 数值正则修掉双指数歧义（`83490e5e04` 这类十六进制残片会被误判成浮点而抛 ValueError），并先抹除 32 位 hex GUID 属性 id。

边界：NX 桥要求目标机器装有 NX（本机未装亦可，`read_part` 会跳过并回退纯 Python 路径，行为与之前一致，不报错）。

