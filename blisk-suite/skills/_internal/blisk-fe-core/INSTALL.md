# blisk-fe-core —— 安装说明

内核本身是纯 Python；唯一的非 pip 依赖是 **CalculiX `ccx`**（Windows 免安装二进制）。
本机已自建并验证：`ccx 2.23`，交付包内位于 `blisk-suite/env/ccx/bin/`
（约 39 MB，`ccx.exe` + 9 个运行期 DLL）；开发布局下同一份文件在 `_vendor/ccx/bin/`。

---

## 一、安装（3 步）

**1. 放目录（交付包布局）**

交付包是**单个文件夹**，内核在 `skills\_internal\` 下（内部使用、不暴露），
两个上层技能与它同级：

```
blisk-suite\
├── skills\blisk-strength\           # 暴露给用户
├── skills\blisk-vibration\          # 暴露给用户
├── skills\_internal\blisk-fe-core\  # 本内核：只被上面两个技能调用
├── env\ccx\bin\ccx.exe              # 非 pip 的 CalculiX
└── samples\turbine_blisk.step
```

内核的定位有两处，两处都按"从技能目录**真实路径**逐级向上"搜索，因此把技能目录做成
目录联接（junction）后仍然命中：

- `blisk_strength/core.py` / `blisk_vibration/core.py` 找 `blisk-fe-core\scripts`：
  `BLISK_FE_CORE` → 逐级向上 `blisk-fe-core/scripts`、`_internal/blisk-fe-core/scripts`、
  `skills/_internal/blisk-fe-core/scripts`、`vendor/blisk-fe-core/scripts`。
- `fe_core/runner.py` 找 `ccx.exe`：`BLISK_CCX` → 逐级向上 `env/ccx/bin/`（交付包）
  → `_vendor/ccx/bin/`（开发布局）→ PATH。

**2. 装 Python 依赖**

```bash
pip install -r requirements.txt          # numpy / scipy / gmsh
```

国内网络建议加镜像：

```bash
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

版本要求（已在本机跑通）：`numpy>=1.24`、`scipy>=1.9`（只用 `scipy.spatial.cKDTree`）、
`gmsh>=4.11`（官方 wheel 自带 OCC）。

**3. 自检**

```bash
cd blisk-fe-core
python scripts\run_selftest.py
```

必须看到最后一行 `自检结果：22 项，0 项不通过`。基准值：

| 项目 | 基准值 |
|---|---|
| 长方体 200×10×10 mm 网格 | 3064 单元 / 5539 节点，1 个 `TYPE=C3D10` 块 |
| 单轴拉伸 1000 N（A=1e-4 m²） | 中段 σzz = 10.000 MPa（偏差 0.001%） |
| 悬臂梁端部挠度（F=5 N） | 8.000e-05 m（FE 7.984e-05 m，偏差 0.20%） |
| 悬臂梁一阶频率 | 204.50 Hz（FE 204.62 Hz，偏差 0.06%） |
| 预拉 500 N 后一阶频率 | 解析 209.54 Hz（FE 209.16 Hz，抬升 2.22%） |
| 12 扇区环切割面配对 | 235/235，残差 2.11e-17 m |
| 扇区周期解 vs 整环解 σθ | 6.06 vs 6.03 MPa（偏差 0.40%） |
| 节径分族 | ND0 13441.6 Hz / ND1 13245.4 Hz |

自检本机实测 **46.5 s**（8 次 ccx 求解；整环静力那一次约 13 s）。
换 BLAS 后端（netlib / OpenBLAS / PARDISO）耗时可差数倍，数值结果只差噪声。

---

## 二、`ccx` 从哪来（本机自建记录）

先明确事实：**`www.dhondt.de` 只发源码，不提供 Windows 二进制**，官方站点没有免安装 exe 可下。
本机走的是 conda-forge 的 Windows 构建：

1. 取包：`https://conda.anaconda.org/conda-forge/win-64/calculix-2.23-pl5321h7abefab_8.conda`
   （`.conda` 是个 zip，里面是 `pkg-*.tar.zst`）。
2. 解 zstd → tar：用 `pip install zstandard` 后跑 `_vendor/ccx/extract_conda.py`。
3. 取出 `Library/bin/ccx.exe` 放进 `_vendor/ccx/bin/`。
4. **补运行期 DLL**（首跑会以 `0xC0000135` 退出，就是缺这里）：
   `libblas`、`liblapack`（netlib 版）、`libgomp-1`、`libgfortran-5`、`libgcc_s_seh-1`、
   `libwinpthread-1`、`libquadmath-0`、`libarpack`、`libatomic-1`。
   `fetch_conda_deps.py` 从 `api.anaconda.org` 拉对应 win-64 包并解包；
   `pe_imports.py` 是自写的 PE 导入表解析器，用来定位还缺哪个 DLL。
5. 冒烟：`cd _vendor/ccx/smoke && ccx -i smoketest`，看到 `Job finished` 即可。

> 如果这条路在你的机器上不通（企业代理拦 conda.anaconda.org），再手工处理：
> 任选一个有 Windows 二进制的发行（例如 conda 环境 `conda install -c conda-forge calculix`，
> 或 Bconverged 的 ccx 安装包），把 `ccx.exe` 与同目录 DLL 整体拷到 `_vendor/ccx/bin/`，
> 或在环境变量里指过去：`set BLISK_CCX=D:\ccx\ccx.exe`。
> **注意**：不同构建的 BLAS 后端不同（netlib / OpenBLAS / PARDISO），大模型速度差几倍，
> 但结果只差数值噪声；换后端后跑一遍自检即可确认。

---

## 三、常见问题

**`FileNotFoundError: 未找到 CalculiX（ccx）`**
按上节放 `_vendor/ccx/bin/ccx.exe`，或设 `BLISK_CCX` 指向 exe 绝对路径。

**`ccx` 退出码 `0xC0000135`（`-1073741515`）**
缺 DLL。用 `_vendor/ccx/pe_imports.py` 列出 `ccx.exe` 的导入表，逐个补齐到 `bin/`。

**`.*ERROR in cascade: ... dependent side of a MPC and a SPC`**
周期对称从属面（`*TIE` 第一行）上的节点不能同时被 `*BOUNDARY` 约束。
把落在左切割面上的节点从约束集里剔掉（自检第 9/10 项就是这么处理的）。

**模态结果里出现 0.001 Hz 级的"频率"**
纯模态步（没有前序静力步）忘了写 `*BOUNDARY`，模型是自由-自由。用 `ModalCase.fix`。

**离心/预紧后频率一点没变**
频率步漏了 `PERTURBATION`。见 `references/ccx_keywords.md` 第 1 节。

**`meshio.read("*.frd")` 报 `Could not deduce file format from path`**
meshio 5.3.5 没有 frd 读取器。本内核自写解析（`results.read_frd`），不需要 meshio。

---

## 四、内容清单

```
blisk-fe-core/
├── SKILL.md
├── INSTALL.md
├── requirements.txt
├── references/
│   ├── ccx_keywords.md      # 关键字口径（逐条标注手册节号/页号 + 实测坑）
│   └── units.md             # 单位表与常见量纲坑
└── scripts/
    ├── run_selftest.py      # P0 自检（10 组 22 项）
    ├── omml_lib.py          # MathML → OMML（缺 Office 的 XSL 时自动降级）
    └── fe_core/
        ├── units.py         # 单位换算唯一入口
        ├── geom.py          # 参数化扇区几何 / 长方体
        ├── stepmodel.py     # STEP 导入：实测整圈尺寸、切 1/N 扇区、并成单体
        ├── mesh.py          # gmsh → C3D10 → Abaqus .inp（含周期面配对）
        ├── cyc.py           # 周期对称节点配对与残差校验（标签映射 / KD 树两种口径）
        ├── parts.py         # 榫头、叶片拉力分布力
        ├── deck.py          # .inp 组装（含 *STEP,PERTURBATION）
        ├── runner.py        # ccx 子进程封装（定位 env/ccx/bin）
        ├── results.py       # .dat 特征值/位移 + 自写 .frd 解析
        ├── docx_card.py     # Word 卡片（套 assets/文档模板.docx）
        └── verify.py        # 解析解（只用于校核）
```

## 五、STEP 几何（`stepmodel`）

`build(..., step_file=...)` 时走 STEP 分支，链路：`occ.importShapes`（STEP 实测为 mm）→
只留"轮盘 + 1 个叶片" → `occ.dilate` 折成 SI → 旋转到 θ∈[0, 2π/N] → 两次半平面切割 →
`fuse` 成单一实体 → `setPeriodic` 强制两侧切割面节点一一对应 → 划 C3D10。

三条实测口径（改代码前必读）：

1. `Mesh.HighOrderOptimize` 取 **1**（只修负雅可比单元）。取 2 会挪动周期面高阶节点，
   配对从 932/932 掉到 894/932。
2. 雅可比自检用 `getElementQualities(tags, "minSICN")`（带符号）；`getJacobians`
   口径不对，会把正常单元全判成负值。
3. 周期配对用 `gmsh.model.mesh.getPeriodicNodes(2, face, True)` 的权威映射，并按
   1e-4×r_tip 的容差校验残差（setPeriodic 之后网格优化仍会挪点 ≤1e-5 m），
   不用坐标 KD 树（高阶节点撞车，实测只能配上 661/932）。

