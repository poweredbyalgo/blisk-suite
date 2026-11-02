"""判据层：**全部可配置**，缺省值一律标注为"缺省"，不得当成规范值。

判据口径：

1. 静强度（必评）：σ_vm,max ≤ σ_allow
   其中 σ_allow 由下列可用项取最小：
     * 材料库许用应力 × `sf_allow`（sf_allow 缺省 1.0，即直接用许用应力）
     * 屈服强度 σ0.2 / `sf_yield`（缺省 1.5，仅在用户给出 σ0.2 时生效）
     * 抗拉强度 σ_b / `sf_ult`（缺省 2.4，仅在用户给出 σ_b 时生效）
2. 超转（必评）：σ_vm,max ≤ σ0.2 × `overspeed_yield_ratio`（缺省 1.0，
   即允许到屈服而不允许超过，等价于"超转不得塑性失稳"的简化表述）；
   未给 σ0.2 时退回第 1 条口径并把依据标为"缺省"。
3. 变形（选评）：轮缘/榫头顶径向位移 ≤ 限值；未配置限值时**不参与评定**，
   报告里明确写"未启用"。
4. 奇异点（STEP 模式）：叶身根部与轮缘圆柱面相切（二面角≈0）形成几何奇异
   线，σ_vm 随网格加密单调增大、不收敛。评定值取叶根带以外的峰值
   `vm_eval`，奇异峰值 `vm_junc` 单列、**不参与评定**；带宽度按 0.6×lc 取。

温度场缺失时材料性能未折减、热应力未评估，结论按"降级使用"封顶
（见 `params.Inputs.capped_conclusion`）。
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Criterion:
    key: str
    label: str
    value: object
    unit: str
    source: str = "缺省"
    basis: str = ""


DEFAULTS = [
    Criterion("sf_allow", "许用应力使用系数", 1.0, "-", "缺省",
              "σ_vm ≤ σ_allow × 系数；1.0 表示直接使用材料库许用应力"),
    Criterion("sf_yield", "屈服安全系数", 1.5, "-", "缺省",
              "σ_vm ≤ σ0.2 / 系数；仅在给出 σ0.2 时生效"),
    Criterion("sf_ult", "抗拉安全系数", 2.4, "-", "缺省",
              "σ_vm ≤ σ_b / 系数；仅在给出 σ_b 时生效"),
    Criterion("overspeed_yield_ratio", "超转屈服允许倍数", 1.0, "-", "缺省",
              "超转工况 σ_vm ≤ 系数 × σ0.2；1.0 = 允许到屈服边界"),
    Criterion("ur_rim_limit_mm", "轮缘径向位移限值", None, "mm", "缺省",
              "未配置时不参与评定"),
    Criterion("ur_tenon_limit_mm", "榫头顶径向位移限值", None, "mm", "缺省",
              "未配置时不参与评定"),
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
                    self.set(k, v.get("value"),
                             v.get("source", "用户给定"))
                else:
                    self.set(k, v)
        return self

    def to_json(self) -> dict:
        return {k: {"value": c.value, "unit": c.unit,
                    "source": c.source} for k, c in self.c.items()}

    def rows(self) -> list:
        out = []
        for c in self.c.values():
            out.append([c.label, "—" if c.value is None else "%.6g" % c.value
                        if isinstance(c.value, float) else str(c.value),
                        c.unit, c.source, c.basis])
        return out

    # ---------- 评定 ----------
    def allowable(self, mat: dict, case_key: str) -> tuple:
        """返回 (许用应力 Pa, 依据说明, 使用了哪些口径)。"""
        used, limits = [], []
        if mat.get("allow"):
            limits.append(float(mat["allow"]) * float(self["sf_allow"]))
            used.append("σ_allow×%.3g" % float(self["sf_allow"]))
        if mat.get("sigma_y"):
            if case_key == "S3" or case_key == "S6":
                limits.append(float(mat["sigma_y"]) *
                              float(self["overspeed_yield_ratio"]))
                used.append("σ0.2×%.3g（超转）" % float(self["overspeed_yield_ratio"]))
            else:
                limits.append(float(mat["sigma_y"]) / float(self["sf_yield"]))
                used.append("σ0.2/%.3g" % float(self["sf_yield"]))
        if mat.get("sigma_b"):
            limits.append(float(mat["sigma_b"]) / float(self["sf_ult"]))
            used.append("σ_b/%.3g" % float(self["sf_ult"]))
        if not limits:
            return None, "无可用强度口径（缺 σ_allow/σ0.2/σ_b）", used
        k = min(range(len(limits)), key=lambda i: limits[i])
        return float(limits[k]), "取最小口径：%s" % used[k], used

    def evaluate(self, case_results: list, mat: dict) -> dict:
        """按工况评定，返回 {rows, verdict, fails, warns}。

        `case_results` 为 model.CaseResult 列表（含 skipped 与 metrics）。
        """
        rows, fails, warns = [], [], []
        for r in case_results:
            if r.case.skipped:
                rows.append({
                    "key": r.case.key, "name": r.case.name, "skipped": True,
                    "note": r.case.skip_reason, "ok": None,
                })
                warns.append("%s %s 跳过：%s"
                             % (r.case.key, r.case.name, r.case.skip_reason))
                continue
            if not r.ok:
                rows.append({"key": r.case.key, "name": r.case.name,
                             "skipped": False, "ok": False,
                             "note": "求解失败：%s" % r.message})
                fails.append("%s %s 求解失败" % (r.case.key, r.case.name))
                continue
            vm = r.metrics.get("vm_eval")
            if vm is None:
                vm = r.metrics.get("vm_all", float("nan"))
            allow, why, used = self.allowable(mat, r.case.key)
            ok = None
            margin = None
            if allow is None:
                note = why
            else:
                ok = bool(vm <= allow)
                margin = (allow - vm) / allow * 100.0 if allow > 0 else None
                note = why
                if not ok:
                    fails.append("%s %s：σ_vm=%.1f MPa > 许用 %.1f MPa"
                                 % (r.case.key, r.case.name, vm / 1e6, allow / 1e6))
            rows.append({
                "key": r.case.key, "name": r.case.name, "skipped": False,
                "ok": ok, "vm_max": vm, "allow": allow, "margin_pct": margin,
                "note": note, "used": used,
                "vm_peak": r.metrics.get("vm_all"),
                "vm_junc": r.metrics.get("vm_junc"),
            })

            # 位移判据（可选）
            lim = self["ur_rim_limit_mm"]
            ur = r.metrics.get("ur_rim")
            if lim is not None and ur is not None:
                good = ur * 1e3 <= float(lim)
                rows[-1]["ur_rim_ok"] = good
                rows[-1]["ur_rim"] = ur
                if not good:
                    fails.append("%s 轮缘径向位移 %.3f mm > 限值 %.3g mm"
                                 % (r.case.key, ur * 1e3, float(lim)))
            lim = self["ur_tenon_limit_mm"]
            ur = r.metrics.get("ur_tenon")
            if lim is not None and ur is not None:
                good = ur * 1e3 <= float(lim)
                rows[-1]["ur_tenon_ok"] = good
                rows[-1]["ur_tenon"] = ur
                if not good:
                    fails.append("%s 榫头顶径向位移 %.3f mm > 限值 %.3g mm"
                                 % (r.case.key, ur * 1e3, float(lim)))

        verdict = "不通过" if fails else ("通过" if rows else "阻断")
        if any(r.get("skipped") for r in rows) and verdict == "通过":
            verdict = "降级使用"
        return {"rows": rows, "verdict": verdict, "fails": fails, "warns": warns}
