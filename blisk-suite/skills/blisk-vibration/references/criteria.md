# blisk-vibration 判据口径

> 唯一数据源：`scripts/blisk_vibration/criteria.py`（阈值）与 `campbell.py`（计算）。
> **全部判据可配置**，缺省值一律标"缺省"，不得当成型号规范值；正式评定前必须按
> 设计规范替换，报告第 6 章会原样列出每项的取值与来源。

## 1 判据清单（3 项）

| key | 名称 | 缺省 | 单位 | 口径 |
|---|---|---|---|---|
| `fsm_limit` | 频率分离裕度下限 | 5.0 | % | `FSM = |f_exc − f_n| / f_n × 100% ≥ 下限`；额定转速下逐 (节径, 阶次, EO) 评定 |
| `resonance_check` | 共振交点带内判不通过 | 是 | - | 坎贝尔交点转速落在工作转速带内即判**不通过**；关掉则只作提示（结论封顶"降级使用"） |
| `fit_resid_warn` | 频率拟合残差告警阈值 | 2.0 | % | `f²-ω²` 拟合最大相对残差超过该值即告警，提示加密转速点 |

配置方式：

```bash
python scripts/run.py preset --out 参数与判据.json     # 打印全部键
python scripts/run.py analyze --criteria 我的判据.json --out 报告.md
```

判据 JSON 只需给要覆盖的键，例如：

```json
{"fsm_limit": 10.0, "resonance_check": true, "fit_resid_warn": 1.0}
```

## 2 FSM（频率分离裕度）

`campbell.fsm_table` 对每个模态族（固定节径 + 阶次）计算：

```
f_exc = EO × rpm_rated / 60          # 单位 Hz（EO 阶激励在额定转速下的频率）
FSM   = |f_exc − f_n| / f_n × 100%   # f_n 取额定转速实测频率
```

- 只统计**节径混叠后与该族相同**的激励阶次（`nd = EO mod N`，`nd > N/2` 折为 `N − nd`）。
- 表里每个模态族只列**该族最小 FSM** 的那一条 EO（完整逐项在 `fsm["rows"][i]["all"]`）。
- 行按 FSM 升序排列；`fsm["worst"]` 是全表最小值，`fsm["n_danger"]` 是低于下限的族数。
- 额定转速频率优先取**实测值**（`Branch.f_rated`），缺失时才用拟合值兜底——避免拟合把裕度
  算得偏乐观或偏保守。

## 3 坎贝尔交点

`campbell.crossing_rpm` 用 `f² = f₀² + c·ω²` 拟合式与 EO 线求交：

```
ω_res = √[ f₀² / ( (EO/2π)² − c ) ]
rpm_res = 30 × √[ f₀² / ( (EO/2π)² − c ) ] / π
```

- 分母 ≤ 0 时无正交点（EO 线高于该族在超转点的频率），该行 `rpm=None`。
- `crossings()` 只保留混叠节径匹配的行，按交点转速升序；`in_band` 由
  `rpm_op_band_pct`（缺省 ±5%）判定。
- **拟合只用于求交点转速**，评定（FSM）仍用实测频率。

## 4 评定逻辑与结论等级

`Criteria.evaluate` 汇总三类输入（FSM 表、交点表、告警来源），返回
`{rows, resonance, verdict, fails, warns, fsm_worst, fsm_limit, n_resonance_in_band}`：

1. **不满足**（`fails`）：
   - 任一 FSM < `fsm_limit`；
   - 任一交点 `in_band=True` 且 `resonance_check=True`。
2. **告警**（`warns`，不单独判失败）：
   - 共振交点落在工作带但 `resonance_check=False`；
   - 转速点求解失败或未得到有效模态（模态数不足时 `SpeedModes.message` 只记录，不算失败）；
   - 建模告警（周期配对残差、网格提示等 `BliskModel.problems`）；
   - 模态族拟合残差 > `fit_resid_warn`；
   - `auto_nd=False` 且某些 EO 的有效节径超出节径上限（`analysis.analyze` 追加）。
3. **结论**：
   - 有 `fails` → **"不通过"**；
   - 无 `fails` 但有 `warns` → **"降级使用"**（求解不完整时不得给"通过"）；
   - 否则 **"通过"**。
4. **封顶**：无温度场（`has_thermal()==False`）且结论为"通过"时，
   `params.capped_conclusion` 改为 **"降级使用"**，并在 `eval` 里记
   `capped=True` / `capped_from="通过"`。这是用户决策 3（没有温度场就降级使用）。

退出码：`通过` / `降级使用` → 0；`不通过` → 1；环境或依赖问题 → 2。

## 5 实测算例（自检 / 端到端 CLI）

配置：N=48、额定 15000 r/min、EO 上游 50 / 下游 49 / 谐波 1,2,3、`nd_max=2`（自动扩到 3）、
每族 2 阶、转速点 0/1/1.15。

| 项目 | 实测 |
|---|---|
| FSM 表行数 | 6（节径 0..3 × 2 阶，节径 0 无匹配 EO 不参与） |
| 最小 FSM | 43.43%（ND2 第 2 阶 8714.9 Hz vs EO=50，f_exc=12 500 Hz） |
| 其余 FSM | 78.99% / 82.04% / 87.00% / 93.51% / 95.28% |
| 坎贝尔交点 | 8 行，最近 2 318 r/min（ND1 第 1 阶 × EO49），**工作带 14250~15750 内 0 个** |
| 告警 | 无（模态数足够、残差 0.00%） |
| 结论 | **降级使用**（唯一原因：未提供温度场） |

把 `fsm_limit` 调到 99% 复评会立刻改判"不通过"——自检第 E 组就是这条（证明判据可配置）。
