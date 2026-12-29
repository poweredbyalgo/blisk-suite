---
name: blisk-suite
description: 涡轮叶盘（带榫头的涡轮盘/叶盘）强度与振动仿真套件：gmsh 建 1/N 扇区三维实体、CalculiX 周期对称静力/预应力模态、应力与固有频率提取、许用应力与 FSM 评定，输出 8 章 markdown/Word 报告，并自带零依赖三维可视化前端（blisk-viewer，无需 node/npm）。当用户要做涡轮盘/叶盘强度、应力、超转、热应力、静强度校核、固有频率、模态、节径、坎贝尔图、共振校核、频率分离裕度，或问「这个盘强度够不够 / 会不会共振」时使用。
agent_created: true
license: 内部自用
---

# 涡轮叶盘强度 / 振动仿真套件（单包交付）

本目录就是交付包根：技能、共享内核、CalculiX、样例几何、结果前端全在里面。
**只依赖 Python 库；前端零依赖（纯浏览器 WebGL + Canvas），不要 npm / node / 前端构建。**

```
<包根>\
├── SKILL.md / AGENTS.md          # 本文件 / 智能体操作约定
├── README.md / PROGRESS.md       # 人类说明 / 实测记录
├── install_deps.py               # Python 依赖安装与检查
├── start_viewer.py               # 一键启动结果前端（后台）
├── requirements.txt / VERSION
├── skills\
│   ├── blisk-strength\           # 静强度（S1~S6、许用应力评定）
│   ├── blisk-vibration\          # 振动（预应力模态、坎贝尔、FSM）
│   └── _internal\blisk-fe-core\  # 共享内核（不单独暴露，两个技能自动定位）
├── blisk-viewer\                 # 结果展示前端（标准库 HTTP + 静态页）
├── env\ccx\bin\                  # CalculiX 2.23（ccx.exe + DLL）
├── samples\turbine_blisk.step    # 样例几何
├── examples\reports\             # 样例报告输出（参考）
└── reports\                      # 建议的报告输出目录
```

## 使用顺序（照做即可）

所有命令从**包根目录**执行（路径含中文/空格也可以）。`python` 不在 PATH 时用 `py -3.11`。

```powershell
# 1) 一次性安装 Python 依赖（numpy/scipy/gmsh + Word/插图可选包）
python install_deps.py

# 2) 启动结果前端（后台，打印 URL 后返回；--no-open 不开浏览器）
python start_viewer.py

# 3) 跑强度（样例几何；报告写进 reports\）
python skills\blisk-strength\scripts\run.py analyze ^
  --step samples\turbine_blisk.step --set lc=0.003 ^
  --out reports\strength\strength.md --out-docx reports\strength\strength.docx

# 4) 跑振动（EO 必填：上下游静子叶片数）
python skills\blisk-vibration\scripts\run.py analyze ^
  --step samples\turbine_blisk.step --set lc=0.003 ^
  --eo-up 28 --eo-down 36 --nd-max 4 ^
  --out reports\vibration\vibration.md --out-docx reports\vibration\vibration.docx ^
  --json reports\vibration\vibration.json
```

- 技能会**自动探测** `http://127.0.0.1:8123` 上的前端并把网格/场量/图表推过去；
  不写 `--viewer` 也行。换端口：`--viewer http://127.0.0.1:9000` 或环境变量 `BLISK_VIEWER`。
- 前端没启动时数据**静默落盘**到 `blisk-viewer\data\`，之后启动前端会自动回放；
  不影响求解与报告。
- 报告目录与文件名由 `--out/--out-docx/--json` 决定；技能目录内不产生运行产物。

## 两个子技能

| 需求 | 技能 | 入口 |
|---|---|---|
| 静强度 / 超转 / 热应力 / 榫头承载 / 许用应力与安全系数 | `blisk-strength` | `skills\blisk-strength\SKILL.md` |
| 固有频率 / 节径 / 坎贝尔图 / 共振交点 / FSM | `blisk-vibration` | `skills\blisk-vibration\SKILL.md` |

- 两个技能只做「口径」（工况、判据、报告），建模/网格/求解由 `skills\_internal\blisk-fe-core` 完成。
- 详细参数、判据、工况矩阵分别见各技能的 `references\params.md`、`criteria.md`、`cases.md`。
- `ccx` 由内核逐级向上找 `env\ccx\bin\ccx.exe`，无需安装；换版本设 `BLISK_CCX`。

## 关键约定（避免走弯路）

1. **不要** `npm install` / 不要引入 three.js；`blisk-viewer` 是手写 WebGL + Canvas，只要浏览器。
2. **不要**装 `meshio`（没有 `.frd` 读取器，内核自写解析）。
3. **不要**把报告或中间文件写进 `skills\`；用 `reports\`。
4. 材料/转速/叶片数/温度等输入要来自用户或设计资料，缺省值只是占位（报告里会标「缺省」）。
5. 振动激励阶次 `--eo-up/--eo-down` 必填，不按「叶片数 ± 1」估算。

## 自检（换机器后先跑一次）

```powershell
python skills\blisk-strength\scripts\run.py selftest --quick   # 秒级：环境/内核/参数/判据
python skills\blisk-vibration\scripts\run.py selftest --quick
python skills\blisk-strength\scripts\run.py selftest           # 粗网格求解，约 15 s
python skills\blisk-vibration\scripts\run.py selftest          # 约 2 min
```

退出码：`0` 通过/降级使用，`1` 不通过或参数阻断，`2` 环境/依赖问题（会打印处置办法）。

## 排错速查

| 现象 | 处置 |
|---|---|
| `共享内核装载失败` | 保持 `skills\{blisk-strength,_internal/blisk-fe-core}` 相对位置，或设 `BLISK_FE_CORE` |
| `未找到 CalculiX（ccx）` | 确认 `env\ccx\bin\ccx.exe` 与 DLL 完整，或设 `BLISK_CCX` |
| 前端打不开 / 端口占用 | `python start_viewer.py --port 8124`，技能加 `--viewer http://127.0.0.1:8124` |
| 报告结论固定「降级使用」 | 没给温度场 → S5 跳过；补 `--temp-bore/--temp-rim` |
| Word 公式是纯文本 | 机器无 Office（缺 `MML2OMML.XSL`），其余内容照常 |

## 已知限制（读结论前先看）

1. 轴孔面全固定：含温度场时轴孔热应力被显著高估，正式评定应改轴-盘联合模型。
2. STEP 叶身与轮缘相切（样例几何）：叶根是应力奇异点，**评定值非网格无关**；
   要拿最终结论须改几何（过渡圆角/真实榫槽）或改接触建模。
3. 无温度场时强度结论封顶「降级使用」。
4. 前端只展示、不重算；数值口径以报告为准。
