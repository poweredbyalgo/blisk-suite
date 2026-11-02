# blisk-vibration —— 安装说明

本技能不单独成链：它依赖共享内核 `blisk-fe-core`（几何 / gmsh / CalculiX / 结果解析），
自身只做振动口径与报告。交付包是**单个文件夹**，三个技能与 `ccx` 都在里面：

```
blisk-suite\
├── skills\blisk-vibration\           # 本技能
├── skills\blisk-strength\            # 强度（本技能不调用，但随包交付）
├── skills\_internal\blisk-fe-core\   # 必需：FE 内核（内部使用，不暴露）
└── env\ccx\bin\ccx.exe               # CalculiX（非 pip，随包交付）
```

## 一、安装（4 步）

**1. 放目录**

整个 `blisk-suite` 文件夹可以放在任意位置（含中文路径），**不需要**把技能摊到某个
"技能目录"里。若要让它出现在 Trae 的技能列表，用目录联接把两个暴露技能接过去
（内核不接），做法见 `blisk-suite\README.md` 第 5 节：

```powershell
New-Item -ItemType Junction -Path "$env:USERPROFILE\.trae-cn\skills\blisk-vibration" `
  -Target "<...>\blisk-suite\skills\blisk-vibration"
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
cd <...>\blisk-suite\skills\blisk-vibration
python scripts\run.py selftest
```

必须看到最后一行 `共 26 项检查，失败 0 项`（约 115 s，3 个 ccx job）。
只看环境/参数/判据（不求解，秒级）：`python scripts\run.py selftest --quick`。

> 环境里 `python` 不在 PATH 时，Windows 用 `py -3.11 scripts\run.py selftest`。

## 二、基准值（自检算例：N=48、lc=0.012、nd 0..2、每族 2 阶）

| 项目 | 基准 |
|---|---|
| 网格 | 5 517 节点 / 3 175 单元，全 C3D10 |
| 周期配对 | 617/617，残差 1.67e-16 m |
| 0 r/min 频率 | ND0 2079.9 / ND1 1892.5 / ND2 2340.7 Hz |
| 离心刚化 | 6/6 个模态随转速上升，拟合残差 0.00% |
| 最小 FSM | 43.43%（ND2 第 2 阶 vs EO=50） |
| 结论 | 降级使用（未给温度场） |

换机器或换 ccx 构建后，频率允许有 1% 级差异（BLAS 后端不同），但**结论等级、节径分族、
随转速上升的方向**必须一致。

## 三、试跑

```bash
# 缺省参数会被阻断（EO 必填，不估算）
python scripts\run.py analyze --out 报告.md

# 最小可用调用
python scripts\run.py analyze --rpm 15000 --eo-up 50 --eo-down 49 --out 报告.md

# 完整调用：markdown + Word + JSON
python scripts\run.py analyze --rpm 15000 --eo-up 50 --eo-down 49 --harmonics 1,2,3 ^
    --nd-max 4 --n-modes 3 --rpm-points 0,1,1.15 ^
    --out 报告.md --out-docx 报告.docx --json 结果.json

# 带温度场（取消"降级使用"封顶）
python scripts\run.py analyze --temp-bore 150 --temp-rim 480 --eo-up 50 --eo-down 49 --out 报告.md
```

Windows `cmd` 的续行符是 `^`；PowerShell 里用反引号 `` ` `` 或写成一行。

## 四、常见问题

**`共享内核装载失败` / 找不到 `blisk-fe-core`**
把 `blisk-fe-core` 放到本级目录，或设 `BLISK_FE_CORE=<...>\blisk-fe-core\scripts`。
错误信息里会列出已搜索的全部路径。

**`未找到可用的 CalculiX（ccx）`**
按第一节第 2 步放 `_vendor\ccx\bin\ccx.exe`，或设 `BLISK_CCX`。
若 ccx 启动即以 `0xC0000135`（-1073741515）退出，是缺 DLL，用
`blisk-fe-core\_vendor\ccx\pe_imports.py` 查导入表补齐。

**阻断：`上游静子叶片数（eo_upstream）缺失且无缺省值`**
这是设计行为：激励阶次必须由用户按实际设计给，不允许按"叶片数 + 1"之类的经验估算。
用 `--eo-up/--eo-down` 或 `--params` 给出上下游静子（导叶/扩压器）叶片数。

**阻断：`转速点必须包含额定转速`**
`--rpm-points` 是额定倍数（不是转速），且必须含 `1.0`（FSM 在该点评定）。

**阻断：`最大节径数超过 N/2`**
整圈 N 个扇区时高阶节径退化，`nd_max ≤ N//2`。

**求解很慢 / 动辄上十分钟**
多半是 `auto_nd` 把节径上限扩展了（N=48 + EO 16/20 → nd 20）。日志里有一行
`节径上限由 x 自动扩展到 y`。只想评关键激励时 `--set auto_nd=false`，
未覆盖 EO 会写成告警、结论封顶"降级使用"。

**频率不随转速变化**
静力步漏了离心载荷，或频率步没走 `PERTURBATION`。本技能已固定写对，若自行改 `modes.py`
务必保留 `deck.write_job(..., static=...)`。

**模态结果里出现 0.001 Hz 级频率**
转速 0 时省略了静力步，退化成自由-自由。`run_speed` 已固定写"只有约束的空静力步"，不要删。

**`*ERROR in cascade: … dependent side of a MPC and a SPC`**
周期从属面节点被同时 SPC。`blisk.nsets_for_deck` 会从 `NHOLE` 剔除左切割面节点；
自定义约束集时同样要剔。

**Word 报告公式是纯文本**
机器没装 Office（缺 `MML2OMML.XSL`）。不影响其余内容；装 Office 后自动恢复 OMML 公式。

**报告结论始终是"降级使用"**
按判据口径这是正常结果：没给温度场时热态预应力未评估，结论封顶。补
`--temp-bore/--temp-rim` 后重算。若给了温度场仍是"降级使用"，看第 6 章的告警项
（求解不完整、拟合残差过大、EO 超出节径范围等）。

## 五、内容清单

```
blisk-vibration/
├── SKILL.md                  # 技能主文档（触发条件、工作流、关键口径、基准）
├── INSTALL.md                # 本文件
├── requirements.txt          # Python 依赖（numpy / scipy / gmsh / python-docx / lxml）
├── assets/文档模板.docx       # Word 报告样式卡片（Title / heading / 正文文 / 公式 / 表格 / caption）
├── references/
│   ├── params.md             # 31 项参数、材料库、EO/转速点口径、校验规则
│   ├── criteria.md           # 3 项判据、评定逻辑、结论等级、实测算例
│   └── cases.md              # 工况矩阵、报告章节、命令示例、实测频率/交点、坑表
└── scripts/
    ├── run.py                # CLI：preset / analyze / selftest
    └── blisk_vibration/
        ├── core.py           # 装载 blisk-fe-core、探测 ccx
        ├── params.py         # 字段规格、材料库、激励阶次、转速点、校验、封顶
        ├── modes.py          # 建模 + 静力/模态 job + .dat 解析 + 模态矩阵
        ├── campbell.py       # 节径混叠、f²-ω² 拟合、交点转速、FSM
        ├── criteria.py       # 判据（可配置）+ 评定
        ├── analysis.py       # 主流程（auto_nd、逐转速、汇总）
        ├── report.py         # 8 章 markdown + Word
        └── selftest.py       # 26 项自检
```
