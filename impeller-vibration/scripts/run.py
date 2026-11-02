#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离心叶轮振动计算 CLI 入口。

与网页版共用同一套 impeller_agent 计算内核，输入默认值 / 图纸解析 / 分析输出
完全一致。用法：

    python run.py preset                       # 输出默认参数 JSON
    python run.py parse <pdf> [--preview DIR]  # 解析工程图 PDF，输出候选参数 JSON
    python run.py analyze [--pdf PDF] [--params JSON] [--rpm N]
                          [--out FILE.md] [--json OUT.json]
    python run.py selftest                     # 跑回归自检（验证环境与数值）

analyze 的输入优先级：默认参数 < 图纸解析结果 < --params 覆盖 < --rpm 覆盖。
输出报告由 build_markdown 生成，与网页版「导出报告」逐字一致。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    import numpy  # noqa: F401
except ImportError:
    print("错误：缺少 numpy。请先安装：pip install numpy==1.24.4", file=sys.stderr)
    sys.exit(2)


def _load_agent():
    from impeller_agent.agent import analyze, preset_example
    from impeller_agent.report import build_markdown
    return analyze, preset_example, build_markdown


def _load_drawing():
    try:
        from impeller_agent.drawing import parse_pdf, to_payload
    except ImportError as exc:
        print("错误：缺少 PyMuPDF（图纸解析必需）。"
              "请先安装：pip install pymupdf==1.24.11\n原始错误：%s" % exc,
              file=sys.stderr)
        sys.exit(2)
    return parse_pdf, to_payload


def _dump(obj, fp=None):
    s = json.dumps(obj, ensure_ascii=False, indent=2)
    if fp:
        with open(fp, "w", encoding="utf-8", newline="\n") as f:
            f.write(s + "\n")
    else:
        sys.stdout.write(s + "\n")


def cmd_preset(args):
    _, preset_example, _ = _load_agent()
    _dump(preset_example())


def cmd_parse(args):
    parse_pdf, _ = _load_drawing()
    result = parse_pdf(args.pdf, preview_dir=args.preview)
    _dump(result)
    return 0 if result.get("ok") else 1


def _summarize(res):
    """从分析结果抽取关键结论，打印到 stderr 便于人眼扫读。"""
    if not res.get("ok"):
        print("分析失败：%s" % res.get("error"), file=sys.stderr)
        for i in (res.get("blocked_by") or [])[:8]:
            print("  - [%s] %s" % (i.get("level", "?"), i.get("message", "")),
                  file=sys.stderr)
        return
    ver = res["verification"]["verdict"]
    bl = res["blisk"]["primary"]
    print("结论等级：%s —— %s" % (ver["grade"], ver["verdict"]), file=sys.stderr)
    print("盘主导模态：ND%d 第%d阶 %.1f Hz（α_d=%.2f）" % (
        bl["nd"], bl["mode"], bl["f"], bl["alpha"]), file=sys.stderr)
    fsm = res["fsm"]
    print("最小裕度：%.2f%%（阈值 %.1f%%，不足 %d 项，共振 %d 项）" % (
        fsm["worst"], fsm["limit"], fsm["n_danger"], len(res["resonance"])),
        file=sys.stderr)


def cmd_analyze(args):
    analyze, preset_example, build_markdown = _load_agent()

    payload = preset_example()          # 1. 默认参数
    drawing = None

    if args.pdf:                         # 2. 图纸解析覆盖
        parse_pdf, to_payload = _load_drawing()
        r = parse_pdf(args.pdf)
        if not r.get("ok"):
            print("图纸解析失败：%s" % r.get("error"), file=sys.stderr)
            sys.exit(1)
        applied = to_payload(r)
        for k, v in applied.items():
            payload[k] = v
        # 静子叶片数不可由叶轮图纸推断。预置算例的基底里带着 16/20 且标注为
        # 「图纸」，若原样保留，分析另一份图纸时会静默沿用并仍标「图纸」，
        # 来源与事实不符——按本项目原则，此类字段必须由用户显式给出。
        for k in ("upstream_blades", "downstream_blades"):
            if k not in applied:
                payload.pop(k, None)
        drawing = {"file": r.get("file"), "meta": r.get("meta") or {}}
        print("已解析图纸：%s（图号 %s）" % (
            r.get("file"), drawing["meta"].get("drawing_no", "?")), file=sys.stderr)

    if args.prt:                         # 2b. 盘体文件（prt / x_t）读尺寸
        from impeller_agent import prt_reader
        pr = prt_reader.read_part(args.prt)
        patch = prt_reader.to_param_patch(pr)
        if patch:
            for k, v in patch.items():
                payload[k] = v
            d = pr["disk"]
            print("已从盘体文件读取尺寸：%s（轴孔半径 %.2f / 外缘半径 %.2f / 轴向长度 %.2f mm）"
                  % (os.path.basename(args.prt), d["bore_radius_mm"],
                     d["outer_radius_mm"], d["axial_length_mm"]), file=sys.stderr)
        for _w in pr.get("warnings") or []:
            print("盘体读取提示：%s" % _w, file=sys.stderr)

    if args.params:                      # 3. 自定义参数覆盖
        with open(args.params, "r", encoding="utf-8") as f:
            for k, v in json.load(f).items():
                payload[k] = v

    # 4. 静子叶片数（图纸不含，命令行显式指定）
    for _k, _v in (("upstream_blades", args.upstream),
                   ("downstream_blades", args.downstream)):
        if _v:
            payload[_k] = {"value": float(_v), "unit": "-",
                           "source": "命令行指定", "confidence": "确定"}

    if args.rpm:                         # 4. 转速覆盖（图纸常不标）
        payload["rpm_rated"] = {
            "value": float(args.rpm), "unit": "r/min",
            "source": "命令行指定", "confidence": "确定",
        }
    elif payload.get("rpm_rated", {}).get("confidence") != "确定" or \
            payload.get("rpm_rated", {}).get("source", "").startswith("缺省"):
        # 图纸没给转速时沿用预设值，但明确提示需确认
        print("提示：额定转速沿用默认 %s r/min，请按设计点用 --rpm 确认" % (
            payload.get("rpm_rated", {}).get("value")), file=sys.stderr)

    result = analyze(payload, {"drawing": drawing})
    _summarize(result)

    md = build_markdown(result)
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(md)
        print("报告已写入：%s" % args.out, file=sys.stderr)
    else:
        sys.stdout.write(md)

    if args.out_docx:
        try:
            from impeller_agent.report_docx import build_docx
        except ImportError as exc:
            print("错误：缺少 python-docx，无法生成 Word 报告。"
                  "请先安装：pip install python-docx lxml\n原始错误：%s" % exc,
                  file=sys.stderr)
            return 2

        # 插图（matplotlib 可选；缺失时报告照常生成，只是没有图）
        figs = {}
        tmp_dir = None
        if not args.no_figs:
            from impeller_agent import figures
            if figures.available():
                if args.fig_dir:
                    fig_dir = args.fig_dir
                else:
                    import tempfile
                    tmp_dir = tempfile.mkdtemp(prefix="impeller_fig_")
                    fig_dir = tmp_dir
                for it in figures.render_all(result, fig_dir):
                    if it.get("path"):
                        figs[it["key"]] = it["path"]
                    elif it.get("error"):
                        print("  插图 %s 未生成：%s" % (it["key"], it["error"]),
                              file=sys.stderr)
                if args.fig_dir and figs:
                    print("插图已保存：%s" % args.fig_dir, file=sys.stderr)
            else:
                print("提示：未安装 matplotlib，报告不含插图"
                      "（pip install matplotlib 后可出图）", file=sys.stderr)

        template = args.template or os.path.join(HERE, "..", "assets", "文档模板.docx")
        try:
            ok, msg = build_docx(result, template, args.out_docx, figs=figs)
        finally:
            if tmp_dir:
                import shutil
                shutil.rmtree(tmp_dir, ignore_errors=True)
        if not ok:
            print("Word 报告生成失败：%s" % msg, file=sys.stderr)
            return 1
        print("Word 报告已写入：%s（含 %d 张插图）" % (args.out_docx, len(figs)),
              file=sys.stderr)

    if args.json:
        _dump(result, args.json)
        print("完整结果 JSON 已写入：%s" % args.json, file=sys.stderr)

    return 0 if result.get("ok") else 1


def cmd_selftest(args):
    from impeller_agent import selftest
    return selftest.main()


def main(argv=None):
    ap = argparse.ArgumentParser(description="离心叶轮振动计算 CLI")
    sub = ap.add_subparsers(dest="command", required=True)

    sub.add_parser("preset", help="输出默认参数 JSON").set_defaults(func=cmd_preset)

    p = sub.add_parser("parse", help="解析工程图 PDF")
    p.add_argument("pdf")
    p.add_argument("--preview", help="渲染预览图到目录")
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser("analyze", help="跑振动分析并出报告")
    p.add_argument("--pdf", help="工程图 PDF（先解析再分析）")
    p.add_argument("--prt", help="盘体模型（NX .prt / Parasolid .x_t），读取盘体几何尺寸")
    p.add_argument("--params", help="自定义参数 JSON（覆盖默认值）")
    p.add_argument("--rpm", type=float, help="额定转速 r/min（图纸未标时指定）")
    p.add_argument("--upstream", type=int, help="上游静子叶片数（叶轮图纸不含，须显式给出）")
    p.add_argument("--downstream", type=int, help="下游静子叶片数（叶轮图纸不含，须显式给出）")
    p.add_argument("--out", help="markdown 报告输出路径")
    p.add_argument("--out-docx", help="Word 报告输出路径（.docx，套模板样式卡片）")
    p.add_argument("--template", help="Word 模板 .docx（默认 assets/文档模板.docx）")
    p.add_argument("--fig-dir", help="插图 PNG 保存目录（默认临时目录，用后删除）")
    p.add_argument("--no-figs", action="store_true", help="不生成插图（纯文字报告）")
    p.add_argument("--json", help="完整结果 JSON 输出路径")
    p.set_defaults(func=cmd_analyze)

    sub.add_parser("selftest", help="回归自检").set_defaults(func=cmd_selftest)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
