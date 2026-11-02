# -*- coding: utf-8 -*-
"""
修正正文图片的 DrawingElementId，避开页眉/页脚已占用的 id。

背景（本机实测结论）：
    python-docx 的 DocumentPart.next_id 用 `//@id` 扫描，范围只有 w:document，
    看不见 header1.xml / footer*.xml 里的 <wp:docPr id="N"/>。
    本项目的 PLM 受控页眉自带两个图形，占用了 id=3、id=4。
    正文图片从 1 开始递增编号，于是第 3、4 张图与页眉撞号 ——
    Word 打开时报「文件可能已经损坏」，而部分预览器（Tencent Docs）不报。

实测证据（3 张图对照组，其余完全一致）：
    docPr id = 1,2,3 -> FAIL      docPr id = 5,6,7 -> OK
    docPr id = 1,2,4 -> FAIL      docPr id = 11,12,13 -> OK
    docPr id = 3,4   -> FAIL      docPr id = 1,2 -> OK
"""
from docx.opc.constants import RELATIONSHIP_TYPE as RT

NS_WP = 'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing'
_DOCPR = '{%s}docPr' % NS_WP


def collect_external_ids(doc):
    """收集正文之外（页眉 / 页脚）已占用的 DrawingElementId。

    只遍历文档已有的关系目标，不去访问 section.header 之类的惰性对象，
    避免 python-docx 顺手新建一个空的页眉 part。
    """
    used = set()
    for rel in doc.part.rels.values():
        if rel.reltype not in (RT.HEADER, RT.FOOTER):
            continue
        try:
            root = rel.target_part.element
        except Exception:
            continue
        for e in root.iter():
            t = e.tag
            if t.endswith('}docPr') or t.endswith('}cNvPr'):
                v = e.get('id')
                if v and v.isdigit():
                    used.add(int(v))
    return used


def fix_image_ids(doc):
    """把正文所有 wp:docPr/@id 重新编号到未占用的区间。返回改动数量。"""
    used = collect_external_ids(doc)
    nxt = 1
    n = 0
    for e in doc.element.body.iter():
        if e.tag == _DOCPR:
            while nxt in used:
                nxt += 1
            e.set('id', str(nxt))
            used.add(nxt)
            nxt += 1
            n += 1
    return n
