"""通用 Word 卡片：套用 `assets/文档模板.docx` 的样式卡片生成 .docx。

**本模块不含任何专业结论**——标题、正文、公式、表格、插图都由调用方传入，
这样强度与振动两个技能可以共用同一套排版规则（608word 四条保真线）：

  1. 样式   —— 每段只套模板样式，零直接格式（表格段落 jc=center 属白名单）
  2. 公式   —— 走 Word 原生 <m:oMath>（MathML → MML2OMML.XSL）；本机无 Office
              时自动降级为文本，其余内容照常生成
  3. 表格   —— 题注可交叉引用（caption + SEQ 域 + _Ref 书签），外框与表头下边
              1.5 磅、内部 0.5 磅，文字水平+垂直居中，跨页表头自动重复
  4. 部件   —— 从模板 Document() 构建，header/sectPr/customXml 原样保留

依赖 python-docx（必需）；lxml + Office 的 MML2OMML.XSL（仅公式需要）。
"""
from __future__ import annotations

import os
import re
import sys

from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import parse_xml
from docx.oxml.ns import qn
from docx.shared import Inches

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

#: 默认模板（与本包同级：scripts/fe_core -> ../../assets/文档模板.docx）
DEFAULT_TEMPLATE = os.path.join(
    os.path.dirname(SCRIPTS), "assets", "文档模板.docx")

OMML_OK = True
try:
    from omml_lib import to_omml_xml, var_mathml, _find_xsl  # noqa: F401
    _find_xsl()    # 只导入模块不算数：本机没装 Office 时 XSL 缺失，公式会降级
except Exception:          # 缺 lxml 或本机无 Office 的 XSL → 公式降级为文本
    OMML_OK = False

NS_W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'

# ---- 模板样式（原始 w:name，取自 文档模板.docx 样式卡片）----
S_TITLE = "Title"
S_H1 = "heading 1"
S_H2 = "heading 2"
S_BODY = "正文文"
S_FORMULA = "公式"
S_TABLE = "表格"
S_CAPTION = "caption"
S_TABLE_GRID = "Table Grid"
S_BULLET = "列项"
S_FIG = "图片格式"

# 版心宽（模板 sectPr：11906 - 1418 - 1134 = 9354 twips = 6.5 英寸）
PAGE_W = 6.5


def _register_styles(doc) -> dict:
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


class Card:
    """Word 文档构建器。用法：

        c = Card(title="涡轮叶盘强度分析报告")
        c.h1("1 概述"); c.body("……"); c.table(headers, rows, caption="计算工况")
        c.save("报告.docx")
    """

    def __init__(self, template: str = None, title: str = None):
        path = template or DEFAULT_TEMPLATE
        if os.path.exists(path):
            self.doc = Document(path)
            # 模板里可能残留示例正文，清空 body 但保留 sectPr 与页眉页脚
            self._clear_body()
            self.from_template = True
        else:
            self.doc = Document()
            self.from_template = False
        self.avail = _register_styles(self.doc)
        self._eq = 0
        self._tbl = 0
        self._fig = 0
        self._bookmark = 1
        self._bullet_num = None      # 本章「列项」列表的 numId（换章时重建）
        if title:
            self.title(title)

    # ---------- 内部 ----------
    def _clear_body(self):
        body = self.doc.element.body
        for child in list(body):
            if child.tag == qn("w:sectPr"):
                continue
            body.remove(child)

    def _st(self, name: str, fallback: str = None):
        st = self.avail.get(name)
        if st is None and fallback:
            st = self.avail.get(fallback)
        return st

    def _para(self, text: str, style: str, fallback: str = None):
        st = self._st(style, fallback)
        p = self.doc.add_paragraph(style=st) if st is not None else self.doc.add_paragraph()
        if text:
            self._runs(p, text)
        return p

    def _runs(self, p, text: str):
        """正文文本；`$V:base|sub$` 转行内公式（缺 OMML 时降级为 base_sub）。

        同时消化 markdown 强调：`**粗体**` 走真正的加粗 run（Word 里不应看到
        星号），反引号包裹的代码词（如 `*DLOAD`、`fuse`）去掉记号按正文排。
        """
        if "$" not in text:
            self._plain_runs(p, text)
            return
        for i, seg in enumerate(text.split("$")):
            if not seg:
                continue
            if i % 2 and seg.startswith("V:"):
                self._inline(p, seg[2:])
            else:
                self._plain_runs(p, seg)

    def _plain_runs(self, p, text: str):
        """把 **粗体** / `代码` 记号转换成 run；其余原样。"""
        for seg in re.split(r"(\*\*.+?\*\*|`.+?`)", text):
            if not seg:
                continue
            if seg.startswith("**") and seg.endswith("**") and len(seg) > 4:
                r = p.add_run(seg[2:-2])
                r.bold = True
            elif seg.startswith("`") and seg.endswith("`") and len(seg) > 2:
                p.add_run(seg[1:-1])
            else:
                p.add_run(seg)

    def _inline(self, p, spec: str):
        if OMML_OK:
            try:
                p._p.append(parse_xml(to_omml_xml(var_mathml(spec))))
                return
            except Exception:
                pass
        base, _, sub = spec.partition("|")
        p.add_run(base if not sub else "%s_%s" % (base, sub))

    # ---------- 编号 ----------
    @staticmethod
    def _set_numbering(p, num_id: int, ilvl: int = 0):
        """段落级 numPr：`num_id=0` 表示"本条不编号"，可压掉样式自带的自动编号。"""
        numPr = p._p.get_or_add_pPr().get_or_add_numPr()
        numPr.get_or_add_ilvl().val = ilvl
        numPr.get_or_add_numId().val = num_id

    def _new_bullet_num(self):
        """新建 `<w:num>`：复用「列项」的 abstractNum，但 level0 从 a) 重新起编。

        模板里「列项」样式自带 `numId=4`（lowerLetter `%1)`），全篇共用一个列表，
        直接套样式会从 a) 一路排到 ab)。这里给每章一个独立的 `<w:num>`，
        用 `lvlOverride/startOverride=1` 把字母表重新拉回起点。
        """
        try:
            numbering = self.doc.part.numbering_part.element
        except Exception:
            return None
        abstract_id = "4"
        style = self.avail.get(S_BULLET)
        style_num = None
        if style is not None:
            ppr = style.element.find(qn("w:pPr"))
            numpr = None if ppr is None else ppr.find(qn("w:numPr"))
            if numpr is not None:
                el = numpr.find(qn("w:numId"))
                if el is not None:
                    style_num = el.get(qn("w:val"))
        for n in numbering.findall(qn("w:num")):
            if n.get(qn("w:numId")) == style_num:
                a = n.find(qn("w:abstractNumId"))
                if a is not None:
                    abstract_id = a.get(qn("w:val"))
                break
        used = []
        for n in numbering.findall(qn("w:num")):
            try:
                used.append(int(n.get(qn("w:numId"))))
            except (TypeError, ValueError):
                pass
        new_id = max(used + [0]) + 1
        numbering.append(parse_xml(
            '<w:num xmlns:w="%s" w:numId="%d">'
            '<w:abstractNumId w:val="%s"/>'
            '<w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride>'
            '</w:num>' % (NS_W, new_id, abstract_id)))
        return new_id

    # ---------- 基础块 ----------
    def title(self, text: str):
        return self._para(text, S_TITLE, "Normal")

    def subtitle(self, text: str):
        """副标题/版本行：用居中样式，不占用标题自动编号。"""
        p = self._para(text, "样式 居中", S_BODY)
        return p

    def h1(self, text: str):
        """一级标题：模板 Heading 1 自带 numPr（numId=2，decimal `%1`），会与正文
        手写的章号"1 对象…"叠成"2 1 对象…"；这里用段落级 `numId=0` 关掉自动编号，
        编号只由调用方给的标题文本决定（与 markdown 一致）。"""
        p = self._para(text, S_H1, "normal")
        self._set_numbering(p, 0)
        self._bullet_num = None          # 换章 → 列表字母重新从 a) 起编
        return p

    def h2(self, text: str):
        """二级标题：同理关掉模板 Heading 2 的 `%1.%2` 自动编号。"""
        p = self._para(text, S_H2, "normal")
        self._set_numbering(p, 0, 1)
        return p

    def body(self, text: str):
        """正文段：显式左对齐。模板 Normal 是两端对齐（jc=both），遇到
        `C:\\…\\turbine_blisk.step` 这类不可断的长路径会把整行字距拉开。"""
        p = self._para(text, S_BODY, "Normal")
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        return p

    def bullet(self, text: str):
        p = self._para(text if self.avail.get(S_BULLET) else "· " + text,
                       S_BULLET, S_BODY)
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        if self.avail.get(S_BULLET):
            if self._bullet_num is None:
                self._bullet_num = self._new_bullet_num()
            if self._bullet_num:
                self._set_numbering(p, self._bullet_num)
        return p

    def page_break(self):
        from docx.enum.text import WD_BREAK
        self.doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    def callout(self, label: str, text: str):
        """结论/警示框：1 行 1 列表格 + 题注样式文字，避免直接格式。"""
        t = self.doc.add_table(rows=1, cols=1)
        t.style = S_TABLE_GRID
        cell = t.cell(0, 0)
        cell.text = ""
        p = cell.paragraphs[0]
        st = self._st(S_BODY, "Normal")
        if st is not None:
            p.style = st
        p.add_run(label + "：").bold = True
        self._runs(p, text)
        p.paragraph_format.first_line_indent = 0     # 表格里不需要正文首行缩进
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        return t

    # ---------- 公式 ----------
    def formula(self, mathml: str, text_fallback: str = None):
        """显示公式（居中 + 右编号）。mathml=None 时只用文本。"""
        self._eq += 1
        p = self._para("", S_FORMULA, S_BODY)
        if mathml and OMML_OK:
            try:
                p.add_run("\t")
                p._p.append(parse_xml(to_omml_xml(mathml)))
                p.add_run("\t(%d)" % self._eq)
                return p
            except Exception:
                pass
        p.add_run("\t%s\t(%d)" % (text_fallback or "", self._eq))
        return p

    # ---------- 表格 ----------
    def table(self, headers, rows, caption: str = None, col_ratio=None,
              size=None):
        if caption:
            self.caption(caption)

        ncol = len(headers)
        nrow = len(rows) + 1
        t = self.doc.add_table(rows=nrow, cols=ncol)
        t.style = S_TABLE_GRID
        if col_ratio:
            total = float(sum(col_ratio))
            widths = [Inches(PAGE_W * r / total) for r in col_ratio]
        else:
            widths = [Inches(PAGE_W / ncol)] * ncol
        t.autofit = False
        for i, w in enumerate(widths):
            t.columns[i].width = w

        for j, h in enumerate(headers):
            self._cell(t.cell(0, j), str(h))
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                self._cell(t.cell(i + 1, j), "" if v is None else str(v))

        # 框线分级：外框 + 表头下边 1.5 磅（sz=12），内部沿用 Table Grid 0.5 磅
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

        # 跨页表头重复；单行不许拆到两页（子元素序：cantSplit 在 tblHeader 前）
        for i, row in enumerate(t.rows):
            trPr = row._tr.get_or_add_trPr()
            trPr.append(parse_xml('<w:cantSplit xmlns:w="%s"/>' % NS_W))
            if i == 0:
                trPr.append(parse_xml('<w:tblHeader xmlns:w="%s"/>' % NS_W))
        return t

    def _cell(self, cell, text: str):
        cell.text = ""
        p = cell.paragraphs[0]
        st = self._st(S_TABLE, "Normal")
        if st is not None:
            p.style = st
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if text:
            self._plain_runs(p, text)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER

    @staticmethod
    def _apply_frame(cell, edges):
        """指定边的边框改为 1.5 磅（sz=12），子元素顺序按 schema 排。"""
        tcPr = cell._tc.get_or_add_tcPr()
        old = tcPr.find(qn("w:tcBorders"))
        if old is not None:
            tcPr.remove(old)
        order = {"top": 0, "start": 1, "left": 2, "bottom": 3, "end": 4, "right": 5}
        frag = "".join('<w:%s w:val="single" w:sz="12" w:space="0" w:color="auto"/>' % e
                       for e in sorted(set(edges), key=lambda e: order[e]))
        tcPr.append(parse_xml('<w:tcBorders xmlns:w="%s">%s</w:tcBorders>' % (NS_W, frag)))

    # ---------- 题注 ----------
    def caption(self, text: str, kind: str = "表", keep_next=None):
        """题注：caption 样式 + SEQ 域 + _Ref 书签（可被 Word 交叉引用）。

        表题紧跟表格，保持 keepNext；图题的 keepNext 必须关掉，否则
        「图-题-下一图-下一题-正文」会连成一条不可分链，整块被推到下一页。
        """
        if kind == "表":
            self._tbl += 1
            n = self._tbl
        else:
            self._fig += 1
            n = self._fig
        bid = self._bookmark
        self._bookmark += 1
        p = self._para("", S_CAPTION, S_BODY)
        p.paragraph_format.keep_together = True
        if keep_next is not None:
            p.paragraph_format.keep_with_next = keep_next
        p.add_run("%s " % kind)
        p._p.append(parse_xml(
            '<w:bookmarkStart xmlns:w="%s" w:id="%d" w:name="_Ref%09d"/>'
            % (NS_W, bid, bid)))
        for r in parse_xml(
                '<w:root xmlns:w="%s">'
                '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
                '<w:r><w:instrText xml:space="preserve"> SEQ %s \\* ARABIC '
                '</w:instrText></w:r>'
                '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
                '<w:r><w:t>%d</w:t></w:r>'
                '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
                '</w:root>' % (NS_W, kind, n)):
            p._p.append(r)
        p._p.append(parse_xml(
            '<w:bookmarkEnd xmlns:w="%s" w:id="%d"/>' % (NS_W, bid)))
        p.add_run("\u3000" + text)          # 图/表号与题名之间用全角空格（与 md 一致）
        return n, bid

    # ---------- 插图 ----------
    def figure(self, image_path: str, caption: str, width_in: float = PAGE_W):
        """插图 + 图下题注，返回 (序号, 书签id)。

        段落套模板「图片格式」样式（自带居中、无首行缩进、固定行距），
        只保留 keep_with_next 这一个直接属性（防图与图题跨页分离）。
        """
        st = self.doc.styles[S_FIG] if S_FIG in [s.name for s in self.doc.styles] else None
        p = self.doc.add_paragraph()
        if st is not None:
            p.style = st
        else:                                  # 模板缺该样式时退回显式设置
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.first_line_indent = 0
            p.paragraph_format.space_before = 0
            p.paragraph_format.space_after = 0
        p.paragraph_format.keep_with_next = True
        p.paragraph_format.line_spacing = 1.0      # 样式是 1.5 倍行距，会把图上下撑出空白
        p.add_run().add_picture(image_path, width=Inches(width_in))
        n, bid = (self.caption(caption, kind="图", keep_next=False)
                  if caption else (self._fig, None))
        return n, bid

    def refer_many(self, before: str, items, after: str = ""):
        """正文交叉引用（可一次引用多个）：REF 域指向图题书签，Word 可自动更新。

        `items` 为 [(序号, 书签id), ...]；书签缺失时退化为纯文本序号。
        """
        p = self._para("", S_BODY, "Normal")
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        p.add_run(before)
        for i, (n, bid) in enumerate(items):
            if i:
                p.add_run("、")
            if bid is not None:
                p._p.append(parse_xml(
                    '<w:fldSimple xmlns:w="%s" w:instr=" REF _Ref%09d \\h ">'
                    '<w:r><w:t>%d</w:t></w:r></w:fldSimple>' % (NS_W, bid, n)))
            else:
                p.add_run(str(n))
        p.add_run(after)
        return p

    def refer(self, before: str, n: int, bid, after: str = ""):
        """正文交叉引用：REF 域指向图题书签，Word 增删图后可自动更新。"""
        return self.refer_many(before, [(n, bid)], after)

    # ---------- 输出 ----------
    def save(self, path: str, title: str = None):
        if title:
            self.doc.core_properties.title = title
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        if self._fig:
            # 正文图片 id 必须避开页眉/页脚已占用的 docPr id，否则 Word 报文件损坏
            try:
                from .fix_drawing_ids import fix_image_ids
                fix_image_ids(self.doc)
            except Exception:
                pass
        self.doc.save(path)
        return path


def make_card(template: str = None, title: str = None) -> Card:
    """便捷入口（供两个上层技能调用）。"""
    return Card(template=template, title=title)
