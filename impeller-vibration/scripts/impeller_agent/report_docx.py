"""Word 报告生成器（套模板样式卡片 + OMML 公式）。

从整盘分析结果构建 .docx，遵循 608word 的四条保真线：
  1. 样式    —— 每段只套模板样式，零直接格式（表格段落 jc=center 属白名单）
  2. 公式    —— 走 Word 原生 <m:oMath>（MathML -> MML2OMML.XSL），正文变量行内公式化
  3. 表格    —— 题注可交叉引用（caption + SEQ 域 + _Ref 书签）、框线分级、文字居中
  4. 部件    —— 从模板 Document() 构建，header/sectPr/customXml 原样保留

依赖：python-docx + lxml（OMML 转换另需本机 Office 的 MML2OMML.XSL）。
内网无 Office / 缺 lxml 时，公式自动降级为文本，其余内容照常生成。

与 build_markdown() 逐节对应，内容一致，仅排版升级为 Word。
"""
from __future__ import annotations

import os
import sys

from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import parse_xml
from docx.oxml.ns import qn
from docx.shared import Inches

# ---- 复用 608word 的 OMML 转换器（scripts/ 平级）----
HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

OMML_OK = True
try:
    from omml_lib import to_omml_xml, var_mathml  # noqa: F401
except Exception:  # 缺 lxml 或 MML2OMML.XSL 时降级
    OMML_OK = False

NS_W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'

# ---- 模板样式（原始 w:name，来自 文档模板.docx 样式卡片）----
S_TITLE = "Title"          # 报告主标题（居中，不编号）
S_H1 = "heading 1"         # 章标题（自动编号 %1）
S_H2 = "heading 2"         # 节标题（自动编号 %1.%2）
S_BODY = "正文文"           # 正文（首行缩进 2 字符）
S_FORMULA = "公式"          # 显示公式（居中 + 右对齐点线制表位）
S_TABLE = "表格"            # 表格单元格文字（水平居中）
S_CAPTION = "caption"       # 表题（SEQ 域 + 书签，可交叉引用）
S_TABLE_GRID = "Table Grid"  # 表格边框样式（0.5 磅全线）

# 版心宽（模板 sectPr：11906 - 1418 - 1134 = 9354 twips = 6.5 英寸）
PAGE_W = 6.5

# ---- 显示公式（MathML 片段 -> OMML）与文本降级 ----
# 编号按排版顺序 1..N 分配；文本降级用 ASCII 减号（宋体缺 U+2212 字形）。
FML_DISPLAY = [
    # 式 1：离心刚化
    ("<mrow><mi>K</mi><mo>(</mo><mi>Ω</mi><mo>)</mo><mo>=</mo>"
     "<msub><mi>K</mi><mi>e</mi></msub><mo>+</mo><msup><mi>Ω</mi><mn>2</mn></msup>"
     "<mo>·</mo><msub><mi>K</mi><mi>g</mi></msub></mrow>",
     "K(Ω) = K_e + Ω²·K_g"),
    # 式 2：坎贝尔共振判据
    ("<mrow><msub><mi>f</mi><mi>n</mi></msub><mo>=</mo>"
     "<mfrac><mrow><mi>EO</mi><mo>·</mo><mi>N</mi></mrow><mn>60</mn></mfrac></mrow>",
     "f_n = EO·N / 60"),
    # 式 3：频率分离裕度
    ("<mrow><mi>η</mi><mo>=</mo><mfrac><mrow><mo>|</mo><msub><mi>f</mi><mi>n</mi></msub>"
     "<mo>−</mo><msub><mi>f</mi><mi>exc</mi></msub><mo>|</mo></mrow>"
     "<msub><mi>f</mi><mi>n</mi></msub></mfrac><mo>×</mo><mn>100</mn><mo>%</mo></mrow>",
     "η = |f_n - f_exc| / f_n × 100%"),
]


def _f(x, n=1):
    """数字格式化，None/字符串安全。"""
    if x is None:
        return "—"
    if isinstance(x, str):
        return x
    if isinstance(x, bool):
        return str(x)
    return f"{x:.{n}f}"


def _g(x):
    """checklist 数值：数字用 6 位有效数字，其余 str。"""
    if x is None:
        return "—"
    if isinstance(x, (int, float)):
        return f"{x:.6g}"
    return str(x)


def _register_styles(doc):
    """样式双键登记：python-docx 的 BabelFish 会映射内置名，必须同时用原始 w:name。"""
    avail = {}
    for st in doc.styles:
        try:
            avail[st.name] = st
        except Exception:
            pass
        nm = st.element.find(qn("w:name"))
        if nm is not None and nm.get(qn("w:val")):
            avail.setdefault(nm.get(qn("w:val")), st)
    return avail


class _Builder:
    def __init__(self, doc, avail):
        self.doc = doc
        self.avail = avail
        self._eq = 0          # 显示公式编号
        self._tbl = 0         # 表格题注编号（SEQ 缓存结果）
        self._fig = 0         # 图片题注编号（SEQ 缓存结果）
        self._bookmark = 1    # 书签 id

    # ---------- 基础段落 ----------
    def title(self, text):
        return self.doc.add_paragraph(text, style=self.avail[S_TITLE])

    def h1(self, text):
        return self.doc.add_paragraph(text, style=self.avail[S_H1])

    def h2(self, text):
        return self.doc.add_paragraph(text, style=self.avail[S_H2])

    def body(self, text):
        """正文段落；$V:base|sub$ 转行内公式，$KEY$ 暂不启用（无预定义键）。"""
        p = self.doc.add_paragraph(style=self.avail[S_BODY])
        if "$" not in text:
            p.add_run(text)
            return p
        for i, seg in enumerate(text.split("$")):
            if not seg:
                continue
            if i % 2 and seg.startswith("V:"):
                self._append_inline(p, seg[2:])
            else:
                p.add_run(seg)
        return p

    def _append_inline(self, p, spec):
        if OMML_OK:
            try:
                p._p.append(parse_xml(to_omml_xml(var_mathml(spec))))
                return
            except Exception:
                pass
        # 降级：base_sub
        base, _, sub = spec.partition("|")
        p.add_run(base if not sub else f"{base}_{sub}")

    # ---------- 显示公式 ----------
    def formula(self, mathml, text_fallback):
        self._eq += 1
        p = self.doc.add_paragraph(style=self.avail[S_FORMULA])
        if OMML_OK:
            try:
                p.add_run("\t")
                p._p.append(parse_xml(to_omml_xml(mathml)))
                p.add_run("\t(%d)" % self._eq)
                return p
            except Exception:
                pass
        # 降级：纯文本（制表位仍在，居中 + 右对齐式号）
        p.add_run("\t" + text_fallback + "\t(%d)" % self._eq)
        return p

    # ---------- 表格 ----------
    def table(self, headers, rows, caption=None, col_ratio=None):
        """带题注（可交叉引用）、框线分级、文字居中的表格。"""
        if caption:
            self._caption(caption)

        ncol = len(headers)
        t = self.doc.add_table(rows=len(rows) + 1, cols=ncol)
        t.style = S_TABLE_GRID

        # 列宽：均分或按比例
        if col_ratio:
            total = sum(col_ratio)
            widths = [Inches(PAGE_W * r / total) for r in col_ratio]
        else:
            widths = [Inches(PAGE_W / ncol)] * ncol
        t.autofit = False
        for i, w in enumerate(widths):
            t.columns[i].width = w

        # 表头
        for j, h in enumerate(headers):
            self._cell(t.cell(0, j), str(h))
        # 数据
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                self._cell(t.cell(i + 1, j), "" if v is None else str(v))

        # 框线分级：外框 + 表头下边 1.5 磅（sz=12），内部沿用 Table Grid 0.5 磅
        nrow = len(rows) + 1
        for i in range(nrow):
            for j in range(ncol):
                edges = []
                if i == 0:
                    edges += ["top", "bottom"]
                if i == nrow - 1:
                    edges.append("bottom")
                if j == 0:
                    edges.append("left")
                if j == ncol - 1:
                    edges.append("right")
                if edges:
                    self._apply_frame(t.cell(i, j), edges)

        # 跨页时表头重复；单行不许被拆到两页（子元素序：cantSplit 在 tblHeader 前）
        for i, row in enumerate(t.rows):
            trPr = row._tr.get_or_add_trPr()
            trPr.append(parse_xml('<w:cantSplit xmlns:w="%s"/>' % NS_W))
            if i == 0:
                trPr.append(parse_xml('<w:tblHeader xmlns:w="%s"/>' % NS_W))
        return t

    def _cell(self, cell, text):
        cell.text = ""
        p = cell.paragraphs[0]
        p.style = self.avail[S_TABLE]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.add_run(text)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER

    @staticmethod
    def _apply_frame(cell, edges):
        """覆盖指定边的边框为 1.5 磅（sz=12），子元素顺序按 schema：top,start,left,bottom,end,right。"""
        tcPr = cell._tc.get_or_add_tcPr()
        old = tcPr.find(qn("w:tcBorders"))
        if old is not None:
            tcPr.remove(old)
        order = {"top": 0, "start": 1, "left": 2, "bottom": 3, "end": 4, "right": 5}
        edges = sorted(set(edges), key=lambda e: order[e])
        frag = "".join('<w:%s w:val="single" w:sz="12" w:space="0" w:color="auto"/>' % e
                       for e in edges)
        tcPr.append(parse_xml('<w:tcBorders xmlns:w="%s">%s</w:tcBorders>' % (NS_W, frag)))

    def _caption(self, title, kind="表", keep_next=None):
        """题注：caption 样式 + SEQ 域 + _Ref 书签，可被 Word 交叉引用。

        keep_next: 模板 caption 样式自带 keepNext（表题靠它绑定下方表格）。
        图题必须显式关掉，否则「图-题-下一张图-下一题-正文」会被连成一条
        不可分链，整块被推到下一页，腾出大片空白。
        """
        if kind == "表":
            self._tbl += 1
            n = self._tbl
        else:
            self._fig += 1
            n = self._fig
        bid = self._bookmark
        self._bookmark += 1
        p = self.doc.add_paragraph(style=self.avail[S_CAPTION])
        p.paragraph_format.keep_together = True   # 题注两行不许劈到两页
        if keep_next is not None:
            p.paragraph_format.keep_with_next = keep_next
        p.add_run(kind + " ")
        # 书签只包住序号（SEQ 域），不含标题文字：正文用 REF 域引用时才只得到「1」
        p._p.append(parse_xml(
            '<w:bookmarkStart xmlns:w="%s" w:id="%d" w:name="_Ref%09d"/>' % (NS_W, bid, bid)))
        for r in parse_xml(
                '<w:root xmlns:w="%s">'
                '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
                '<w:r><w:instrText xml:space="preserve"> SEQ %s \\* ARABIC </w:instrText></w:r>'
                '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
                '<w:r><w:t>%d</w:t></w:r>'
                '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
                '</w:root>' % (NS_W, kind, n)):
            p._p.append(r)
        p._p.append(parse_xml(
            '<w:bookmarkEnd xmlns:w="%s" w:id="%d"/>' % (NS_W, bid)))
        p.add_run("  " + title)
        return n, bid

    # ---------- 插图 ----------
    def figure(self, image_path, caption, width_in=PAGE_W):
        """插入图片并在图下加图题。返回 (序号, 书签id)。

        段落套模板「图片格式」样式（自带居中 + 无首行缩进 + 固定行距），不设直接格式。
        唯一保留的直接属性是 keep_with_next —— 防「图与图题跨页分离」，样式无法表达。
        """
        try:
            st = self.doc.styles["图片格式"]
        except KeyError:
            st = None
        p = self.doc.add_paragraph()
        if st is not None:
            p.style = st
        else:                                  # 模板缺该样式时退回显式设置
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.first_line_indent = 0
            p.paragraph_format.space_before = 0
            p.paragraph_format.space_after = 0
        p.paragraph_format.keep_with_next = True
        p.add_run().add_picture(image_path, width=Inches(width_in))
        n, bid = (self._caption(caption, kind="图", keep_next=False)
                  if caption else (self._fig, None))
        return n, bid

    def refer(self, before, n, bid, after=""):
        """正文交叉引用：REF 域指向图题书签，Word 增删图后可自动更新。"""
        p = self.doc.add_paragraph(style=self.avail[S_BODY])
        p.add_run(before)
        if bid is not None:
            p._p.append(parse_xml(
                '<w:fldSimple xmlns:w="%s" w:instr=" REF _Ref%09d \\h ">'
                '<w:r><w:t>%d</w:t></w:r></w:fldSimple>' % (NS_W, bid, n)))
        else:
            p.add_run(str(n))
        p.add_run(after)
        return p


def _clear_empty_leading(doc):
    """清掉模板自带的占位空段落（仅删开头连续空段）。"""
    for p in list(doc.paragraphs):
        if p.text.strip() == "":
            p._element.getparent().remove(p._element)
        else:
            break


def build_docx(result: dict, template_path: str, out_path: str, figs: dict = None):
    """从分析结果生成 Word 报告。figs 为 {key: png 路径}，缺省则不出图。

    返回 (ok, message)。
    """
    figs = {k: v for k, v in (figs or {}).items() if v and os.path.isfile(v)}
    if not os.path.exists(template_path):
        return False, "模板不存在：%s" % template_path
    if not result.get("ok"):
        return False, "分析未完成，无法生成报告：%s" % result.get("error", "未知错误")

    doc = Document(template_path)
    avail = _register_styles(doc)
    missing = [n for n in (S_TITLE, S_H1, S_H2, S_BODY, S_FORMULA, S_TABLE, S_CAPTION)
               if n not in avail]
    if missing:
        return False, "模板样式缺失（样式卡片未生效）：%s" % missing

    _clear_empty_leading(doc)
    b = _Builder(doc, avail)

    geo = result["geometry"]
    mat = result["material"]
    bl = result["blisk"]
    prim = bl["primary"]
    fsm = result["fsm"]
    ver = result["verification"]
    res = result.get("resonance") or []
    ref = result.get("blade_ref") or {}
    checklist = result.get("checklist") or []

    # ---------------- 标题 + 摘要 ----------------
    b.title("离心叶轮整盘振动分析报告")
    b.body(f"分析对象：{geo['blade_count']} 叶片离心叶轮，"
           f"叶根半径 {_f(geo['hub_inlet_radius'], 0)} → {_f(geo['hub_outlet_radius'], 0)} mm"
           f"（沿轮毂型线变化），出口叶高 {_f(geo['span_outlet'], 0)} mm")
    b.body(f"工况：额定转速 {_f(result['rpm_rated'], 0)} r/min，材料 {mat['key']}")
    b.body(f"结论等级：{ver['verdict']['grade']} —— {ver['verdict']['verdict']}")

    dwg = result.get("drawing") or {}
    if dwg:
        meta = dwg.get("meta") or {}
        bits = [f"工程图 {dwg.get('file', '')}"]
        if meta.get("drawing_no"):
            bits.append(f"图号 {meta['drawing_no']}")
        if meta.get("scale"):
            bits.append(f"比例 {meta['scale']}")
        if meta.get("weight_kg"):
            bits.append(f"标称重量 {meta['weight_kg']} kg")
        b.body("输入来源：" + "，".join(bits)
               + "；几何参数由图纸文本层解析，各字段来源与置信度见输入清单"
                 "（「图纸推导」「经验估计」项须以三维数模复核）")

    # ---------------- 1 建模思路 ----------------
    b.h1("建模思路")
    b.body("本版以整盘叶轮为分析主体，不再把叶片当作孤立的悬臂梁。")
    b.table(
        ["构件", "模型", "说明"],
        [
            ["轮盘", "轴对称实体单元（r-z 平面四边形，3 自由度/节点）",
             "周向按 cos(nθ)/sin(nθ) 作傅里叶节径展开，n=0 即伞形（盘形）模态"],
            ["叶片", "子午面内的板单元（5 自由度/节点）",
             "法向沿周向；含平面应力块与 MITC4 弯曲块"],
            ["连接", "叶根节点与轮盘前表面节点位移协调",
             "u_r=U、u_z=W、w=V，叶根转角由盘面约束"],
            ["离心刚化", "轮盘用环向/径向初应力，叶片用薄膜应力",
             "刚度写为 K(Ω)=K_e+Ω²·K_g，任意转速一次线性组合（式 1）"],
        ],
        caption="建模方案",
        col_ratio=[1.0, 1.8, 2.4],
    )
    b.formula(FML_DISPLAY[0][0], FML_DISPLAY[0][1])
    b.body("关键几何事实：叶根不是等半径圆弧，而是沿轮毂型线从进口铺到出口的一条空间曲线，"
           f"半径由 {_f(geo['hub_inlet_radius'], 1)} mm 连续变化到 {_f(geo['hub_outlet_radius'], 1)} mm。"
           f"叶片高度同时从进口的 {_f(geo['span_inlet'], 1)} mm 增长到出口的 {_f(geo['span_outlet'], 1)} mm。")
    b.body(f"扇区角 {_f(bl['sector_angle'], 2)}°，可分辨节径 0 ~ {bl['nd_max']}。")

    # ---------------- 2 整盘模态 ----------------
    b.h1("整盘模态")
    b.body("模态归属按质量参与比 $V:α|d$ 判定：$V:α|d$ ≥ 0.7 轮盘主导，$V:α|d$ ≤ 0.3 叶片主导，"
           "其余为盘-叶耦合。")
    b.body(f"最低阶轮盘主导模态：{prim['nd']} 节径第 {prim['mode']} 阶，"
           f"额定转速下 {_f(prim['f'], 1)} Hz（静止 {_f(prim['f_static'], 1)} Hz），"
           f"轮盘质量参与比 {_f(prim['alpha'], 2)}。")
    rows = []
    for row in bl["rows"]:
        for m in row["modes"]:
            rows.append([str(row["nd"]), str(m["order"]), _f(m["f_static"], 1),
                         _f(m["f_rated"], 1), _f(m["lift"], 2), _f(m["alpha"], 2),
                         m["type"]])
    b.table(
        ["节径", "阶次", "静止 / Hz", "额定 / Hz", "抬升 / %", "α_d", "归属"],
        rows, caption="整盘模态频率（额定转速下）",
        col_ratio=[0.8, 0.8, 1.3, 1.3, 1.1, 0.9, 1.4],
    )
    b.body("节径 0 对应整盘沿轴向的伞形（盘形）振动，节径 n 对应盘面出现 n 条节径线的弯曲形态；"
           "轮盘主导模态的频率与节径数、盘厚直接相关，是判断整盘刚度的主要依据。")

    # 振型图：题注用 SEQ 图 + 书签，正文用 REF 域引用
    refs = {}
    if figs.get("shape_meridional"):
        n1, id1 = b.figure(
            figs["shape_meridional"],
            "轮盘子午剖面振型（ND %d 第 %d 阶，%.1f Hz，轮盘参与 %.0f%%）"
            % (prim["nd"], prim["mode"], prim["f"], prim["alpha"] * 100),
            width_in=4.6)
        refs["meridional"] = (n1, id1)
    if figs.get("shape_circum"):
        n2, id2 = b.figure(
            figs["shape_circum"],
            "各节径整盘振型（取各节径下轮盘参与度最高的阶次；"
            "红/蓝为盘面轴向位移正负，虚线为节径线）",
            width_in=4.9)
        refs["circum"] = (n2, id2)
    if refs.get("meridional") or refs.get("circum"):
        if refs.get("meridional"):
            n1, id1 = refs["meridional"]
            b.refer("轮盘的变形形态见图 ", n1, id1,
                    "：轴孔附近位移接近零，盘面向外缘逐渐抬起，与伞形模态一致。")
        if refs.get("circum"):
            n2, id2 = refs["circum"]
            b.refer("整盘沿周向的节径形态见图 ", n2, id2,
                    "，节径数越大，盘面被分割的瓣数越多、节径线越密。")

    # 全部阶次 × 全部节径的整盘振型图谱：每阶一张，ND 0..nd_max 全列
    _orders = sorted((k for k in figs if k.startswith("shape_order_")),
                     key=lambda s: int(s.rsplit("_", 1)[1]))
    if _orders:
        b.body("逐阶给出全部节径的整盘振型。每个子图为一个模态，标题标出节径、频率、"
               "轮盘质量参与比 α_d 与模态归属；盘面按轴向位移着色，叶片颜色取周向振型函数 "
               "cos(nθ) 在该叶片角位置的值，因此节径图案从盘面一直延续到叶片区。")
        for _k in _orders:
            _ki = int(_k.rsplit("_", 1)[1])
            b.figure(figs[_k],
                     "整盘振型 第 %d 阶（ND 0 至 ND %d 全部节径）"
                     % (_ki, int(bl["nd_max"])), width_in=5.9)

    # ---------------- 3 共振与安全裕度 ----------------
    b.h1("共振与安全裕度")
    b.body("激励阶次由低阶 1/2/3（不平衡、不对中等固定来源）与上下游静子叶片数"
           "（按实际设计值给出，不做经验估算）构成；共振判据为固有频率与激励频率相交（式 2）。")
    b.formula(FML_DISPLAY[1][0], FML_DISPLAY[1][1])
    if res:
        data = [[str(d["nd"]), str(d["mode"]), str(d["eo"]), _f(d["rpm"], 0),
                 _f(d["ratio"] * 100, 1) + " %", _f(d["freq"], 1), _f(d["alpha"], 2)]
                for d in res[:12]]
        b.table(
            ["节径", "阶次", "EO", "共振转速 / r/min", "相对额定", "频率 / Hz", "α_d"],
            data, caption="共振交点",
            col_ratio=[0.8, 0.8, 0.7, 1.6, 1.2, 1.2, 0.9],
        )
    else:
        b.body("在工作转速范围内未检出共振交点。")

    if figs.get("campbell"):
        n3, id3 = b.figure(figs["campbell"],
                           "坎贝尔图与共振交点（实线为各节径模态频率，虚线为 EO·N/60）",
                           width_in=5.9)
        b.refer("各节径模态频率随转速的变化、以及模态线与激励阶次的交点见图 ", n3, id3,
                "，红点为共振交点。")

    if fsm["worst"] is not None:
        b.body("频率分离裕度按式 3 定义：")
        b.formula(FML_DISPLAY[2][0], FML_DISPLAY[2][1])
        b.body(f"额定转速下最小频率分离裕度 {_f(fsm['worst'], 2)} %"
               f"（阈值 {_f(fsm['limit'], 1)} %），不满足项 {fsm['n_danger']} 个。")
        data = [[str(d["nd"]), str(d["mode"]), str(d["eo"]), _f(d["f"], 1), _f(d["f_exc"], 1),
                 _f(d["fsm"], 2), "通过" if d["pass"] else "不足"]
                for d in fsm["rows"][:8]]
        b.table(
            ["节径", "阶次", "EO", "f_n / Hz", "f_激励 / Hz", "裕度 / %", "判定"],
            data, caption="频率分离裕度",
            col_ratio=[0.8, 0.8, 0.7, 1.3, 1.3, 1.1, 0.8],
        )

    # ---------------- 4 单叶片梁模型参考解 ----------------
    b.h1("单叶片梁模型参考解")
    b.body("为与《开发总结报告》的基准值对照，同时保留单叶片等截面悬臂梁模型。")
    if ref.get("rows"):
        data = [[str(m["order"]), _f(m["f_static"], 2), _f(m["f_rated"], 2),
                 _f(m["lift"], 2), m["type"]] for m in ref["rows"]]
        b.table(
            ["阶次", "静止 / Hz", "额定 / Hz", "抬升 / %", "振型"],
            data, caption="单叶片梁模型参考解",
            col_ratio=[0.9, 1.4, 1.4, 1.2, 1.4],
        )
        b.body(f"叶根离心拉力 {_f(ref['force_kN'], 2)} kN，叶根拉应力 {_f(ref['stress_MPa'], 1)} MPa。")
    b.body("该模型把叶片简化为沿叶高的一维梁、叶根置于单一半径，无法反映整盘节径模态与"
           "叶根半径沿型线变化，故仅作量级对照，不作为主结论。")

    # ---------------- 5 结果验证 ----------------
    b.h1("结果验证")
    data = []
    for it in ver["verdict"]["items"]:
        mark = "通过" if it["pass"] is True else ("未完成" if it["pass"] is None else "未通过")
        data.append([it["layer"], mark, it["detail"]])
    b.table(["层级", "结论", "说明"], data, caption="三级验证结果",
            col_ratio=[1.2, 0.8, 4.0])
    unit = ver["unit"]
    b.body(f"轮盘单元校核采用{unit['case']}，解析基准 {_f(unit['exact_f1'], 0)} Hz，"
           f"有限元网格收敛值偏差 {_f(unit['max_dev'], 2)} %。")

    # ---------------- 6 适用边界 ----------------
    b.h1("适用边界")
    for line in [
        "叶片按子午面内的板建模，三维扭掠、弦向厚度分布未逐点描述；"
        "叶片质量按子午投影面积计，扭角较大时质量偏低约 cos(β) 量级",
        "叶根与轮盘按位移协调连接，未计入榫接/焊接接触刚度与摩擦阻尼",
        "轮盘为轴对称体，未计入材料/几何失谐（mistuning）引起的模态分裂与局部化",
        "气动阻尼按经验取值，未做气弹稳定性（颤振）分析",
        "子午型线若为缺省推算值，整盘几何须以图纸型线替换后复核",
    ]:
        b.body(line)

    # ---------------- 7 输入清单 ----------------
    b.h1("输入清单")
    data = [[c["label"], _g(c["value"]), c["unit"], c["source"], c["confidence"]]
            for c in checklist]
    b.table(["字段", "数值", "单位", "来源", "置信度"], data, caption="输入参数清单",
            col_ratio=[1.6, 1.2, 0.9, 1.8, 0.8])

    # ---------------- 8 校验提示 ----------------
    issues = [i for i in result.get("issues", []) if i["level"] != "info"]
    if issues:
        b.h1("校验提示")
        for i in issues:
            tag = {"error": "阻断", "warn": "提示"}.get(i["level"], i["level"])
            b.body(f"[{tag}] {i['rule']} {i['field']}：{i['message']}")

    # 图片的 wp:docPr/@id 从 1 起编，会与模板页眉已占用的图形 id 撞号，
    # Word 打开时报「文件可能已损坏」——保存前统一重编号到空档。
    if figs:
        try:
            from fix_drawing_ids import fix_image_ids
            fix_image_ids(doc)
        except Exception:
            pass

    try:
        doc.save(out_path)
    except Exception as exc:
        return False, "保存失败：%s" % exc
    return True, out_path
