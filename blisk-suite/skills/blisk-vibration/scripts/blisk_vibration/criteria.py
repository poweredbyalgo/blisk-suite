"""判据层（振动）：**全部可配置**，缺省值一律标"缺省"，不得当成规范值。

两条判据：

1. **共振避让**（坎贝尔）：任一 (节径, 阶次, EO) 的共振交点转速落在工作转速带
   `[额定×(1−band), 额定×(1+band)]` 内 → 不通过。band 由参数
   `rpm_op_band_pct` 给出（缺省 ±5%，必须按设计点核定）。
2. **频率分离裕度 FSM**（额定转速逐项）：
   `FSM = |f_激励 − f_n| / f_n × 100% ≥ fsm_limit`（缺省 5%）。

辅助告警（不单独判失败）：

* 某转速点求解失败或返回模态数不足 → 告警，并把结论封顶为"降级使用"；
* 模态频率随转速的变化方向异常（拟合残差过大）→ 告警，提示加密转速点。

无温度场时热态预应力未评估，结论按"降级使用"封顶（`params.capped_conclusion`）。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Criterion:
    key: str
    label: str
    value: object
    unit: str
    source: str = "缺省"
    basis: str = ""


DEFAULTS = [
    Criterion("fsm_limit", "频率分离裕度下限", 5.0, "%", "缺省",
              "FSM=|f_exc−f_n|/f_n×100% ≥ 下限；额定转速下逐 (节径,阶次,EO) 评定"),
    Criterion("resonance_check", "共振交点带内判不通过", True, "-", "缺省",
              "交点转速落在工作转速带内即判不通过；关掉则只作提示"),
    Criterion("fit_resid_warn", "频率拟合残差告警阈值", 2.0, "%", "缺省",
              "f²-ω² 拟合最大相对残差超过该值即告警，提示加密转速点"),
]


class Criteria:
    def __init__(self):
        self.c: dict = {c.key: Criterion(**vars(c)) for c in DEFAULTS}

    def __getitem__(self, key):
        return self.c[key].value

    def set(self, key, value, source="用户给定"):
        if key not in self.c:
            raise KeyError("未知判据 %r（可用：%s）" % (key, ", ".join(sorted(self.c))))
        self.c[key].value = value
        self.c[key].source = source

    def load(self, data: dict):
        for k, v in data.items():
            if k in self.c:
                if isinstance(v, dict):
                    self.set(k, v.get("value"), v.get("source", "用户给定"))
                else:
                    self.set(k, v)
        return self

    def to_json(self) -> dict:
        return {k: {"value": c.value, "unit": c.unit, "source": c.source}
                for k, c in self.c.items()}

    def rows(self) -> list:
        out = []
        for c in self.c.values():
            if c.value is None:
                txt = "—"
            elif isinstance(c.value, bool):
                txt = "是" if c.value else "否"
            elif isinstance(c.value, float):
                txt = "%.6g" % c.value
            else:
                txt = str(c.value)
            out.append([c.label, txt, c.unit, c.source, c.basis])
        return out

    # ---------- 评定 ----------
    def evaluate(self, fsm: dict, crossings: list, problems: list = None,
                 speed_failures: list = None, branches: list = None) -> dict:
        """返回 {rows, verdict, fails, warns, resonance}。"""
        fails, warns, rows = [], [], []
        limit = float(self["fsm_limit"])

        for r in fsm.get("rows", []):
            rows.append({
                "nd": r["nd"], "order": r["order"], "f_n": r["f_n"],
                "eo": r["eo"], "source": r["source"], "f_exc": r["f_exc"],
                "fsm": r["fsm"], "pass": bool(r["fsm"] >= limit),
                "kind": "FSM",
            })
            if r["fsm"] < limit:
                fails.append("节径 %d 第 %d 阶（%.1f Hz）与 EO=%d（%s）频率分离裕度 "
                             "%.2f%% < 下限 %.2f%%"
                             % (r["nd"], r["order"], r["f_n"], r["eo"],
                                r["source"], r["fsm"], limit))

        in_band = [c for c in crossings if c.get("in_band")]
        rows_res = []
        for c in in_band:
            rows_res.append({
                "nd": c["nd"], "order": c["order"], "f_n": c["f_n"],
                "eo": c["eo"], "source": c["source"],
                "rpm": c["rpm"], "kind": "共振",
            })
            if bool(self["resonance_check"]):
                fails.append("节径 %d 第 %d 阶与 EO=%d（%s）共振于 %.0f r/min，"
                             "落在工作带 %.0f~%.0f r/min 内"
                             % (c["nd"], c["order"], c["eo"], c["source"],
                                c["rpm"], c["band_lo"], c["band_hi"]))
            else:
                warns.append("节径 %d 第 %d 阶与 EO=%d 共振于 %.0f r/min（工作带内，"
                             "共振判据已关闭）"
                             % (c["nd"], c["order"], c["eo"], c["rpm"]))

        for s in (speed_failures or []):
            warns.append("转速点 %s 未得到有效模态：%s" % s)
        for p in (problems or []):
            warns.append("建模告警：%s" % p)

        thr = float(self["fit_resid_warn"]) / 100.0
        for b in (branches or []):
            if b.resid > thr:
                warns.append("节径 %d 第 %d 阶频率拟合残差 %.2f%% > %.2f%%，"
                             "转速点过稀或模态跟踪跳阶，建议加密转速点"
                             % (b.nd, b.order, b.resid * 100.0, thr * 100.0))

        verdict = "不通过" if fails else "通过"
        if warns and verdict == "通过":
            # 求解不完整时不得给"通过"
            verdict = "降级使用"
        return {"rows": rows, "resonance": rows_res, "verdict": verdict,
                "fails": fails, "warns": warns, "fsm_worst": fsm.get("worst"),
                "fsm_limit": limit, "n_resonance_in_band": len(in_band)}
