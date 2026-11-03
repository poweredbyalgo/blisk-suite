"""报告内容层（振动）：块列表 + markdown / Word 两个渲染器。

块类型与 `fe_core.docx_card.Card` 一一对应，Word 与 markdown 逐节逐句同源，
不存在"两份内容各写一遍"的漂移风险。
"""
from __future__ import annotations

import datetime
import os

from .core import docx_card
from .campbell import alias_nd


def _hz(x, n=1):
    return "—" if x is None else "%.*f" % (n, x)


def _pct(x, n=2):
    return "—" if x is None else "%.*f%%" % (n, x)


def _rpm(x, n=0):
    return "—" if x is None else "%.*f" % (n, x)


def _path(p) -> str:
    """只留路径末两级，避免整条绝对路径被两端对齐拉成大字距。"""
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


def blocks(result) -> list:
    figs = result.get("figures") or {}

    def _fig(key, caption, width=6.2):
        p = figs.get(key)
        if not p or not os.path.isfile(p):
            return None
        return {"type": "figure", "key": key, "path": p,
                "rel": "figs/" + os.path.basename(p),
                "caption": caption, "width": width}

    if not result.get("ok"):
        return [
            {"type": "title", "text": "涡轮叶盘振动分析报告"},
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
    speeds = result["speeds"]
    branches = result["branches"]
    exc = result["excitations"]
    crossings = result["crossings"]
    fsm = result["fsm"]
    ev = result["eval"]
    geo = par.geometry()
    tenon = par.tenon()
    step_mode = bool(par["step_file"])
    sinfo = getattr(bm, "step_meta", {}) or {}
    nd_max = int(result["nd_used"])
    n_orders = int(par["n_modes_per_nd"])
    rated = float(par["rpm_rated"])
    band = result["band"]
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    # 结论是否被"输入不完整"封顶：缺温度场时热态预应力未评估；判据层也会因
    # 告警/未覆盖项把"通过"降级成"降级使用"（`criteria.evaluate`），那时
    # `ev["capped"]` 不会被置位，故这里按最终结论等级再判一次。
    capped = bool(ev.get("capped")) or (
        result["verdict"] == "降级使用" and not result["thermal"])

    blk = [{"type": "title", "text": "涡轮叶盘振动分析报告"},
           {"type": "subtitle",
            "text": "材料 %s ｜ 额定 %g r/min ｜ 1/%d 扇区（%g°） ｜ 节径 0..%d"
                    % (mat["name"], rated, geo.n_sectors, geo.angle_deg, nd_max)},
           {"type": "subtitle",
            "text": "%s ｜ 生成 %s"
                    % ("STEP 真实几何" if step_mode else "参数化扇区", stamp)}]

    # ---------------- 结论摘要 ----------------
    blk.append({"type": "h1", "text": "结论摘要"})
    worst = fsm["rows"][0] if fsm["rows"] else None
    text = "%s。" % result["verdict"]
    if worst is not None:
        text += ("最小频率分离裕度 %.2f%%（阈值 %.1f%%），出现在节径 %d 第 %d 阶"
                 "（%.1f Hz）与 EO=%d（%s）。"
                 % (worst["fsm"], fsm["limit"], worst["nd"], worst["order"],
                    worst["f_n"], worst["eo"], worst["source"]))
    text += ("工作转速带 %.0f~%.0f r/min 内共 %d 个共振交点。"
             % (band[0], band[1], len(ev["resonance"])))
    if not result["thermal"]:
        if capped:
            text += ("本次**未提供温度场**，热态预应力未评估，结论由“%s”"
                     "封顶为“降级使用”。" % ev.get("capped_from", "通过"))
        else:
            text += ("本次**未提供温度场**，热态预应力未评估"
                     "（不影响上述判定，但正式评定仍需补齐）。")
    blk.append({"type": "callout", "label": "结论等级", "text": text})

    n_mode = sum(len(s.modes) for s in speeds if s.ok)
    blk.append({"type": "bullet",
                "text": "模态总数（去重后，%d 个转速点）：%d 个；节径 0..%d，"
                        "每族目标 %d 阶" % (len(speeds), n_mode, nd_max, n_orders)})
    blk.append({"type": "bullet",
                "text": "网格：%d 节点 / %d 单元；周期配对 %d/%d 对，最大残差 %.2e m"
                        % (bm.n_node, bm.n_elem, bm.pair.n_pairs,
                           bm.pair.n_left, bm.pair.max_resid)})
    if branches:
        rmax = max(b.resid for b in branches)
        blk.append({"type": "bullet",
                    "text": "f²–ω² 拟合：%d 个模态族，最大相对残差 %.2f%%"
                            % (len(branches), rmax * 100.0)})
    an = result["analytic"]
    if an.get("ring"):
        blk.append({"type": "bullet",
                    "text": "A 档参照（薄环面外弯曲，仅量级参照）：ND2 %.0f Hz、"
                            "ND%d %.0f Hz" % (an["ring"].get(2, float("nan")), nd_max,
                                              an["ring"].get(nd_max, float("nan")))})
    elif an.get("t_over_rm") is not None:
        blk.append({"type": "bullet",
                    "text": "A 档（薄环近似）**不适用**：轮盘 t/r_m = %.2f > 0.25，"
                            "厚盘超出了该式的适用范围，故不给出估算值"
                            % float(an["t_over_rm"])})
    if result.get("problems"):
        blk.append({"type": "body",
                    "text": "建模告警：" + "；".join(result["problems"])})

    # ---------------- 1 对象与输入 ----------------
    blk.append({"type": "h1", "text": "1 对象与输入条件"})
    if step_mode:
        blk.append({"type": "body",
                    "text": "对象为 STEP 导入的真实涡轮叶盘（%s），共 %d 个扇区"
                            "（叶片数 %d）。实测：轴孔半径 %g mm、轮缘半径 %g mm、"
                            "叶尖半径 %g mm、轴向厚度 %g mm；叶身角向跨度 %.2f°，"
                            "节距 %.2f°。叶身与轮盘均为实体，交界面处共节点。"
                    % (_path(sinfo.get("step_path")), geo.n_sectors,
                       int(par["n_blades"]), geo.r_in * 1e3, geo.r_out * 1e3,
                       (sinfo.get("r_tip") or 0.0) * 1e3, geo.height * 1e3,
                       float(sinfo.get("blade_span_deg", 0.0)),
                       float(sinfo.get("pitch_deg", 0.0)))})
    else:
        tenon_txt = ""
        if tenon is not None:
            tenon_txt = ("；榫头：根部半径 %g mm、顶面半径 %g mm、根部宽 %g mm、"
                         "顶部宽 %g mm、轴向长 %g mm（梯形截面）"
                         % (tenon.r_base * 1e3, tenon.r_top * 1e3,
                            tenon.w_base * 1e3, tenon.w_top * 1e3,
                            tenon.height * 1e3))
        blk.append({"type": "body",
                    "text": "对象为%s，共 %d 个扇区（叶片数 %d）。轴孔半径 %g mm、"
                            "轮缘半径 %g mm、轴向厚度 %g mm%s。"
                    % ("带榫头涡轮叶盘" if tenon else "涡轮叶盘",
                       geo.n_sectors, int(par["n_blades"]),
                       geo.r_in * 1e3, geo.r_out * 1e3, geo.height * 1e3, tenon_txt)})
    blk.append({"type": "table", "caption": "输入参数清单（含来源与置信度）",
                "headers": ["字段", "取值", "单位", "来源", "置信度"],
                "ratio": [3.0, 2.9, 1.2, 2.6, 1.2], "rows": par.rows()})
    defaults = par.defaulting()
    if defaults:
        head = defaults[:8]
        tail = len(defaults) - len(head)
        txt = ("上表中以下字段仍为缺省/估计值，用于正式评定前必须按设计资料核定："
               + "、".join("%s（%s）" % (d[0], d[1]) for d in head))
        txt += ("等 %d 项（完整清单见参数文件）。" % len(defaults)) if tail else "。"
        blk.append({"type": "body", "text": txt})

    # ---------------- 2 建模与假设 ----------------
    blk.append({"type": "h1", "text": "2 建模与假设"})
    blk.append({"type": "body",
                "text": "采用 1/%d 扇区周期对称三维实体模型：gmsh 建扇区并划分二阶"
                        "四面体（C3D10），两侧切割面强制节点一一对应，再由 CalculiX "
                        "的 *TIE(CYCLIC SYMMETRY) 与 *CYCLIC SYMMETRY MODEL 引入周期"
                        "约束；轴孔面按固支处理。" % geo.n_sectors})
    bullets = ([
        "几何：由 STEP 实测后切出 1/%d 扇区（切割面位于两叶片之间的间隙），"
        "叶身以**实体**参与模态求解，其余叶片按周期对称等效；STEP 单位 mm，导入后折算为 SI。"
        % geo.n_sectors,
        "叶身-轮盘交界面由 gmsh fragment 保形离散（共节点），不做接触；真实榫连接"
        "（若 STEP 里已建成）的接触刚度与间隙未单独建模。",
        "预应力：离心（*DLOAD CENTRIF，直接作用在叶身与盘体）与温度场（若提供）经静力步"
        "施加，频率步用 *STEP,PERTURBATION 读取该预应力；叶身离心刚化因此是**真实计入**的。",
    ] if step_mode else [
        "几何简化：轮盘按“等厚扇区回转体”建模，真实型线（型面、倒角、篦齿、冷却孔）未计入。",
        "叶片：叶片本身不建模，其离心拉力以径向分布力施加在榫头顶面（F = m·ω²·r_com），"
        "作为**预应力**计入刚度；叶片自身的弯曲/扭转模态不在本模型内。",
        "榫头连接：榫头与轮缘按**融合（绑定）**处理，不计接触、摩擦与相对滑移；"
        "实际榫连接的接触刚度会降低轮缘局部刚度，本模型频率可能偏高。",
    ]) + [
        "温度场：%s" % ("按半径线性插值（轮毂→轮缘），以热应变 α(T−T_ref) 计入预应力。"
                        if result["thermal"] else
                        ("**未提供**，热态预应力与材料高温折减均未评估，"
                         "结论因此封顶为“降级使用”。" if capped else
                         "**未提供**，热态预应力与材料高温折减均未评估"
                         "（不影响本次判定，但正式评定仍需补齐）。")),
        "材料：%s（E=%s GPa、ρ=%s kg/m³、ν=%.2f），各向同性线弹性、无阻尼。"
        % (mat["name"], _g(mat["E"] / 1e9, 3), _g(mat["rho"], 5), float(mat["nu"])),
        "未计陀螺效应（Coriolis）、转子动力学（轴承/支承刚度）、气动阻尼与失谐（mistuning）。",
    ]
    for b in bullets:
        blk.append({"type": "bullet", "text": b})

    # ---------------- 3 分析方法与工况矩阵 ----------------
    blk.append({"type": "h1", "text": "3 分析方法与工况矩阵"})
    blk.append({"type": "body",
                "text": "流程为 A 档解析估算 → B 档三维周期对称模态（含预应力）→ "
                        "坎贝尔/FSM 判据三级结构；A 档只做量级校核，结论一律由 B 档给出。"})
    blk.append({"type": "formula",
                "text": "f² = f₀² + c·ω²；ω_res = √[ f₀² / ( (EO/2π)² − c ) ]；"
                        "FSM = |f_exc − f_n| / f_n × 100%",
                "mathml": None})
    blk.append({"type": "body",
                "text": "每个转速点一个 job：一个静力步建立预应力，随后对每个节径各写一个 "
                        "*STEP,PERTURBATION 频率步（*SELECT CYCLIC SYMMETRY MODES "
                        "逐节径选择）。ccx 对每个模态输出前后行波一对（同频），"
                        "按频率去重后即为该节径的模态阶数。"})
    rows = [[i + 1, "%g" % s.rpm, "%.4g× 额定" % (s.rpm / rated),
             "已算（%d 个模态）" % len(s.modes) if s.ok else "失败：%s" % s.message,
             "%.1f s" % s.seconds]
            for i, s in enumerate(speeds)]
    blk.append({"type": "table", "caption": "转速点矩阵（频率求解与坎贝尔拟合）",
                "headers": ["序号", "转速/(r·min⁻¹)", "倍率", "状态", "求解用时"],
                "ratio": [0.8, 2.2, 1.6, 4.0, 1.4], "rows": rows})
    rows = [[nd, "%d" % n_orders,
             "*SELECT CYCLIC SYMMETRY MODES,NMIN=%d,NMAX=%d" % (nd, nd),
             "%d" % (2 * n_orders)] for nd in range(nd_max + 1)]
    blk.append({"type": "table", "caption": "频率步与请求模态数",
                "headers": ["节径", "目标阶数", "选择卡", "请求模态数"],
                "ratio": [1.0, 1.4, 5.0, 1.6], "rows": rows})
    blk.append({"type": "table", "caption": "激励阶次（EO）",
                "headers": ["EO", "来源", "有效节径（N=%d）" % int(par["n_blades"])],
                "ratio": [1.2, 3.0, 2.2],
                "rows": [[e["eo"], e["source"],
                          "%d" % alias_nd(int(e["eo"]), int(par["n_blades"]))]
                         for e in exc]})
    if nd_max != int(result["nd_param"]):
        blk.append({"type": "body",
                    "text": "为覆盖全部激励阶次，节径上限由参数值 %d **自动扩展**到 %d"
                            "（最大有效节径 %d）；代价是频率步数增加。若只需评定部分"
                            "激励，可关闭 auto_nd 并接受未覆盖项被标为告警。"
                            % (int(result["nd_param"]), nd_max,
                               int(result["alias_max"]))})
    if result["uncovered"]:
        blk.append({"type": "body",
                    "text": "以下激励阶次的有效节径超出节径上限，**未参与评定**：%s。"
                            % "、".join("EO=%d（%s）" % (e["eo"], e["source"])
                                       for e in result["uncovered"])})

    # ---------------- 4 网格与数值校核 ----------------
    blk.append({"type": "h1", "text": "4 网格与数值校核"})
    desc = bm.describe()
    n_raw = sum(s.n_raw for s in speeds if s.ok)
    blk.append({"type": "table", "caption": "网格、周期约束与模态数量",
                "headers": ["项目", "数值"], "ratio": [4, 6],
                "rows": [["单元类型", "C3D10（二阶四面体）"],
                         ["节点数", "%d" % desc["n_node"]],
                         ["单元数", "%d" % desc["n_elem"]],
                         ["扇区角", "%.4g°" % desc["angle_deg"]],
                         ["周期配对数", "%d / %d" % (desc["pair_pairs"], desc["pair_left"])],
                         ["周期配对残差", "%.3e m" % desc["pair_resid"]],
                         ["去重前模态行数", "%d" % n_raw],
                         ["去重后模态数", "%d" % n_mode],
                         ["最大节径", "%d" % nd_max]]})
    blk.append({"type": "body",
                "text": "周期配对残差为右侧节点旋转 +%.4g° 后与左侧节点的最近点距离；"
                        "配对率不足 100%% 时周期约束不再严格等价于整圈结构，报告中会显式告警。"
                        "每个节径请求的模态数是目标阶数的 2 倍，因为 ccx 会同时输出"
                        "前/后行波（同频简并）。" % geo.angle_deg})
    if branches:
        rmax = max(b.resid for b in branches)
        blk.append({"type": "body",
                    "text": "频率-转速拟合 f² = f₀² + c·ω² 的最大相对残差为 %.2f%%；"
                            "残差偏大通常意味着转速点过稀或高阶模态跟踪跳阶。"
                            % (rmax * 100.0)})

    # ---------------- 5 计算结果 ----------------
    blk.append({"type": "h1", "text": "5 计算结果"})
    headers = ["节径", "阶次"] + ["%g r/min" % s.rpm for s in speeds]
    rows = []
    for (nd, order), row in sorted(result["matrix"].items()):
        rows.append([nd, order] + [_hz(row.get(s.rpm)) for s in speeds])
    blk.append({"type": "table", "caption": "各转速点模态频率 / Hz",
                "headers": headers,
                "ratio": [0.9, 0.9] + [1.6] * len(speeds), "rows": rows})

    rows = []
    shown = 0
    for c in crossings:
        if c["rpm"] is None:
            continue
        if shown >= 12:
            break
        rows.append([c["nd"], c["order"], _hz(c["f_n"]), c["eo"], c["source"],
                     _rpm(c["rpm"]), "是" if c["in_band"] else "否"])
        shown += 1
    blk.append({"type": "table", "caption": "坎贝尔交点（EO 线与模态线，按交点转速升序）",
                "headers": ["节径", "阶次", "f_n@额定 / Hz", "EO", "激励来源",
                            "交点转速/(r·min⁻¹)", "工作带内"],
                "ratio": [0.8, 0.8, 1.8, 0.8, 2.1, 1.9, 1.4],
                "rows": rows})
    blk.append({"type": "body",
                "text": "工作转速带为 %.0f~%.0f r/min（额定 ±%g%%）。仅列前 12 个交点，"
                        "完整表见结果 JSON。"
                        % (band[0], band[1], float(par["rpm_op_band_pct"]))})
    _f = _fig("campbell", "坎贝尔图：各节径模态频率随转速（实线）、EO 激励（虚线）"
                          "与工作带（橙色）；红点为共振交点")
    if _f:
        blk.append(_f)
        blk.append({"type": "ref", "keys": ["campbell"],
                    "before": "各节径模态频率随转速的变化、EO 激励线与共振交点见 图 ",
                    "after": "，橙带为工作转速带，红点为交点；交点转速与频率的"
                             "数值以表 7 为准。"})

    rows = []
    for r in fsm["rows"][:10]:
        rows.append([r["nd"], r["order"], _hz(r["f_n"]), r["eo"], r["source"],
                     _hz(r["f_exc"]), _pct(r["fsm"]),
                     "通过" if r["pass"] else "不足"])
    blk.append({"type": "table", "caption": "额定转速频率分离裕度（按裕度升序，前 10 项）",
                "headers": ["节径", "阶次", "f_n / Hz", "EO", "激励来源",
                            "f_激励 / Hz", "FSM / %", "判定"],
                "ratio": [0.8, 0.8, 1.5, 0.8, 2.0, 1.6, 1.3, 1.1], "rows": rows})
    blk.append({"type": "body",
                "text": "FSM 只统计与模态节径**混叠后相同**的激励阶次（nd = EO mod N，"
                        "超过 N/2 时折叠为 N − nd）；阈值为 %g%%。"
                        % float(crit["fsm_limit"])})
    _f = _fig("fsm", "额定转速频率分离裕度（按裕度升序，红=低于下限）")
    if _f:
        blk.append(_f)
        blk.append({"type": "ref", "keys": ["fsm"],
                    "before": "额定转速下各（节径, 阶次, EO）组合的频率分离裕度见 图 ",
                    "after": "，红条为低于下限的项；逐项数值以表 8 为准。"})
    an5 = result["analytic"]
    if an5.get("ring"):
        blk.append({"type": "body",
                    "text": "A 档薄环近似仅给 nd ≥ 2 的面外弯曲频率量级，厚盘模型实测值"
                            "通常明显低于该估计，二者**不用于判定**。"})
    elif an5.get("t_over_rm") is not None:
        blk.append({"type": "body",
                    "text": "A 档薄环近似在本模型**不适用**（t/r_m = %.2f > 0.25，厚盘），"
                            "故报告不给估算值；频率结论全部由 B 档三维周期对称模态给出。"
                            % float(an5["t_over_rm"])})

    # ---------------- 6 判据评定 ----------------
    blk.append({"type": "h1", "text": "6 判据评定"})
    blk.append({"type": "table", "caption": "判据阈值（可配置项）",
                "headers": ["判据", "取值", "单位", "来源", "口径"],
                "ratio": [2.4, 1.2, 1.0, 1.2, 4.2], "rows": crit.rows()})
    rows = []
    for r in ev["rows"]:
        rows.append([r["nd"], r["order"], _hz(r["f_n"]), r["eo"], r["source"],
                     _hz(r["f_exc"]), _pct(r["fsm"]),
                     "通过" if r["pass"] else "不足"])
    blk.append({"type": "table", "caption": "逐项 FSM 评定（全部项）",
                "headers": ["节径", "阶次", "f_n / Hz", "EO", "激励来源",
                            "f_激励 / Hz", "FSM / %", "判定"],
                "ratio": [0.8, 0.8, 1.5, 0.8, 2.0, 1.6, 1.3, 1.1], "rows": rows})
    if ev["resonance"]:
        rows = [[r["nd"], r["order"], _hz(r["f_n"]), r["eo"], r["source"],
                 _rpm(r["rpm"])] for r in ev["resonance"]]
        blk.append({"type": "table", "caption": "工作转速带内的共振交点",
                    "headers": ["节径", "阶次", "f_n / Hz", "EO", "激励来源",
                                "交点转速/(r·min⁻¹)"],
                    "ratio": [0.9, 0.9, 1.7, 0.9, 2.4, 2.2], "rows": rows})
    else:
        blk.append({"type": "body",
                    "text": "工作转速带内无共振交点。"})
    if not result["thermal"]:
        blk.append({"type": "body",
                    "text": "**无温度场**：热态预应力与材料高温性能折减均未评估"
                            + ("，结论封顶为“降级使用”。" if capped else
                               "（不影响本次判定，但正式评定仍需补齐）。")})
    for w in ev.get("warns", []):
        blk.append({"type": "bullet", "text": "告警：" + w})
    for f in ev.get("fails", []):
        blk.append({"type": "bullet", "text": "不满足：" + f})

    # ---------------- 7 适用边界与限制 ----------------
    blk.append({"type": "h1", "text": "7 适用边界与限制"})
    limits = [
        "结论仅对应本报告给出的几何、材料、转速与激励阶次；任一参数变更都须重算。",
        ("几何取自 STEP：叶身型面为真实几何，模态频率仍受网格离散影响（尤其叶身厚度方向"
         "的单元层数），须做网格无关性检查后才能用于正式评定。" if step_mode else
         "轮盘型线为等厚简化，真实型面会改变刚度分布，模态频率可能偏差 5%~15%。"),
        ("叶身-轮盘按共节点（绑定）连接，真实榫连接的接触刚度与间隙未计入；"
         "若 STEP 中未建出榫头/榫槽细节，这部分柔度会缺失，频率可能偏高。" if step_mode else
         "叶片未建模：叶身自身的一阶弯曲/扭转模态（通常 100~500 Hz 量级且受离心刚化"
         "影响很大）不在本报告内，叶-盘耦合模态也无法复现。"),
        "榫头按融合（绑定）处理，真实榫连接为接触，接触刚度与配合间隙会降低局部刚度，"
        "本模型频率可能**偏高**。",
        "未计陀螺效应与转子动力学：整圈行波频率的前/后向分裂（Coriolis）未评估，"
        "带轴系支承时的临界转速也不在本模型内。",
        "无阻尼：真实结构有材料/干摩擦阻尼，共振峰有有限幅值；本报告只做频率避让，"
        "不做共振响应幅值评定。",
        "周期对称假设要求叶片与榫头整圈均布；存在失谐（mistuning）时 nd 族模态会分裂，"
        "本模型不适用。",
        "轴孔面按**全固定**处理：径向与轴向热膨胀被完全约束，含温度场时热态预应力被抬高，"
        "轴孔附近热应力也显著高于真实支承；正式评定应改为轴-盘联合模型或径向弹簧支承。",
        "判据缺省值（FSM 下限、工作转速带）为通用占位，**必须**按型号规范替换后再签字。",
    ]
    if step_mode:
        # 第 4 条（"榫头按融合"）已被上面 STEP 口径的第 3 条覆盖，去掉；下标是 0 起
        limits.pop(3)
    for b in limits:
        blk.append({"type": "bullet", "text": b})

    blk.append({"type": "h1", "text": "8 后续工作建议"})
    for b in [
        "补充温度场（轮毂/轮缘温度或实测分布），重算预应力并取消“降级使用”封顶。",
        ("对本 STEP 模型做网格无关性检查（至少 3 套：整体 lc 变化 + 叶身局部加密），"
         "确认叶身弯曲/扭转频率收敛。" if step_mode else
         "用真实盘型线（STEP/NX 剖面）替换等厚扇区，并做网格无关性检查（3 套网格对比）。"),
        "如需叶-盘耦合模态，把叶片建进同一扇区（或做整圈失谐分析）。",
        "如需共振响应幅值，接入阻尼（材料 + 干摩擦）与气动激励幅值，做受迫响应。",
        "如需转子动力学评定，加入陀螺效应与轴系支承刚度，给出整圈临界转速。",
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
        elif t == "figure":
            n, bid = card.figure(b["path"], b["caption"], width_in=b.get("width", 6.2))
            if b.get("key"):
                fig_ref[b["key"]] = (n, bid)
        elif t == "table":
            card.table(b["headers"], b["rows"], caption=b.get("caption"),
                       col_ratio=b.get("ratio"))
        elif t == "ref":
            items = [fig_ref[k] for k in b["keys"] if k in fig_ref]
            if items:
                card.refer_many(b["before"], items, b["after"])
    return card.save(path, title="涡轮叶盘振动分析报告")
