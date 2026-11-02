# blisk-strength —— 安装说明

本技能不单独成链：它依赖共享内核 `blisk-fe-core`（几何 / gmsh / CalculiX / 结果解析），
自身只做强度工况、判据与报告。交付包是**单个文件夹**，三个技能与 `ccx` 都在里面：

```
blisk-suite\
├── skills\blisk-strength\            # 本技能
├── skills\blisk-vibration\           # 振动（本技能不调用，但随包交付）
├── skills\_internal\blisk-fe-core\   # 必需：FE 内核（内部使用，不暴露）
└── env\ccx\bin\ccx.exe               # CalculiX（非 pip，随包交付）
```

## 一、安装（4 步）

**1. 放目录**

整个 `blisk-suite` 文件夹可以放在任意位置（含中文路径），**不需要**把技能摊到某个
"技能目录"里。若要让它出现在 Trae 的技能列表，用目录联接把两个暴露技能接过去
（内核不接），做法见 `blisk-suite\README.md` 第 5 节：

```powershell
New-Item -ItemType Junction -Path "$env:USERPROFILE\.trae-cn\skills\blisk-strength" `
  -Target "<...>\blisk-suite\skills\blisk-strength"
```

**2. 确认 ccx**

`ccx.exe` 与同目录 DLL 已在 `blisk-suite\env\ccx\bin\`，内核 `runner.find_ccx()` 会从技能
目录逐级向上找到它，不用设环境变量。要换版本就替换该目录，或 `set BLISK_CCX=D:\ccx\ccx.exe`。

ccx 从哪来（conda-forge 包 → 解 zstd → 补 8~9 个运行期 DLL）见
`blisk-fe-core/INSTALL.md` 第二节，那份文档是唯一权威记录。

**3. 装 Python 依赖**

```bash
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

只需计算 + markdown 报告：`numpy scipy gmsh`；要 Word 报告再加 `python-docx lxml`。
**不要装 meshio**（它对 `.frd` 没有读取器，内核自写解析）；也不需要 matplotlib（本技能不出图）。

**4. 自检**

```bash
cd <...>\blisk-suite\skills\blisk-strength
python scripts\run.py selftest
```

必须看到最后一行 `共 21 项检查，失败 0 项`（粗网格，约 14 s，4 个 ccx 工况）。
只看环境/参数/判据（不求解，秒级）：`python scripts\run.py selftest --quick`。

> 环境里 `python` 不在 PATH 时，Windows 用 `py -3.11 scripts\run.py selftest`。

## 二、基准值（自检算例：N=48、lc=0.012、无温度场）

| 项目 | 基准 |
|---|---|
| 网格 | 5 517 节点 / 3 175 单元，全 C3D10 |
| 周期配对 | 617/617，残差 1.67e-16 m |
| 榫头顶面 | 节点到 `r_top` 平面 max|Δ| ≈ 2.8e-17 m |
| S2 轴孔 σθ | 174.6 MPa（上界 `ρω²r_out²` = 457.5 MPa） |
| S3/S2 峰值比 | 1.323（理论 k² = 1.322） |
| S4 榫头顶 u_r | 9.37e-05 m > 0 |
| 榫头径向合力 | 2.961e+04 N = `F_blade` |
| 结论 | 降级使用（S5 无温度场被跳过） |

换机器或换 ccx 构建后数值允许有 1% 级差异（BLAS 后端不同），但**S3/S2 ≈ k²、
S1 位移≈0、S4 拉力生效**这三条必须成立。

## 三、试跑

```bash
# 默认参数 → markdown（默认网格 lc=0.006，21 742 节点，6 个工况）
python scripts\run.py analyze --out 报告.md

# 默认参数 → Word
python scripts\run.py analyze --out-docx 报告.docx

# 带温度场（生成 S5/S6，取消"降级使用"封顶）
python scripts\run.py analyze --temp-bore 150 --temp-rim 480 --out 报告.md

# 给 σ0.2 / σb，让判据改用屈服与抗拉口径（否则只用材料库许用应力）
python scripts\run.py analyze --sigma-y 1.0e9 --sigma-b 1.3e9 --out 报告.md

# 覆盖任意字段 / 判据
python scripts\run.py preset --out 参数.json
python scripts\run.py analyze --params 参数.json --criteria 判据.json --out 报告.md
python scripts\run.py analyze --set lc=0.012 --set lc_tenon=0.004 --out 报告.md
```

## 四、常见问题

**`共享内核装载失败` / 找不到 `blisk-fe-core`**
把 `blisk-fe-core` 放到本级目录，或设 `BLISK_FE_CORE=<...>\blisk-fe-core\scripts`。
错误信息里会列出已搜索的全部路径。

**`未找到可用的 CalculiX（ccx）`**
按第一节第 2 步放 `_vendor\ccx\bin\ccx.exe`，或设 `BLISK_CCX`。
若 ccx 启动即以 `0xC0000135`（-1073741515）退出，是缺 DLL，用
`blisk-fe-core\_vendor\ccx\pe_imports.py` 查导入表补齐。

**`*ERROR in cascade: … dependent side of a MPC and a SPC`**
轴孔固定节点中混入了周期从属面（左切割面）节点。`blisk.nsets_for_deck` 已自动剔除；
若自行改约束集，务必同样剔除。

**S1 位移不是 0 / S4 榫头位移为 0**
前者说明装卡或网格有问题；后者说明叶片拉力没施加（`has_tenon=False` 或
`include_blade_pull` 关闭，或 `NTENON` 为空）。看日志里的 `S4 … 求解中`。

**报告始终是"降级使用"**
按判据口径这是正常结果：没给温度场时 S5 被跳过、热应力未评估，结论封顶。
用 `--temp-bore/--temp-rim` 重算；若给了温度场仍是"降级使用"，看第 6 章的告警项。

**含温度场的工况应力高得离谱（>1000 MPa）**
先看第 7 章：轴孔面按**全固定**处理，径向热膨胀被完全约束，会严重高估轴孔热应力。
这不是材料失效结论。正式评定应改轴-盘联合模型或径向弹簧支承。

**判据"依据"列显示 `σ_allow×1`**
说明没给 σ0.2 / σb，用的是材料库许用应力（GH4169 900 MPa）。按型号规范补
`--sigma-y/--sigma-b/--sigma-allow`，或改 `criteria` 的安全系数。

**Word 报告公式是纯文本**
机器没装 Office（缺 `MML2OMML.XSL`）。不影响其余内容；装 Office 后自动恢复 OMML 公式。

## 五、内容清单

```
blisk-strength/
├── SKILL.md                  # 技能主文档（触发条件、工作流、关键口径、基准）
├── INSTALL.md                # 本文件
├── requirements.txt          # Python 依赖
├── assets/文档模板.docx       # Word 报告样式卡片（Title / heading / 正文文 / 公式 / 表格 / caption）
├── references/
│   ├── params.md             # 26 项参数、材料库、校验规则
│   ├── criteria.md           # 6 项判据、许用应力取值逻辑、结论等级
│   └── cases.md              # S1~S6 工况矩阵、命令示例、实测记录、坑表
└── scripts/
    ├── run.py                # CLI：preset / analyze / selftest
    └── blisk_strength/
        ├── core.py           # 装载 blisk-fe-core、探测 ccx
        ├── params.py         # 字段规格、材料库、拉力/温度场、校验、封顶
        ├── model.py          # 工况矩阵 + 逐工况 .inp + 求解 + 指标提取
        ├── criteria.py       # 判据（可配置）+ 评定
        ├── analysis.py       # 主流程（A 档参照 + B 档 FE + 评定）
        ├── report.py         # 结论摘要 + 8 章 markdown + Word
        └── selftest.py       # 21 项自检
```
