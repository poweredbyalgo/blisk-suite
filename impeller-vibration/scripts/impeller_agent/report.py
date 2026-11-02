"""后处理层：把整盘分析结果组织成可交付的 Markdown 报告。"""
from __future__ import annotations


def _f(x, n=1):
    if x is None:
        return "—"
    if isinstance(x, str):
        return x
    return f"{x:.{n}f}"


def build_markdown(r: dict) -> str:
    if not r.get("ok"):
        return f"# 分析未完成\n\n{r.get('error', '未知错误')}\n"

    geo = r["geometry"]
    mat = r["material"]
    bl = r["blisk"]
    prim = bl["primary"]
    fsm = r["fsm"]
    ver = r["verification"]

    L = []
    A = L.append

    A("# 离心叶轮整盘振动分析报告")
    A("")
    A(f"**分析对象**：{geo['blade_count']} 叶片离心叶轮，"
      f"叶根半径 {_f(geo['hub_inlet_radius'], 0)} → {_f(geo['hub_outlet_radius'], 0)} mm（沿轮毂型线变化），"
      f"出口叶高 {_f(geo['span_outlet'], 0)} mm")
    A("")
    A(f"**工况**：额定转速 {_f(r['rpm_rated'], 0)} r/min，材料 {mat['key']}")
    A("")
    A(f"**结论等级**：{ver['verdict']['grade']} —— {ver['verdict']['verdict']}")
    A("")

    dwg = r.get("drawing") or {}
    if dwg:
        meta = dwg.get("meta") or {}
        bits = [f"工程图 `{dwg.get('file', '')}`"]
        if meta.get("drawing_no"):
            bits.append(f"图号 {meta['drawing_no']}")
        if meta.get("scale"):
            bits.append(f"比例 {meta['scale']}")
        if meta.get("weight_kg"):
            bits.append(f"标称重量 {meta['weight_kg']} kg")
        A(f"**输入来源**：{'，'.join(bits)}；几何参数由图纸文本层解析，"
          f"各字段来源与置信度见第 7 节输入清单（「图纸推导」「经验估计」项须以三维数模复核）")
        A("")

    # ---------------- 1 ----------------
    A("## 1 建模思路")
    A("")
    A("本版以**整盘叶轮**为分析主体，不再把叶片当作孤立的悬臂梁：")
    A("")
    A("| 构件 | 模型 | 说明 |")
    A("|---|---|---|")
    A("| 轮盘 | 轴对称实体单元（r-z 平面四边形，3 自由度/节点） | 周向按 cos(nθ)/sin(nθ) 作傅里叶节径展开，"
      "n=0 即伞形（盘形）模态 |")
    A("| 叶片 | 展开面内的板单元（5 自由度/节点） | 法向沿周向；含平面应力块与 MITC4 弯曲块；"
      "展开弦向 = 子午弧长 / sin β₂ |")
    A("| 连接 | 叶根节点与轮盘前表面节点位移协调 | u_r=U、u_z=W、w=V，叶根转角由盘面约束 |")
    A("| 离心刚化 | 轮盘用环向/径向初应力，叶片用薄膜应力 | 刚度写为 K(Ω)=K_e+Ω²·K_g，任意转速一次线性组合 |")
    A("")
    A("关键几何事实：**叶根不是等半径圆弧**，而是沿轮毂型线从进口铺到出口的一条空间曲线，"
      f"半径由 {_f(geo['hub_inlet_radius'], 1)} mm 连续变化到 {_f(geo['hub_outlet_radius'], 1)} mm。"
      "叶片高度同时从进口的 "
      f"{_f(geo['span_inlet'], 1)} mm "
      # 叶高方向按实际大小判定：离心叶轮多为收敛流道（进口高、出口矮），
      # 写成固定的「增长」会把收敛说成扩张，属事实性错误。
      f"{'收敛至' if geo['span_inlet'] > geo['span_outlet'] else '增长至'}出口的 "
      f"{_f(geo['span_outlet'], 1)} mm。")
    A("")
    A(f"**出口安装角 β₂ = {_f(geo.get('beta2'), 0)}°**：叶根子午弧长 {_f(geo.get('meridional_length'), 1)} mm，"
      f"展开弦长 {_f(geo.get('blade_developed_length'), 1)} mm"
      f"（放大 {_f(geo.get('dev_factor'), 2)} 倍），叶片包角 {_f(geo.get('wrap_angle'), 1)}°。"
      "叶片质量与面内刚度按展开面积计入，β₂ = 90°（径向出口）时展开面与子午投影重合。")
    A("")
    A(f"扇区角 {_f(bl['sector_angle'], 2)}°，可分辨节径 0 ~ {bl['nd_max']}。")
    A("")

    # ---------------- 2 ----------------
    A("## 2 整盘模态")
    A("")
    A("模态归属按质量参与比 α_d 判定：α_d ≥ 0.7 轮盘主导，α_d ≤ 0.3 叶片主导，其余为盘-叶耦合。")
    A("")
    A(f"**主模态（轮盘参与度最高）**：{prim['nd']} 节径第 {prim['mode']} 阶，"
      f"额定转速下 {_f(prim['f'], 1)} Hz（静止 {_f(prim['f_static'], 1)} Hz），"
      f"轮盘质量参与比 {_f(prim['alpha'], 2)}，归属「{prim['type']}」。")
    A("")
    A("| 节径 | 阶次 | 静止 / Hz | 额定 / Hz | 抬升 / % | α_d | 归属 |")
    A("|---|---|---|---|---|---|---|")
    for row in bl["rows"]:
        for m in row["modes"]:
            A(f"| {row['nd']} | {m['order']} | {_f(m['f_static'], 1)} | {_f(m['f_rated'], 1)} | "
              f"{_f(m['lift'], 2)} | {_f(m['alpha'], 2)} | {m['type']} |")
    A("")
    A("节径 0 对应整盘沿轴向的伞形（盘形）振动，节径 n 对应盘面出现 n 条节径线的弯曲形态；"
      "轮盘主导模态的频率与节径数、盘厚直接相关，是判断整盘刚度的主要依据。")
    A("")
    A("界面上的振型按**显示幅度 √α** 绘制：盘取 √α_d、叶取 √(1-α_d)。"
      "原因是盘与叶的真实最大位移相差可达一个量级（叶片局部尖峰远大于盘面），"
      "若按同一比例归一化，弱的一方在图上完全不可见；若各自拉满又会误导。"
      "按 √α 分配后，图上的相对起伏与能量占比一致，α 数值仍以本表为准。")
    A("")

    # ---------------- 3 ----------------
    A("## 3 共振与安全裕度")
    A("")
    A("激励阶次由**低阶 1/2/3**（不平衡、不对中等固定来源）与**上下游静子叶片数**"
      "（按实际设计值给出，不做经验估算）构成；每个激励阶次 EO 的激励频率为 EO·N/60，"
      "其周向波数经叶片数差拍混叠到有效节径后与模态频率相交判定共振。")
    A("")
    res = r.get("resonance") or []
    if res:
        A("| 节径 | 阶次 | EO | 共振转速 / r/min | 相对额定 | 频率 / Hz | α_d |")
        A("|---|---|---|---|---|---|---|")
        for d in res[:12]:
            A(f"| {d['nd']} | {d['mode']} | {d['eo']} | {_f(d['rpm'], 0)} | "
              f"{_f(d['ratio']*100, 1)} % | {_f(d['freq'], 1)} | {_f(d['alpha'], 2)} |")
        if len(res) > 12:
            A(f"| … | 共 {len(res)} 个交点 | | | | | |")
    else:
        A("在工作转速范围内未检出共振交点。")
    A("")
    if fsm["worst"] is not None:
        A(f"额定转速下最小频率分离裕度 **{_f(fsm['worst'], 2)} %**"
          f"（阈值 {_f(fsm['limit'], 1)} %），不满足项 {fsm['n_danger']} 个。")
        A("")
        A("| 节径 | 阶次 | EO | f_n / Hz | f_激励 / Hz | 裕度 / % | 判定 |")
        A("|---|---|---|---|---|---|---|")
        for d in fsm["rows"][:8]:
            A(f"| {d['nd']} | {d['mode']} | {d['eo']} | {_f(d['f'], 1)} | {_f(d['f_exc'], 1)} | "
              f"{_f(d['fsm'], 2)} | {'通过' if d['pass'] else '不足'} |")
    A("")

    # ---------------- 4 ----------------
    A("## 4 单叶片梁模型参考解")
    A("")
    A("为与《开发总结报告》的基准值对照，同时保留单叶片等截面悬臂梁模型：")
    A("")
    ref = r.get("blade_ref") or {}
    if ref.get("rows"):
        A("| 阶次 | 静止 / Hz | 额定 / Hz | 抬升 / % | 振型 |")
        A("|---|---|---|---|---|")
        for m in ref["rows"]:
            A(f"| {m['order']} | {_f(m['f_static'], 2)} | {_f(m['f_rated'], 2)} | "
              f"{_f(m['lift'], 2)} | {m['type']} |")
        A("")
        A(f"叶根离心拉力 {_f(ref['force_kN'], 2)} kN，叶根拉应力 {_f(ref['stress_MPa'], 1)} MPa。")
        A("")
    A("该模型把叶片简化为沿叶高的一维梁、叶根置于单一半径，无法反映整盘节径模态与"
      "叶根半径沿型线变化，故仅作量级对照，**不作为主结论**。")
    A("")

    # ---------------- 5 ----------------
    A("## 5 结果验证")
    A("")
    A("| 层级 | 结论 | 说明 |")
    A("|---|---|---|")
    for it in ver["verdict"]["items"]:
        mark = "通过" if it["pass"] is True else ("未完成" if it["pass"] is None else "未通过")
        A(f"| {it['layer']} | {mark} | {it['detail']} |")
    A("")
    unit = ver["unit"]
    A(f"轮盘单元校核采用{unit['case']}，解析基准 {_f(unit['exact_f1'], 0)} Hz，"
      f"有限元网格收敛值偏差 {_f(unit['max_dev'], 2)} %。")
    A("")

    # ---------------- 6 ----------------
    A("## 6 适用边界")
    A("")
    A("- 叶片按展开面内的板建模（出口安装角 β₂ 决定展开弦长与包角），"
      "但三维扭掠、弦向厚度分布仍未逐点描述；β₂ 缺省 90° 时退化为子午投影")
    A("- 叶型中线按等角叶型近似（β 沿程取出口值），未区分进口安装角 β₁ 沿叶高的变化；"
      "强后弯（β₂ < 20°）时该近似误差放大")
    A("- 叶根与轮盘按位移协调连接，未计入榫接/焊接接触刚度与摩擦阻尼")
    A("- 轮盘为轴对称体，未计入材料/几何失谐（mistuning）引起的模态分裂与局部化")
    A("- 气动阻尼按经验取值，未做气弹稳定性（颤振）分析")
    A("- 子午型线若为缺省推算值，整盘几何须以图纸型线替换后复核")
    A("")

    # ---------------- 7 ----------------
    A("## 7 输入清单")
    A("")
    A("| 字段 | 数值 | 单位 | 来源 | 置信度 |")
    A("|---|---|---|---|---|")
    for c in r["checklist"]:
        A(f"| {c['label']} | {c['value']:.6g} | {c['unit']} | {c['source']} | {c['confidence']} |")
    A("")

    issues = [i for i in r.get("issues", []) if i["level"] != "info"]
    if issues:
        A("## 8 校验提示")
        A("")
        for i in issues:
            tag = {"error": "阻断", "warn": "提示"}.get(i["level"], i["level"])
            A(f"- **[{tag}] {i['rule']}** {i['field']}：{i['message']}")
        A("")
    return "\n".join(L)
