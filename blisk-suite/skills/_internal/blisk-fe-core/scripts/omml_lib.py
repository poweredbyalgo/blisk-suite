# -*- coding: utf-8 -*-
"""
MathML -> OMML 转换器。

走 Office 自带的官方样式表 MML2OMML.XSL（Office14 安装目录），
产出的 <m:oMath> 即 Word 原生公式对象，与公式编辑器 / MathType 同源。

依赖：lxml（本机系统 Python 已具备）。
"""
import os
import re

from lxml import etree

# Office 自带的 MathML -> OMML 官方转换表
XSL_CANDIDATES = [
    r'C:\Program Files\Microsoft Office\Office14\MML2OMML.XSL',
    r'C:\Program Files (x86)\Microsoft Office\Office14\MML2OMML.XSL',
    r'C:\Program Files\Microsoft Office\root\Office16\MML2OMML.XSL',
    r'C:\Program Files (x86)\Microsoft Office\root\Office16\MML2OMML.XSL',
]

NS_MATHML = 'http://www.w3.org/1998/Math/MathML'
NS_W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
NS_M = 'http://schemas.openxmlformats.org/officeDocument/2006/math'

# Word 的数学字体。OMML 里若不带 rPr，渲染字体取决于文档默认样式，
# 中文模板的默认字体是宋体 —— 宋体没有真正的数学字形（拉伸括号、
# 变体根号、斜体变量），排版效果会退化成"把字排在一起"。
MATH_FONT = 'Cambria Math'

_XSLT = None


def _find_xsl():
    for p in XSL_CANDIDATES:
        if os.path.exists(p):
            return p
    raise RuntimeError('未找到 MML2OMML.XSL，无法做 MathML -> OMML 转换')


def _xslt():
    global _XSLT
    if _XSLT is None:
        _XSLT = etree.XSLT(etree.parse(_find_xsl()))
    return _XSLT


_RPR = ('<w:rPr><w:rFonts w:ascii="%s" w:hAnsi="%s" w:cs="%s"/></w:rPr>'
        % (MATH_FONT, MATH_FONT, MATH_FONT))


def wrap(body):
    """把 MathML 片段包成完整的 <math> 元素。"""
    if body.lstrip().startswith('<math'):
        return body
    return '<math xmlns="%s">%s</math>' % (NS_MATHML, body)


def to_omml_xml(body):
    """MathML 片段 -> <m:oMath> XML 字符串（可直接交给 python-docx 的 parse_xml）。

    做了两件 XSL 不管的事：
    1. 把输出里的 mml 命名空间声明换成 w（后面要塞 w:rPr）；
    2. 给每个 <m:r> 注入 Cambria Math 字体，避免中文模板默认字体
       把公式渲染成宋体。
    """
    src = etree.fromstring(wrap(body).encode('utf-8'))
    out = etree.tostring(_xslt()(src), encoding='unicode')
    if '<m:oMath' not in out:
        raise RuntimeError('转换失败，未产出 oMath：%s' % out[:200])
    # mml 命名空间在 OMML 里没有用处，替换成 w
    out = out.replace('xmlns:mml="%s"' % NS_MATHML, 'xmlns:w="%s"' % NS_W)

    # 注入 Cambria Math。
    # 注意 CT_R 的子元素顺序被 schema 钉死为 m:rPr -> w:rPr -> m:t，
    # 所以带 m:rPr 的 run 必须把 w:rPr 插到 m:rPr 之后，否则是非法 OMML。
    def _inject(m):
        return '<m:r>' + (m.group(1) or '') + _RPR

    out, n = re.subn(r'<m:r>(<m:rPr>.*?</m:rPr>)?', _inject, out)
    if n == 0:
        raise RuntimeError('转换结果里没有 m:r 节点：%s' % out[:200])

    # 顺序自检：不允许出现 w:rPr 排在 m:rPr 之前
    bad = re.search(r'<m:r><w:rPr>.*?</w:rPr><m:rPr>', out)
    if bad:
        raise RuntimeError('rPr 顺序非法：%s' % bad.group(0)[:200])

    # nary 自检：∑ / ∫ 的「被求项」必须落在 <m:e> 里。
    # MathML 侧若不把被求项显式包成 <mrow>，XSL 会产出空的 <m:e/>，
    # 被求项被甩到 nary 外面 —— Word 渲染时运算符后面就会多出一段空白。
    for _m in re.finditer(r'<m:nary>.*?</m:nary>', out, re.S):
        if '<m:e/>' in _m.group(0):
            raise RuntimeError(
                'nary 的 m:e 为空（被求项没有包一层 <mrow>）：%s' % _m.group(0)[:200])

    # 统一 n 元运算符（∑ / ∫）的渲染大小。
    # XSL 默认产出 <m:grow m:val="1"/>，语义是「运算符随被求项的高度一起拉伸」。
    # 后果：被求项高的 ∑（如 x_i^m·ln(x_i)）被拉大，被求项矮的 ∑（如 x_i^m）
    # 维持原尺寸 —— 同一份文档里同款符号高矮不一。置 0 全部锁在同一基准字号。
    out = out.replace('<m:grow m:val="1"/>', '<m:grow m:val="0"/>')

    return out


def sanity_check(body):
    """返回 (ok, detail)，用于生成前的快速自检。"""
    try:
        xml = to_omml_xml(body)
    except Exception as e:
        return False, repr(e)
    if 'ns0:' in xml or 'ns1:' in xml:
        return False, '输出里出现了未声明的 ns 前缀：%s' % xml[:160]
    return True, xml


# ----------------------------------------------------------------------
# 正文变量的行内公式化
# ----------------------------------------------------------------------
# 正文「式中 / 其中」说明段里的变量，如果留作纯文本，会出现两个问题：
#   1) 带下标的（K_σ、t_j）下划线是普通字符，下标不会缩小；
#   2) 字体是宋体正体，而公式里是 Cambria Math 数学斜体 —— 同名字符两种样子。
# 把变量换成行内公式对象后，下标缩放、字体、斜体全部由 Word 数学引擎接管，
# 与显示式公式天然一致。

_VAR_NUM = re.compile(r'^\d+(\.\d+)?$')


def var_mathml(spec):
    """变量规格 -> MathML 片段。

    spec 形如 "K"、"t|j"、"K|σ"、"f|0"，用 | 分隔主符号与下标。
      - 单字符主符号   -> <mi>，Word 渲染为数学斜体变量
      - 多字符主符号   -> <mi>，XSL 按数学惯例转成正体（缩写 / 函数名，如 se、ND）
      - 全数字下标 / 主符号 -> <mn>，避免数字被当成标识符排成斜体
    """
    if '|' in spec:
        base, sub = spec.split('|', 1)
    else:
        base, sub = spec, None

    def _tok(s):
        s = s.strip()
        tag = 'mn' if _VAR_NUM.match(s) else 'mi'
        return '<%s>%s</%s>' % (tag, s, tag)

    if sub is None:
        return _tok(base)
    return '<msub>%s%s</msub>' % (_tok(base), _tok(sub))
