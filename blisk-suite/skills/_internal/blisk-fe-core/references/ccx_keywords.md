# CalculiX 关键字口径（ccx 2.23）

> 全部条目都对照过官方手册 `ccx_2.23.pdf`，页码为该 PDF 的物理页号。
> "实测"标记的条目是在本机 ccx 2.23（conda-forge win-64 构建）上真跑出来的结论。

## 1. 预应力模态：`*STEP,PERTURBATION`（7.125，p605）

口令原文（`*FREQUENCY` 7.63，p516）：

> If the PERTURBATION parameter is used in the *STEP card, the load active in
> the last *STATIC step, if any, will be taken as preload. Otherwise, no
> preload will be active.

**这条是硬口径**：静力步 + 频率步的组合里，频率步若写成裸 `*STEP`，
离心/预紧载荷**不进刚度矩阵**，频率与无载完全一样，而且**不报错**。
本内核在 `deck.write_job` 里按 `static is not None` 自动加 `,PERTURBATION`。

自检第 7 项的实测：悬臂梁端部预拉 500 N，一阶 204.62 Hz → 209.16 Hz（+2.22%），
与解析 `f₀√(1+P/P_cr)` 的 209.54 Hz 差 0.18%。

## 2. 离心载荷：`*DLOAD` 标签 `CENTRIF`（7.44，p475–479）

数据行 8 个字段：

```
<单元号或 ELSET>, CENTRIF, ω², x0, y0, z0, nx, ny, nz
```

- `ω²` 是**转速的平方**（rad²/s²），不是转速本身；
- `(x0,y0,z0)` 是旋转轴上一点，`(n…)` 是**已归一化**的转轴方向；
- 同一单元集在**同一步内**只能有一条 CENTRIF，否则数值相加（p478）；
- 前提是单元集有 `*DENSITY`，否则直接报错。

本内核：`StaticCase.centrif = (ω², (x0,y0,z0), (nx,ny,nz))`，
由 `units.rpm_to_omega2()` 换算，转轴断言归一化（`geom.SectorGeometry.check()` 会查）。

## 3. 周期对称三件套（7.129 / 7.133 / 7.31 / 7.116）

顺序有要求（7.31 p455："It must be preceded by two *SURFACE cards … and a
*TIE card linking those surfaces"）：

```
*SURFACE,NAME=left,TYPE=NODE
NLEFT
*SURFACE,NAME=right,TYPE=NODE
NRIGHT
*TIE,CYCLIC SYMMETRY,NAME=T1
left,right
*CYCLIC SYMMETRY MODEL,N=12,NGRAPH=1
0.,0.,0.,1.,0.,0.
```

要点：

| 事项 | 口径 | 出处 |
|---|---|---|
| 谁是从属面 | `*TIE` 第一行 = slave，第二行 = master | 7.133 p620 |
| 旋转方向 | 从 slave 转到 master | 7.31 p455 |
| N 的含义 | 360° 内的**数值**扇区数（可大于/非整数物理扇区） | 7.31 p455 |
| NGRAPH | 存多少个扇区的解到 .frd，默认 1（只存基准扇区） | 7.31 p455 |
| POSITION TOLERANCE | 不写时默认 = 10⁻¹⁰ × 主面平均节点间距；**只是在径向平面内量距**，环向偏差不计 | 7.133 p621 |
| 节点对不上 | ccx 会把主面三角化后接面；本内核**不默认启用**，要求严格一一对应 | 7.133 p621 |
| 节径 | `*SELECT CYCLIC SYMMETRY MODES,NMIN=,NMAX=`，NMAX 默认 N/2（N 偶） | 7.116 p593 |
| 含轴模型 | ND 0 与 ND 1 必须**分步**算（`NMIN=0,NMAX=0` / `NMIN=1,NMAX=1`） | 7.116 p593 |

**实测坑（self-check 踩出来的）**：

1. 官方示例 `segment.inp` 写 `POSITION TOLERANCE=1.`，那是 **mm 单位模型**下的口径。
   本内核内部 SI（m），照抄 `1.` 等于 1 米的容差，会把不相干的节点配上。
   故 `Cyclic.pos_tol` 默认 `None`（不写，用 ccx 默认），需要显式指定时按模型尺度给
   （自检里给 1e-4 m）。
2. **从属面节点不能同时出现在别的 SPC 里**（7.133 p620），否则报
   `*ERROR in cascade: the DOF corresponding to node N in direction D is detected
   on the dependent side of a MPC and a SPC`。
   所以"孔面固定"这类约束必须剔掉落在左切割面上的节点。
3. 纯模态步（无前序静力步）时，`*BOUNDARY` 必须写在**频率步**里；
   否则是自由-自由，6 个近零刚体模态会混进结果（周期对称下还照样按节径输出）。

## 4. `*FREQUENCY` 数据行（7.63，p516）

```
*n（要求的模态数）, 下限频率, 上限频率      // cycles/time
```

- 只按下限/上限过滤显示，实际**只算第一字段给的阶数**；上限若高于算出的最高阶，
  不保证区间内模态齐全（7.63 p516）。
- 输出表在 `.dat` 里是 `E I G E N V A L U E   O U T P U T`：
  - 普通模态 5 列：`MODE  EIGENVALUE  FREQ-RAD  FREQ-Hz  IMAG`
  - 周期对称 6 列：`ND  MODE  EIGENVALUE  FREQ-RAD  FREQ-Hz  IMAG`（实测）

## 5. 其它必需卡

| 卡 | 节/页 | 本内核用法 |
|---|---|---|
| `*MATERIAL` / `*ELASTIC` / `*DENSITY` | 7.84 p550 / 7.47 p485 / 7.36 p461 | 单材料线弹性，`E,ν` + `ρ`（`*DENSITY` 是频率与离心载荷的必需项） |
| `*SOLID SECTION` | 7.119 p596 | `ELSET=EALL, MATERIAL=M1` |
| `*STATIC` | 7.123 p600 | 线性静力，默认单增量 |
| `*BOUNDARY` | 7.4 p412 | `NSET, 起始自由度, 终止自由度` |
| `*CLOAD` | 7.15 p427 | 集中力，按节点均摊 |
| `*NODE FILE` | 7.97 p563 | 写 `.frd`：`U` 位移、`S` 应力 |
| `*EL FILE` | 7.52 p495 | 写 `.frd`：`S` 应力 |
| `*NODE PRINT` | 7.99 p567 | 写 `.dat` 文本表，便于脚本取点校核 |

## 6. `.frd` 格式（实测，自写解析器 `fe_core/results.py`）

```
    2C                       2788            ← 节点块头
 -1         1 0.00000E+00 0.00000E+00 2.00000E-01     ← 节点号 10 宽 + 坐标 12 宽
    3C                       1497            ← 单元块头
 -1         1    6    0    1                    ← 单元号/类型/组/材料（类型 6 = C3D10）
 -2      1412      1452 ...                    ← 连接表（10 宽/个，可续行）
    1PSTEP                  1                  ← 结果步
  100CL  101 ...
 -4  STRESS      6    1                        ← 数据集：名称/分量数/类型
 -5  SXX ...
 -1         1-1.84103E+06-1.80186E+06 ...      ← 节点号 10 宽 + 值 12 宽（**可首尾相接**）
 -3                                            ← 块结束
```

- 值区**定宽 12 且相邻无空格**（如 `1.92816E+07-1.36592E+06`），必须用正则切，不能 split。
- `-4` 的分量计数可能含派生量（`DISP` 写 4 而 `-1` 行只有 3 实分量），按实际列数截断。
- meshio 5.3.5 **没有 frd 读取器**（`_helpers.extension_to_filetypes` 无 `frd`），
  `meshio.read("*.frd")` 必报 `Could not deduce file format from path`。
  故本内核自写解析，不把 meshio 列为运行依赖。

## 7. ccx 可执行的行为（实测）

- 不带参数运行：只打 `Usage: CalculiX.exe -i jobname`，退出码 201，**没有版本号**。
- 带 `-i <不存在的算例>`：先打 banner（含 `CalculiX Version 2.23`），再报打不开文件。
  取版本号只能走这条路（`runner.ccx_version`）。
- 正常结束的标志是 stdout 里的 `Job finished`；退出码 0 但没这句也要判失败。
