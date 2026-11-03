"""报告内容层：把分析结果整理成"块"，再由 markdown / Word 两个渲染器输出。

块类型（与 `docx_card.Card` 一一对应）：

    title / subtitle / h1 / h2 / body / bullet / formula / table / callout / figure

`figure` 块由 `analysis._export()` 生成的 PNG 驱动（`result["figures"]`），
Word 里插到「图片格式」样式并自动编号（SEQ 图），markdown 里写成相对链接。

这样 Word 与 markdown 逐节逐句一致，不存在"两份内容各写一遍"的漂移风险。
"""
from __future__ import annotations

import datetime
import os

from .core import docx_card


def _mpa(x, n=1):
    return "—" if x is None else "%.*f" % (n, x / 1e6)


def _mm(x, n=3):
    return "—" if x is None else "%.*f" % (n, x * 1e3)


def _path(p) -> str:
    """只留路径末两级（`…\\samples\\turbine_blisk.step`）：整条绝对路径是
    不可断的长串，会把两端对齐的整行字距拉开，且对读者没有信息增量。"""
    raw = str(p or "")
    seg = [s for s in raw.replace("\\", "/").split("/") if s]
    if len(seg) <= 2:
        return raw
    return "…\\" + "\\".join(seg[-2:])


def _g(x, n=4):
    if x is None:
        return "—"
    if isinstance(x, str):
        return x
    return "%.*g" % (n, x)


def _pct(x, n=1):
    return "—" if x is None else "%.*f%%" % (n, x)


def blocks(result) -> list:
    """生成报告块列表。"""
    if not result.get("ok"):
        return [
            {"type": "title", "text": "涡轮叶盘强度分析报告"},
            {"type": "h1", "text": "0 阻断说明"},
            {"type": "callout", "label": "结论", "text": "阻断：参数校验未通过，未进入求解。"},
            {"type": "table", "caption": "参数问题清单",
             "headers": ["序号", "问题"], "ratio": [1, 9],
             "rows": [[i + 1, p] for i, p in enumerate(result.get("problems", []))]},
        ]

    par = result["params"]
    crit = result["criteria"]
    mat = result["material"]
    bm = result["model"]
    an = result["analytic"]
    ev = result["eval"]
    cases = result["cases"]
    geo = par.geometry()
    tenon = par.tenon()
    step_mode = bool(par["step_file"])
    sinfo = getattr(bm, "step_meta", {}) or {}
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    # 结论是否被"输入不完整"封顶：缺温度场时 S5 被跳过，判据层本身就会把
    # "通过"降级成"降级使用"（`criteria.evaluate` 的跳过降级），此时
    # `ev["capped"]` 不会被置位，故这里按最终结论等级再判一次。
    capped = bool(ev.get("capped")) or (
        result["verdict"] == "降级使用" and not result["thermal"])
    conv = result.get("conv") or None
    figs = result.get("figures") or {}

    def _fig(key, caption, width=6.2):
        p = figs.get(key)
        if not p or not os.path.isfile(p):
            return None
        return {"type": "figure", "key": key, "path": p,
                "rel": "figs/" + os.path.basename(p),
                "caption": caption, "width": width}

    blk = [{"type": "title", "text": "涡轮叶盘强度分析报告"},
           {"type": "subtitle",
            "text": "材料 %s ｜ 额定 %g r/min ｜ 1/%d 扇区（%g°）"
                    % (mat["name"], float(par["rpm_rated"]), geo.n_sectors,
                       geo.angle_deg)},
           {"type": "subtitle",
            "text": "%s ｜ 生成 %s"
                    % ("STEP 真实几何" if step_mode else "参数化扇区", stamp)}]

    # ---------------- 结论摘要 ----------------
    worst = None
    for row in ev["rows"]:
        if row.get("skipped") or row.get("ok") is None or not row.get("margin_pct") is None:
            if row.get("margin_pct") is not None:
                if worst is None or row["margin_pct"] < worst["margin_pct"]:
                    worst = row
    blk.append({"type": "h1", "text": "结论摘要"})
    text = "%s。" % result["verdict"]
    if worst:
        text += ("最不利工况 %s（%s）：评定峰值等效应力 %s MPa，许用 %s MPa，裕度 %s。"
                 % (worst["key"], worst["name"], _mpa(worst["vm_max"]),
                    _mpa(worst["allow"]), _pct(worst["margin_pct"])))
    if not result["thermal"]:
        text += ("本次**未提供温度场**，材料性能按常温取值、热应力未评估"
                 + ("，故结论封顶为“降级使用”。" if capped
                    else "（不影响上述判定，但正式评定仍需补齐）。"))
    if conv and conv.get("exceeds"):
        text += ("**网格敏感性校核**：加密到 lc=%.4g mm 后 %s 的评定峰值升至 %s MPa，"
                 "已超许用 %s MPa，故本结论不能作为网格无关的最终判定。"
                 % (conv["lc"] * 1e3, conv["key"], _mpa(conv.get("vm_conv")),
                    _mpa(conv.get("allow"))))
    blk.append({"type": "callout", "label": "结论等级", "text": text})

    ok_cases = [r for r in cases if r.ok]
    worst_case = max(ok_cases, key=lambda r: r.metrics.get("vm_eval",
                                                          r.metrics.get("vm_all", 0.0))
                     ) if ok_cases else None
    bullets = [
        "%s评定峰值等效应力（全工况包络，已扣除叶根奇异带）：%s MPa%s"
        % ("全模型" if step_mode else "盘体",
           _mpa(worst_case.metrics.get("vm_eval", worst_case.metrics.get("vm_all"))
                if worst_case else None),
           "（工况 %s %s）" % (worst_case.case.key, worst_case.case.name)
           if worst_case else ""),
        "轴孔环向应力峰值：%s MPa（S2 额定离心）"
        % _mpa([r.metrics.get("sth_bore_max") for r in cases
                if r.ok and r.case.key == "S2"][0]
               if any(r.ok and r.case.key == "S2" for r in cases) else None),
        "网格：%d 节点 / %d 单元；周期配对 %d/%d 对，最大残差 %.2e m"
        % (bm.n_node, bm.n_elem, bm.pair.n_pairs, bm.pair.n_left, bm.pair.max_resid),
        "A 档参照（薄环离心应力）：%s MPa（仅量级参照，不参与评定）"
        % _mpa(an["sigma_ring"]),
    ]
    if step_mode:
        s2 = [r for r in cases if r.ok and r.case.key == "S2"]
        if s2 and s2[0].metrics.get("vm_blade") is not None:
            bullets.insert(
                2,
                "叶身评定峰值等效应力（S2 额定离心）：%s MPa（叶根奇异带内 %s MPa）；"
                "叶尖径向位移 %s mm"
                % (_mpa(s2[0].metrics.get("vm_blade_eval")),
                   _mpa(s2[0].metrics.get("vm_junc")),
                   _mm(s2[0].metrics.get("ur_tip"))))
    if conv and conv.get("key"):
        bullets.insert(
            min(4, len(bullets)),
            "网格敏感性（lc %.4g → %.4g mm）：%s 评定峰值 %s → %s MPa（%+.1f%%）%s"
            % (conv["lc_base"] * 1e3, conv["lc"] * 1e3, conv["key"],
               _mpa(conv.get("vm_base")), _mpa(conv.get("vm_conv")),
               (conv["ratio"] - 1.0) * 100.0 if conv.get("ratio") else 0.0,
               "，加密后**已超许用 %s MPa**，评定值不是网格无关值"
               % _mpa(conv.get("allow")) if conv.get("exceeds") else ""))
    for b in bullets:
        blk.append({"type": "bullet", "text": b})
    if result.get("problems"):
        blk.append({"type": "body",
                    "text": "建模告警：" + "；".join(result["problems"])})

    # ---------------- 1 对象与输入 ----------------
    blk.append({"type": "h1", "text": "1 对象与输入条件"})
    if step_mode:
        blk.append({"type": "body",
                    "text": "对象为 STEP 导入的真实涡轮叶盘（%s），共 %d 个扇区"
                            "（叶片数 %d）。实测：轴孔半径 %s mm、轮缘半径 %s mm、"
                            "叶尖半径 %s mm、轴向厚度 %s mm；叶身角向跨度 %.2f°，"
                            "节距 %.2f°。叶身与轮盘均为实体，交界面处共节点。"
                    % (_path(sinfo.get("step_path")), geo.n_sectors,
                       int(par["n_blades"]), _mm(geo.r_in), _mm(geo.r_out),
                       _mm(sinfo.get("r_tip")), _mm(geo.height),
                       float(sinfo.get("blade_span_deg", 0.0)),
                       float(sinfo.get("pitch_deg", 0.0)))})
    else:
        tenon_txt = ""
        if tenon is not None:
            tenon_txt = ("；榫头：根部半径 %s mm、顶面半径 %s mm、根部宽 %s mm、"
                         "顶部宽 %s mm、轴向长 %s mm（梯形截面）"
                         % (_mm(tenon.r_base), _mm(tenon.r_top), _mm(tenon.w_base),
                            _mm(tenon.w_top), _mm(tenon.height)))
        blk.append({"type": "body",
                    "text": "对象为%s，共 %d 个扇区（叶片数 %d）。轴孔半径 %s mm、"
                            "轮缘半径 %s mm、轴向厚度 %s mm%s。"
                    % ("带榫头涡轮叶盘" if tenon else "涡轮叶盘",
                       geo.n_sectors, int(par["n_blades"]),
                       _mm(geo.r_in), _mm(geo.r_out), _mm(geo.height), tenon_txt)})
    blk.append({"type": "table", "caption": "输入参数清单（含来源与置信度）",
                "headers": ["字段", "取值", "单位", "来源", "置信度"],
                "ratio": [3.0, 2.8, 1.2, 2.6, 1.2], "rows": par.rows()})

    defaults = par.defaulting()
    if defaults:
        head = defaults[:8]
        tail = len(defaults) - len(head)
        text = ("上表中以下字段仍为缺省/估计值，用于正式评定前必须按设计资料核定："
                + "、".join("%s（%s）" % (d[0], d[1]) for d in head))
        if tail > 0:
            text += "等 %d 项（完整清单见参数文件）。" % len(defaults)
        else:
            text += "。"
        blk.append({"type": "body", "text": text})

    # ---------------- 2 建模与假设 ----------------
    blk.append({"type": "h1", "text": "2 建模与假设"})
    blk.append({"type": "body",
                "text": "采用 1/%d 扇区周期对称三维模型：先用 gmsh 建扇区实体并划分二阶"
                        "四面体（C3D10），再在两侧切割面上强制节点一一对应，由 CalculiX "
                        "的 *TIE(CYCLIC SYMMETRY) 与 *CYCLIC SYMMETRY MODEL 引入周期约束。"
                        "轴孔面按固支处理。" % geo.n_sectors})
    if step_mode:
        model_bullets = [
            "几何：由 STEP 实测后切出 1/%d 扇区（切割面位于两叶片之间的间隙），"
            "叶身以**实体**参与求解，其余叶片按周期对称等效；STEP 单位 mm，导入后统一折算为 SI。"
            % geo.n_sectors,
            "叶身-轮盘交界面在 STEP 里是**相切**关系（叶身最低点恰好 r = 轮缘半径，"
            "二面角≈0），模型中按 `fuse` 并成单一实体、交界面共节点，不做接触/摩擦；"
            "该交界线因此是几何奇异点，其峰值应力不参与评定（见第 5 节说明）。",
            "叶片离心力：由 *DLOAD CENTRIF 直接作用在叶身实体上（ω² 与密度），"
            "不需要“榫头顶面等效拉力”，故 S4 与 S2 等价、标为跳过。",
            "温度场：%s" % ("按半径线性插值（轮毂 → 轮缘），热应变按 α(T−T_ref) 计入。"
                            if result["thermal"] else
                            "**未提供**，因此不计热应力与材料高温折减"
                            + ("，结论按“降级使用”封顶。" if capped
                               else "；正式评定必须补齐。")),
            "材料：%s（E=%s GPa、ρ=%s kg/m³、ν=%.2f），各向同性线弹性。"
            % (mat["name"], _g(mat["E"] / 1e9, 3), _g(mat["rho"], 5), float(mat["nu"])),
            "不含塑性、蠕变、疲劳与裂纹扩展评定——本技能只做静强度。",
        ]
    else:
        model_bullets = [
            "几何简化：轮盘按“等厚扇区回转体”建模，真实型线（型面、倒角、篦齿、冷却孔）未计入。",
            "榫头连接：榫头与轮缘为**融合（绑定）**，不计接触、摩擦与相对滑移；榫槽配合间隙、"
            "预紧与磨损均未计入，榫头根部的局部应力偏低。",
            "叶片：叶片本身不建模，其离心拉力以径向分布力施加在榫头顶面（F = m·ω²·r_com）。",
            "温度场：%s" % ("按半径线性插值（轮毂 → 轮缘），热应变按 α(T−T_ref) 计入。"
                            if result["thermal"] else
                            "**未提供**，因此不计热应力与材料高温折减"
                            + ("，结论按“降级使用”封顶。" if capped
                               else "；正式评定必须补齐。")),
            "材料：%s（E=%s GPa、ρ=%s kg/m³、ν=%.2f），各向同性线弹性。"
            % (mat["name"], _g(mat["E"] / 1e9, 3), _g(mat["rho"], 5), float(mat["nu"])),
            "不含塑性、蠕变、疲劳与裂纹扩展评定——本技能只做静强度。",
        ]
    for b in model_bullets:
        blk.append({"type": "bullet", "text": b})

    # ---------------- 3 分析方法 ----------------
    blk.append({"type": "h1", "text": "3 分析方法与工况矩阵"})
    blk.append({"type": "body",
                "text": "流程为 A 档解析估算 → B 档三维有限元主算 → 判据评定三级结构；"
                        "A 档只用于量级校核，最终结论一律由 B 档给出。"})
    blk.append({"type": "formula",
                "text": ("σθ,thin = ρ·ω²·r_mid²" if step_mode else
                         "σθ,thin = ρ·ω²·r_mid²；F_blade = m·ω²·r_com"),
                "mathml": None})
    blk.append({"type": "body",
                "text": "离心载荷经 *DLOAD 的 CENTRIF 标签施加（参数为 ω²、转轴点与轴向）；"
                        + ("叶身自身随离心载荷变形，叶根/叶尖不再需要等效拉力。"
                           if step_mode else
                           "叶片拉力经 *CLOAD 按节点径向分量施加。")
                        + "频率/模态不在本技能范围内。"})
    rows = []
    for r in cases:
        c = r.case
        rows.append([c.key, c.name, "%g" % c.rpm(par),
                     "是" if c.blade_pull else "否",
                     "是" if c.thermal and result["thermal"] else "否",
                     "跳过" if c.skipped else "已算"])
    blk.append({"type": "table", "caption": "工况矩阵", "ratio": [1, 4, 2, 1.4, 1.4, 1.2],
                "headers": ["代号", "工况", "转速/(r·min⁻¹)", "叶片拉力", "温度场", "状态"],
                "rows": rows})

    # ---------------- 4 网格与数值校核 ----------------
    blk.append({"type": "h1", "text": "4 网格与数值校核"})
    desc = bm.describe()
    rows = [["单元类型", "C3D10（二阶四面体）"],
            ["节点数", "%d" % desc["n_node"]],
            ["单元数", "%d" % desc["n_elem"]],
            ["扇区角", "%.4g°" % desc["angle_deg"]],
            ["周期配对数", "%d / %d" % (desc["pair_pairs"], desc["pair_left"])],
            ["周期配对残差", "%.3e m" % desc["pair_resid"]],
            ["轴孔面节点", "%d" % desc["set_sizes"].get("NHOLE", 0)]]
    if step_mode:
        import numpy as _np
        _r = _np.hypot(bm.mesh.coords[:, 0], bm.mesh.coords[:, 1])
        rows.append(["叶身区节点（r ≥ 轮缘半径）", "%d" % int((_r >= geo.r_out - 1e-9).sum())])
        _m = bm.mesh.meta or {}
        if _m.get("volume_err") is not None:
            rows.append(["扇区体积自检",
                         "%.1f mm³（期望 %.1f mm³，偏差 %.2f%%）"
                         % (float(_m.get("volume_actual", 0.0)) * 1e9,
                            float(_m.get("volume_expected", 0.0)) * 1e9,
                            float(_m.get("volume_err", 0.0)) * 100.0)])
    else:
        rows.append(["榫头顶面节点", "%d" % desc["set_sizes"].get("NTENON", 0)])
    blk.append({"type": "table", "caption": "网格与周期约束",
                "headers": ["项目", "数值"], "ratio": [4, 6], "rows": rows})
    blk.append({"type": "body",
                "text": "周期配对残差为右侧节点旋转 +%.4g° 后与左侧节点的最近点距离；"
                        "配对率不足 100%% 时周期约束不再严格等价于整圈结构，报告中会显式告警。"
                        % geo.angle_deg})

    # ---------------- 5 计算结果 ----------------
    blk.append({"type": "h1", "text": "5 计算结果"})
    rows = []
    for r in cases:
        if r.case.skipped:
            rows.append([r.case.key, r.case.name, "跳过"] + ["—"] * 6)
            continue
        if not r.ok:
            rows.append([r.case.key, r.case.name, "失败"] + ["—"] * 6)
            continue
        m = r.metrics
        ur = (_mm((m.get("ur_tip") or m.get("ur_blade") or m.get("ur_rim")))
              if step_mode else _mm(m.get("ur_tenon") or m.get("ur_rim")))
        if step_mode:
            rows.append([r.case.key, r.case.name,
                         _mpa(m.get("vm_eval")), _mpa(m.get("vm_junc")),
                         _mpa(m.get("vm_bore")), _mpa(m.get("vm_rim")),
                         _mpa(m.get("vm_blade_eval")), _mpa(m.get("sth_bore_max")), ur])
        else:
            rows.append([r.case.key, r.case.name,
                         _mpa(m.get("vm_all")), "—", _mpa(m.get("vm_bore")),
                         _mpa(m.get("vm_rim")), _mpa(m.get("vm_tenon")),
                         _mpa(m.get("sth_bore_max")), ur])
    blk.append({"type": "table", "caption": "各工况应力与变形峰值",
                "headers": (["代号", "工况", "σ_vm 评定", "σ_vm 叶根奇异带",
                             "σ_vm 轴孔带", "σ_vm 轮缘带", "σ_vm 叶身",
                             "σθ 轴孔", "u_r 叶尖"]
                            if step_mode else
                            ["代号", "工况", "σ_vm max", "—", "σ_vm 轴孔带",
                             "σ_vm 轮缘带", "σ_vm 榫头", "σθ 轴孔", "u_r 榫头顶/轮缘"]),
                "ratio": [1.0, 2.2, 1.3, 1.45, 1.3, 1.15, 1.15, 1.0, 1.2],
                "rows": rows})
    blk.append({"type": "body",
                "text": "单位：应力 MPa，位移 mm。σ_vm 为 von Mises 等效应力；"
                        "σθ 为柱坐标环向正应力峰值。分区带按半径 15% 带宽取峰值。"
                        + ("“σ_vm 叶根奇异带”为叶身根部与轮缘相切交界线附近"
                           "（±0.6 lc 带内）的峰值，属**网格相关奇异**，"
                           "随网格加密单调增大，**不参与评定**；评定值取该带以外，"
                           "“σ_vm 轮缘带 / σ_vm 叶身”两栏也已扣除该带。"
                           if step_mode else "")})
    _f = _fig("stress", "S3 超转离心工况的 von Mises 应力云图（4 个扇区复制，"
                        "仅用于形态展示，峰值量值见表 4）", width=5.6)
    if _f:
        blk.append(_f)
    _f = _fig("disp", "S3 超转离心工况的径向位移 u_r 云图（4 个扇区复制；"
                      "正=向外，负=向内）", width=5.6)
    if _f:
        blk.append(_f)
    ref_keys = [b["key"] for b in blk if b["type"] == "figure"
                and b["key"] in ("stress", "disp")]
    if "stress" in ref_keys:
        blk.append({"type": "ref", "keys": ["stress"],
                    "before": "S3 超转离心工况的 von Mises 应力云图见 图 ",
                    "after": "，仅用于形态展示；峰值量值以表 4 为准，"
                             "色标超出范围时按饱和显示，不改变评定结论。"})
    if "disp" in ref_keys:
        blk.append({"type": "ref", "keys": ["disp"],
                    "before": "同一工况的径向位移 u_r 云图见 图 ",
                    "after": "，正值为向外膨胀、负值为向内收缩。"})

    # 超转比例自检：离心项与拉力项都 ∝ ω²，故 S3/S2 应力比应接近 k²
    k = float(par["overspeed_factor"])
    s2 = [r for r in cases if r.ok and r.case.key == "S2"]
    s3 = [r for r in cases if r.ok and r.case.key == "S3"]
    if s2 and s3:
        ratio = s3[0].metrics.get("vm_all", 0.0) / max(s2[0].metrics.get("vm_all", 1e-12), 1e-12)
        blk.append({"type": "body",
                    "text": "自检：S3/S2 峰值应力比 = %.3f，理论值 k² = %.3f（二者载荷均 ∝ ω²）；"
                            "偏差 %.1f%% 来自分区峰值位置移动与网格离散。"
                    % (ratio, k * k, abs(ratio - k * k) / (k * k) * 100)})
    if conv and conv.get("key"):
        rows = [[ck, _mpa(v.get("vm_eval")), _mpa(v.get("vm_junc"))]
                for ck, v in sorted(conv["cases"].items())]
        blk.append({"type": "table",
                    "caption": "网格敏感性校核（lc = %.4g mm 的对照网格）"
                              % (conv["lc"] * 1e3),
                    "headers": ["工况", "σ_vm 评定 / MPa", "σ_vm 叶根奇异带 / MPa"],
                    "ratio": [1.4, 2.4, 2.4], "rows": rows})
        blk.append({"type": "body",
                    "text": "对照网格 %d 节点 / %d 单元，周期配对 %d/%d（残差 %.2e m）。"
                            "评定峰值由 %s MPa（lc %.4g mm）变为 %s MPa（lc %.4g mm），"
                            "变化 %+.1f%%%s"
                    % (conv["n_node"], conv["n_elem"], conv["pairs"], conv["n_left"],
                       conv["resid"], _mpa(conv.get("vm_base")), conv["lc_base"] * 1e3,
                       _mpa(conv.get("vm_conv")), conv["lc"] * 1e3,
                       (conv["ratio"] - 1.0) * 100.0 if conv.get("ratio") else 0.0,
                       "；**已越过许用 %s MPa**，即评定值随网格加密仍单调增大，"
                       "本报告结论不能作为网格无关的最终判定。"
                       % _mpa(conv.get("allow")) if conv.get("exceeds") else
                       "；仍未收敛，正式评定需继续加密直至稳定。")})
        _f = _fig("conv", "网格敏感性：评定峰值随网格尺寸的变化（虚线为许用应力）")
        if _f:
            blk.append(_f)
            blk.append({"type": "ref", "keys": ["conv"],
                        "before": "评定峰值随网格尺寸的变化见图 ",
                        "after": "，细线为许用应力；加密后已越过许用，说明本报告的"
                                 "评定值不是网格无关值。"})

    # ---------------- 6 判据评定 ----------------
    blk.append({"type": "h1", "text": "6 判据评定"})
    blk.append({"type": "table", "caption": "判据阈值（可配置项）",
                "headers": ["判据", "取值", "单位", "来源", "口径"],
                "ratio": [2.6, 1.2, 0.9, 1.2, 4.6], "rows": crit.rows()})
    rows = []
    for row in ev["rows"]:
        if row.get("skipped"):
            rows.append([row["key"], row["name"], "—", "—", "—", "跳过", row.get("note", "")])
        elif row.get("ok") is None:
            rows.append([row["key"], row["name"], _mpa(row.get("vm_max")), "—", "—",
                         "未评定", row.get("note", "")])
        else:
            rows.append([row["key"], row["name"], _mpa(row.get("vm_max")),
                         _mpa(row.get("allow")), _pct(row.get("margin_pct")),
                         "通过" if row["ok"] else "不通过", row.get("note", "")])
    blk.append({"type": "table", "caption": "逐工况强度评定",
                "headers": ["代号", "工况", "σ_vm max", "许用", "裕度", "判定", "依据"],
                "ratio": [1.0, 2.2, 1.2, 1.2, 1.2, 1.0, 3.1], "rows": rows})
    if result["thermal"]:
        blk.append({"type": "body", "text": "温度场已计入，材料性能按常温取值，未做高温折减。"})
    else:
        blk.append({"type": "body",
                    "text": "**无温度场**：热应力、热变形与材料高温性能折减均未评估"
                            + ("，结论按约定封顶为“降级使用”。" if capped else "。")})
    for w in ev.get("warns", []):
        blk.append({"type": "bullet", "text": "告警：" + w})
    for f in ev.get("fails", []):
        blk.append({"type": "bullet", "text": "不满足：" + f})

    # ---------------- 7 适用边界 ----------------
    blk.append({"type": "h1", "text": "7 适用边界与限制"})
    limits = [
        "结论仅对应本报告给出的几何、材料与载荷；任一参数变更都须重算。",
        ("几何取自 STEP：叶身型面为真实几何，但厚度方向的单元层数仍决定弯曲应力精度；"
         "叶根与轮缘相切的交界线是应力奇异点（峰值随网格加密持续增大），"
         "报告中单列并排除在评定之外，带内数值不可用于设计。" if step_mode else
         "轮盘型线为等厚简化，实际型面会改变刚度分布，轮缘与轴孔峰值应力可能偏差 10%~20%。"),
        ("叶身与轮盘按共节点（绑定）连接；真实榫连接/焊接的接触刚度、配合间隙与微动磨损"
         "未计入，叶根局部应力偏低。" if step_mode else
         "榫头按绑定处理，真实榫槽的接触应力、微动磨损与配合间隙未计入。"),
        "轴孔面按**全固定**处理，径向热膨胀被完全约束，会**严重高估**含温度场工况（S5/S6）"
        "的轴孔热应力；正式评定应改为轴-盘联合模型或径向弹簧支承。",
        "不含低周疲劳寿命、蠕变、裂纹扩展与超转破裂转速（burst）评定。",
        "周期对称假设要求叶片与榫头整圈均布；存在失谐（mistuning）时本模型不适用。",
        "判据缺省值（安全系数、许用应力）为通用占位，**必须**按型号规范替换后再签字。",
    ]
    if conv and conv.get("exceeds"):
        limits.insert(
            1, "**评定值不是网格无关值**：lc %.4g → %.4g mm 时 %s 的评定峰值由 %s 涨到 %s MPa"
               "（%+.1f%%，已超许用 %s）。叶根-轮缘相切线附近的奇异应力场衰减很慢，"
               "仅把 ±0.6 lc 带排除在评定外不足以消除网格相关性；给出最终结论前必须"
               "改几何（过渡圆角/真实榫槽）或改接触建模，并证明峰值稳定。"
            % (conv["lc_base"] * 1e3, conv["lc"] * 1e3, conv["key"],
               _mpa(conv.get("vm_base")), _mpa(conv.get("vm_conv")),
               (conv["ratio"] - 1.0) * 100.0 if conv.get("ratio") else 0.0,
               _mpa(conv.get("allow"))))
    for b in limits:
        blk.append({"type": "bullet", "text": b})

    blk.append({"type": "h1", "text": "8 后续工作建议"})
    for b in [
        "补充温度场（轮毂/轮缘温度或实测分布），重算 S5/S6 并取消“降级使用”封顶。",
        ("对本 STEP 模型做网格无关性检查（至少 3 套网格：lc 与叶身加密分别做），"
         "确认叶尖/叶根峰值应力收敛。" if step_mode else
         "用真实盘型线（STEP/NX 剖面）替换等厚扇区，做一次网格无关性检查（3 套网格对比）。"),
        "如需榫头/叶根局部应力，建立接触对（*CONTACT PAIR）并给出配合间隙与摩擦系数。",
        "需要寿命评定时，接入低周疲劳（应变寿命）与蠕变-疲劳交互评定。",
    ]:
        blk.append({"type": "bullet", "text": b})
    return blk


# ---------------------------------------------------------------- 渲染器

def build_markdown(result) -> str:
    out = []
    t_no = 0
    f_no = 0
    fig_no = {}
    for b in blocks(result):
        t = b["type"]
        if t == "title":
            out += ["# %s" % b["text"], ""]
        elif t == "subtitle":
            out += ["> %s" % b["text"], ""]
        elif t == "h1":
            out += ["## %s" % b["text"], ""]
        elif t == "h2":
            out += ["### %s" % b["text"], ""]
        elif t == "body":
            out += [b["text"], ""]
        elif t == "bullet":
            out += ["- %s" % b["text"], ""]
        elif t == "callout":
            out += ["**%s**：%s" % (b["label"], b["text"]), ""]
        elif t == "formula":
            out += ["```", b["text"], "```", ""]
        elif t == "table":
            t_no += 1
            if b.get("caption"):
                out += ["**表 %d　%s**" % (t_no, b["caption"]), ""]
            out.append("| " + " | ".join(str(h) for h in b["headers"]) + " |")
            out.append("|" + "|".join(["---"] * len(b["headers"])) + "|")
            for row in b["rows"]:
                out.append("| " + " | ".join("" if v is None else str(v) for v in row) + " |")
            out.append("")
        elif t == "figure":
            f_no += 1
            if b.get("key"):
                fig_no[b["key"]] = f_no
            out += ["![%s](%s)" % (b["caption"], b["rel"]), "",
                    "**图 %d　%s**" % (f_no, b["caption"]), ""]
        elif t == "ref":
            nums = [fig_no[k] for k in b["keys"] if k in fig_no]
            if nums:
                out += [b["before"] + "、".join(str(n) for n in nums) + b["after"], ""]
    return "\n".join(out).strip() + "\n"


def build_docx(result, path: str, template: str = None) -> str:
    card = docx_card.Card(template=template)
    fig_ref = {}
    for b in blocks(result):
        t = b["type"]
        if t == "title":
            card.title(b["text"])
        elif t == "subtitle":
            card.subtitle(b["text"])
        elif t == "h1":
            card.h1(b["text"])
        elif t == "h2":
            card.h2(b["text"])
        elif t == "body":
            card.body(b["text"])
        elif t == "bullet":
            card.bullet(b["text"])
        elif t == "callout":
            card.callout(b["label"], b["text"])
        elif t == "formula":
            card.formula(b.get("mathml"), b["text"])
        elif t == "table":
            card.table(b["headers"], b["rows"], caption=b.get("caption"),
                       col_ratio=b.get("ratio"))
        elif t == "figure":
            n, bid = card.figure(b["path"], b["caption"], width_in=b.get("width", 6.2))
            if b.get("key"):
                fig_ref[b["key"]] = (n, bid)
        elif t == "ref":
            items = [fig_ref[k] for k in b["keys"] if k in fig_ref]
            if items:
                card.refer_many(b["before"], items, b["after"])
    return card.save(path, title="涡轮叶盘强度分析报告")
