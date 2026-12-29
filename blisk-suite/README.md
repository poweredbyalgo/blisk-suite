# blisk-suite —— 涡轮叶盘强度 / 振动仿真技能包（单文件夹交付）

本文件夹是**自包含**的：除 Python 全局 pip 库外，几何、网格、求解器、模板、样例、
前端、报告目录全在里面。整个文件夹可以原样拷到任意路径（含中文路径）直接使用；
发给同事就是一个 zip，解压后把整个文件夹交给智能体软件即可（先读 `SKILL.md` / `AGENTS.md`）。
**前端零依赖，不需要 node / npm。**

```
blisk-suite\                          # ← 交付包根（zip 内固定这个名字）
├── SKILL.md                          # ★ 顶层技能入口：触发条件与使用顺序
├── AGENTS.md                         # 智能体操作约定：命令、路径、硬约束
├── README.md                         # 本文件：布局、安装、运行、暴露方式
├── PROGRESS.md                       # 进展记录：架构决策、实测数字、已知限制
├── install_deps.py                   # Python 依赖安装/检查（一次性）
├── start_viewer.py                   # 一键启动结果前端（后台）
├── requirements.txt / VERSION
├── skills\                           # 三个技能
│   ├── blisk-strength\               # ★ 暴露给用户：静强度
│   ├── blisk-vibration\              # ★ 暴露给用户：振动（模态 / 坎贝尔 / FSM）
│   └── _internal\
│       └── blisk-fe-core\            # ✗ 不暴露：共享内核（只被上面两个技能调用）
├── blisk-viewer\                     # 结果展示前端（零依赖，第 5 节）
├── env\ccx\bin\                      # CalculiX 2.23（ccx.exe + 9 个运行期 DLL，约 39 MB）
├── samples\turbine_blisk.step        # 样例几何（32 叶涡轮叶盘，mm，10.7 MB）
├── reports\                          # ★ 建议的报告输出目录
└── examples\reports\                 # 样例报告输出（参考）
```

开发工作区也可以把 `blisk-viewer\` 放在本文件夹**平级**：
内核定位（`fe_core.viewer`）与 `start_viewer.py` 都会自动找包内/平级两种布局。

**报告不要写进技能目录**：技能只负责算和写文件，输出路径由 `--out/--out-docx/--json` 指定；
交付包里统一写到 `reports\`，技能目录内不保留任何运行产物。

结果展示前端 `blisk-viewer\` 不依赖本包的 Python 代码，技能只把网格/场量/图表数据
`POST /api/push` 给它，见第 5 节。

## 1 三个技能的关系

```
blisk-fe-core（内部）  只"算"：STEP 导入 / gmsh 建扇区 / 周期配对 / .inp 组装 / ccx / .dat·.frd 解析
   ├── blisk-strength（暴露）   静力工况矩阵 + 判据 + 8 章报告
   └── blisk-vibration（暴露）  预应力模态 + 坎贝尔图 + 频率扫描裕度 + 报告
```

- 两个暴露技能**不包含**任何求解代码，只做"口径"（工况、判据、报告）；
- 内核目录名带 `_internal` 前缀且放在子目录里，**不会**出现在技能列表里；
- 上层技能用 `scripts/blisk_strength/core.py`（振动侧 `blisk_vibration/core.py`）定位内核，
  搜索顺序：`BLISK_FE_CORE` → 逐级向上的 `blisk-fe-core/scripts`、`_internal/blisk-fe-core/scripts`、
  `skills/_internal/blisk-fe-core/scripts`、`vendor/blisk-fe-core/scripts`。
  用 `os.path.realpath` 向上找，所以技能目录被做成目录联接（junction）后照样命中。

## 2 首装：只装 Python 库（一次性）

```powershell
python install_deps.py          # 检查 + 安装（缺省清华源；--check 只检查）
```

等价的手工命令：

```powershell
py -3.11 -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

- 计算必需：`numpy`、`scipy`（只用 `cKDTree`）、`gmsh >= 4.11`（官方 wheel 自带 OCC）
- 要 Word 报告再加 `python-docx`、`lxml`（`requirements.txt` 里已含）
- **不要装** `meshio`（5.3.5 没有 frd 读取器，内核自写解析）
- 报告插图与结果前端都**可选**：插图要 `matplotlib`（没装就自动跳过，正文表格照常）；
  `blisk-viewer` 前端**零依赖**（纯浏览器 WebGL + Canvas，不需要 three.js / node）
- `python` 不在 PATH 时用 `py -3.11`；本机实测组合见 `PROGRESS.md`

`ccx` 不用装：`env\ccx\bin\ccx.exe` 已被内核按"逐级向上找 `env/ccx/bin`"命中。
要换版本就替换该目录，或 `set BLISK_CCX=D:\ccx\ccx.exe`。

## 3 自检（换机器后必须跑一次）

```powershell
py -3.11 skills\_internal\blisk-fe-core\scripts\run_selftest.py     # 22 项，40~105 s
py -3.11 skills\blisk-strength\scripts\run.py selftest              # 21 项，13~28 s
py -3.11 skills\blisk-vibration\scripts\run.py selftest             # 26 项，约 2 min
```

每个都以 `失败 0 项` 结尾。只想查环境（不做求解，秒级）加 `--quick`。
（耗时随机器负载波动：内核空载 40.3 s、与求解并行 104.7 s；判据与项数不变。）

## 4 跑样例几何（`samples\turbine_blisk.step`）

以下命令从**包根目录**执行，报告写到包内 `reports\`（开发工作区若报告在平级，
把 `reports\` 换成 `..\reports\` 即可）。

```powershell
# 强度：S1~S4（无温度场 → S5 跳过、结论封顶"降级使用"）
# conv_lc 会再建一套 2 mm 网格做评定值的网格敏感性对照（报告多一张对照表，多约 3 min）
py -3.11 skills\blisk-strength\scripts\run.py analyze ^
  --step samples\turbine_blisk.step --set lc=0.003 --set conv_lc=0.002 ^
  --out reports\strength\strength_turbine_blisk.md ^
  --out-docx reports\strength\strength_turbine_blisk.docx ^
  --workdir reports\_work\strength

# 振动：转速 0 / 15000 / 17250 r/min，节径 0..4（EO 为必填项，示例给 28 / 36 → 有效节径 4）
py -3.11 skills\blisk-vibration\scripts\run.py analyze ^
  --step samples\turbine_blisk.step --set lc=0.003 ^
  --eo-up 28 --eo-down 36 --nd-max 4 ^
  --out reports\vibration\vibration_turbine_blisk.md ^
  --out-docx reports\vibration\vibration_turbine_blisk.docx ^
  --json reports\vibration\vibration_turbine_blisk.json ^
  --workdir reports\_work\vibration
```

- 给了 `--step` 就**用真实叶身实体**参与求解：几何从 STEP 实测（叶片数、轴孔/轮缘半径、厚度
  自动覆盖），叶身离心载荷与离心刚化直接作用在实体上，不再需要"榫头 + 等效叶片拉力"，
  `--no-tenon` 与 `include_blade_pull=False` 由参数层自动置位。
- 不给 `--step` 则退回参数化等厚扇区（叶身不建模，叶片拉力等效施加），用于快速量级估算。
- 两份报告的实测数字、命令与耗时都记在 `PROGRESS.md` 第 4 节。

## 5 结果展示（包内 `blisk-viewer`，零依赖）

```powershell
# 1) 起前端：后台启动 + 自动开浏览器，打印 URL 后返回
py -3.11 start_viewer.py

# 也可前台运行（Ctrl+C 停止）或换端口
py -3.11 start_viewer.py --foreground --port 8124

# 2) 跑技能时把中间/结果数据推给它；技能缺省会**自动探测**本机 8123
py -3.11 skills\blisk-strength\scripts\run.py analyze --step samples\turbine_blisk.step `
  --set lc=0.003 --set conv_lc=0.002 --out-docx reports\strength\strength_turbine_blisk.docx `
  --viewer http://127.0.0.1:8123
```

- **前端零依赖**：标准库 HTTP 服务 + 静态页 + 手写 WebGL，不需要 node/npm/three.js。
- 技能侧只有 `fe_core\viewer.py` 里的一个 `push()`（`urllib` POST，4 s 超时）；
  不写 `--viewer` 时先探测 `http://127.0.0.1:8123/api/health`，前端没起就跳过；
  **静默落盘**到 `blisk-viewer\data\state_<工程>.json`，完全不影响求解与报告。
- 前端也不读技能代码，只轮询 `/api/rev` + 拉 `/api/state`；两边唯一的耦合是 JSON 契约
  （见 `blisk-viewer\README.md`），可以各自单独启动、单独使用。
- 三维：单扇区几何绕 z 轴复制成整盘，云图 / 线框 / 等值线分层 / 平滑着色 / 扇区剖切，
  可切工况与场量（σ_vm、u_r、|u|、半径 r）；`MAX/MIN` 标记跟随视角投影到极值点。
  振动页另有坎贝尔图（模态分支 + EO 射线 + 工作带 + 共振交点）与 FSM 条形图。
- 报告插图同源：`--figs` 缺省写到 `<报告目录>\figs\`，Word 用"图片格式"样式 + SEQ 图题 +
  REF 交叉引用（图号与页眉图形 id 不撞号）；`--no-figs` 关插图，`--no-dump` 关落盘。

## 6 在智能体软件里使用 / 暴露给 Trae（内核不暴露）

- **直接把整个解压目录交给智能体软件**（WorkBuddy 等）：先读 `SKILL.md` + `AGENTS.md`，
  按里面的 3 条命令走即可；不需要 node，也不需要把技能摊到某个目录。
- Trae 的技能列表要求技能目录出现在 `<用户>\.trae-cn\skills\` 下。用 NTFS 目录联接可以
  **不复制文件**地暴露，改本包内代码即时生效（删掉联接即可撤销）：

```powershell
$suite = "<解压目录>\blisk-suite"
$dst   = "$env:USERPROFILE\.trae-cn\skills"
New-Item -ItemType Directory -Force -Path $dst | Out-Null
New-Item -ItemType Junction -Path "$dst\blisk-strength"  -Target "$suite\skills\blisk-strength"  | Out-Null
New-Item -ItemType Junction -Path "$dst\blisk-vibration" -Target "$suite\skills\blisk-vibration" | Out-Null
```

- 只建这两个；`_internal\blisk-fe-core` **不要**建联接（内部技能不对外暴露）。
- **整个包换位置后联接会失效**（Target 仍指向旧路径）：删掉两条联接、按上面的命令用新
  `$suite` 重建即可（本包内容不变）。
- 撤销：`Remove-Item "$dst\blisk-strength"`（只删联接，不动本包）。
- 没有管理员权限时 junction 仍可用（不需要提权）；若系统禁用联接，改成整目录复制亦可：
  把 `skills\blisk-strength`、`skills\blisk-vibration` **连同** `skills\_internal` 一起复制到
  `$dst\_internal`（复制时内核与两个技能的相对位置必须保持）。

## 7 报告与退出码

- `--out` 出 markdown（结论摘要 + 8 章）；`--out-docx` 出 Word（套 `skills\<技能>\assets\文档模板.docx`）；
  振动另有 `--json` 摘要（频率矩阵、坎贝尔交点、FSM）。
- Word 公式依赖 Office 的 `MML2OMML.XSL`；本机未装 Office 时公式自动降级为纯文本，其余内容照常生成。
- 退出码：`0` 通过/降级使用，`1` 不通过或参数阻断，`2` 环境/依赖问题（会逐条打印处置办法）。

## 8 关键限制（读报告时先看这几条）

1. **轴孔面全固定**：径向热膨胀被完全约束，含温度场的工况轴孔热应力会被大幅高估
   （正式评定应改轴-盘联合模型或径向弹簧支承）。
2. **STEP 叶身与轮缘相切**（样例几何实测二面角 ≈ 0）：交界面是几何应力奇异点，峰值随网格
   加密单调增；而且**评定值本身也不收敛** —— 实测 `lc` 3 → 2 mm，S3 评定峰值 853.7 → 1 230.4 MPa
   （S2 645.5 → 930.4 MPa，越过许用 900 MPa），奇异带内 3 065.2 → 3 704.3 MPa。
   报告把带内峰值单列为 `σ_vm 叶根奇异带`、评定值取带外峰值，并在结论摘要/第 5 节末的
   对照表/第 6 节告警/第 7 节限制写明"评定值不是网格无关值"。要拿最终结论必须先改几何
   （过渡圆角/真实榫槽）或改接触建模。
   加 `--set conv_lc=0.002` 就会自动生成这张对照表。
3. **无温度场即降级**：没给 `--temp-bore/--temp-rim` 时热应力未评估，强度结论封顶"降级使用"。
4. **振动激励阶次必须用户给定**（`--eo-up` / `--eo-down`），不按"叶片数 ± 1"估算；缺省直接阻断。

## 9 重新打包（维护者）

在开发仓库根执行（构建脚本不在交付包内）：

```powershell
python tools\build_package.py                 # → dist\blisk-suite-<VERSION>.zip
python tools\build_package.py --verify        # 构建 + 解压验证（前端/内核/快速自检）
python tools\build_package.py --repro         # 连续构建两次并比对 SHA256
```

- 打包内容 = 本文件夹（`blisk-suite\`）+ 平级的 `blisk-viewer\` + `reports\` 样例（→ `examples\reports\`）；
  自动排除 `__pycache__`、`*.pyc`、`*.log`、`_selftest\`、`blisk-viewer\data\`、`reports\_work\` 等运行产物。
- zip 内固定根目录名 `blisk-suite\`；条目按路径排序、时间戳固定、压缩级别固定，
  同一份源码重复构建得到**相同的 zip**（同一工具链内）。
- 版本号来自 `blisk-suite\VERSION`，也可 `--version 1.0.1` 覆盖；包内 `manifest.json`
  记录版本、文件数与逐文件 SHA256。
