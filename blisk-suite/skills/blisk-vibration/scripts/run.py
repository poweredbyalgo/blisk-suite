"""命令行入口：preset | analyze | selftest。

    python scripts/run.py preset                     # 打印缺省参数与判据 JSON
    python scripts/run.py analyze --eo-up 16 --eo-down 20 --out 报告.md
    python scripts/run.py analyze --out-docx 报告.docx --rpm 15000 \
        --nd-max 4 --rpm-points 0,1,1.15 --temp-bore 150 --temp-rim 480
    python scripts/run.py selftest                   # 环境与内核链路自检

缺依赖或找不到 ccx 时按 `INSTALL.md` 的指引逐条打印，退出码 2；
结论"不通过"退出码 1；其余 0。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from blisk_vibration import core  # noqa: E402


SKILL_ROOT = os.path.dirname(HERE)          # .../<skill>


def _fail(msg: str, code: int = 2):
    print(msg, file=sys.stderr)
    return code


def _template_path(explicit: str = None) -> str:
    """Word 模板定位：`--template` → 技能自带 assets → 上一级 assets（开发布局）。"""
    if explicit:
        return explicit
    cands = [os.path.join(SKILL_ROOT, "assets", "文档模板.docx"),
             os.path.join(os.path.dirname(SKILL_ROOT), "assets", "文档模板.docx")]
    for c in cands:
        if os.path.isfile(c):
            return c
    return cands[0]


def _check_env(for_solve: bool = True) -> str:
    if not core.CORE_OK:
        return ("共享内核装载失败：%s\n处置见 INSTALL.md 第 1 节（保持交付包布局 "
                "<suite>/skills/{blisk-vibration,_internal/blisk-fe-core}，"
                "或设置 BLISK_FE_CORE）。" % core.CORE_ERROR)
    try:
        import numpy  # noqa: F401
        import gmsh    # noqa: F401
    except Exception as e:
        return ("缺少必需依赖：%s\n按 INSTALL.md 第 1 节安装："
                "pip install numpy scipy gmsh" % e)
    if for_solve:
        ok, info = core.ccx_available()
        if not ok:
            return ("未找到可用的 CalculiX（ccx）：%s\n"
                    "按 INSTALL.md 第 2 节处置：下载免安装 ccx 并设置 BLISK_CCX，"
                    "或把 ccx.exe 放到 <交付目录>/env/ccx/bin/。" % info)
    return ""


def cmd_preset(args) -> int:
    from blisk_vibration import criteria, params
    data = {"params": params.Inputs().to_json(),
            "criteria": criteria.Criteria().to_json(),
            "_note": "source/confidence 三档：确定/估计/缺省；confidence 为“缺省”的"
                     "字段必须按设计资料核定后再用；eo_upstream / eo_downstream "
                     "为必填，缺省不会自动估算。"}
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
        print("已写出 %s" % args.out)
    else:
        print(text)
    return 0


def _summary(res) -> dict:
    """JSON 安全的结果摘要（不含网格与 ccx 对象）。"""
    if not res.get("ok"):
        return {"ok": False, "problems": res.get("problems", [])}
    return {
        "ok": True, "verdict": res["verdict"],
        "material": {k: res["material"][k] for k in ("key", "name", "E", "rho", "nu")},
        "rpm_rated": float(res["params"]["rpm_rated"]),
        "rpm_points": res["params"].speeds(),
        "excitations": res["excitations"],
        "speeds": [{"rpm": s.rpm, "ok": s.ok, "n_modes": len(s.modes),
                    "message": s.message, "seconds": s.seconds}
                   for s in res["speeds"]],
        "modes": {("%d-%d" % (nd, order)): {("%g" % rpm): f
                                            for rpm, f in row.items()}
                  for (nd, order), row in res["matrix"].items()},
        "branches": [{"nd": b.nd, "order": b.order, "f0": b.f0,
                      "slope": b.slope, "f_rated": b.f_rated, "resid": b.resid}
                     for b in res["branches"]],
        "crossings": [{k: v for k, v in c.items() if k != "band"} for c in res["crossings"]],
        "fsm": res["fsm"], "eval": res["eval"],
        "band": list(res["band"]), "thermal": res["thermal"],
        "problems": res["problems"],
    }


def cmd_analyze(args) -> int:
    from blisk_vibration import analysis, criteria, params, report
    from blisk_vibration.core import viewer as viewer_mod

    err = _check_env()
    if err:
        return _fail(err)

    par = params.Inputs()
    if args.params:
        par.load(args.params)
    crit = criteria.Criteria()
    if args.criteria:
        with open(args.criteria, "r", encoding="utf-8") as fh:
            crit.load(json.load(fh))

    for k, v in (("rpm_rated", args.rpm), ("material", args.material),
                 ("nd_max", args.nd_max), ("n_modes_per_nd", args.n_modes),
                 ("eo_upstream", args.eo_up), ("eo_downstream", args.eo_down),
                 ("temp_bore", args.temp_bore), ("temp_rim", args.temp_rim),
                 ("step_file", args.step)):
        if v is not None:
            par.set(k, v, "命令行", "确定")
    if args.rpm_points:
        try:
            pts = [float(x) for x in args.rpm_points.replace("，", ",").split(",") if x.strip()]
        except ValueError:
            return _fail("--rpm-points 需为逗号分隔的倍数：如 0,1,1.15")
        par.set("rpm_points", pts, "命令行", "确定")
    if args.harmonics:
        try:
            hs = [int(x) for x in args.harmonics.replace("，", ",").split(",") if x.strip()]
        except ValueError:
            return _fail("--harmonics 需为逗号分隔的整数：如 1,2,3")
        par.set("eo_harmonics", hs, "命令行", "确定")
    if args.no_tenon:
        par.set("has_tenon", False, "命令行", "确定")
    if args.no_blade_pull:
        par.set("include_blade_pull", False, "命令行", "确定")
    for item in args.set or []:
        if "=" not in item:
            return _fail("--set 需要 key=value 形式：%s" % item)
        k, v = item.split("=", 1)
        try:
            v = json.loads(v)
        except Exception:
            pass
        par.set(k.strip(), v, "命令行", "确定")

    workdir = args.workdir or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(args.out or "report.md"))), "_work")
    figdir = args.figs
    if args.no_figs:
        figdir = None
    elif not figdir and args.out:
        figdir = os.path.join(os.path.dirname(os.path.abspath(args.out)), "figs")
    asked = (args.viewer or os.environ.get("BLISK_VIEWER") or "").strip()
    viewer_url = viewer_mod.resolve_url(args.viewer)
    if viewer_url and (not asked or asked.lower() == "auto"):
        print("已自动探测到前端：%s（可用 --viewer URL 指定别的端口）" % viewer_url,
              file=sys.stderr)
    dump_dir = None if args.no_dump else (args.dump_dir or viewer_mod.default_dump_dir())
    res = analysis.analyze(par, crit, workdir=workdir,
                           log=lambda m: print(m, file=sys.stderr),
                           figdir=figdir, viewer_url=viewer_url, dump_dir=dump_dir)

    if not res.get("ok"):
        print("\n阻断：参数校验未通过", file=sys.stderr)
        for p in res["problems"]:
            print("  - " + p, file=sys.stderr)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(report.build_markdown(res))
            print("已写出（阻断报告）%s" % args.out)
        return 1

    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(report.build_markdown(res))
        print("报告已写出：%s" % args.out)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(_summary(res), fh, ensure_ascii=False, indent=2, default=str)
        print("结果 JSON 已写出：%s" % args.json)
    if args.out_docx:
        try:
            tpl = _template_path(args.template)
            path = report.build_docx(res, args.out_docx, template=tpl)
            print("Word 报告已写出：%s" % path)
        except Exception as e:
            print("Word 报告生成失败（markdown 不受影响）：%s" % e, file=sys.stderr)

    print("结论等级：%s" % res["verdict"], file=sys.stderr)
    for f in res["eval"].get("fails", []):
        print("  不满足：%s" % f, file=sys.stderr)
    return 0 if res["verdict"] in ("通过", "降级使用") else 1


def cmd_selftest(args) -> int:
    from blisk_vibration import selftest
    return selftest.main(quick=args.quick)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="run.py", description="涡轮叶盘振动仿真")
    sub = ap.add_subparsers(dest="cmd")

    p1 = sub.add_parser("preset", help="打印缺省参数与判据")
    p1.add_argument("--out", help="写到 JSON 文件（缺省打印到 stdout）")
    p1.set_defaults(func=cmd_preset)

    p2 = sub.add_parser("analyze", help="建模→模态→坎贝尔/FSM→出报告")
    p2.add_argument("--params", help="参数 JSON（结构见 preset）")
    p2.add_argument("--criteria", help="判据 JSON（可只给要覆盖的键）")
    p2.add_argument("--out", help="markdown 报告路径")
    p2.add_argument("--out-docx", help="Word 报告路径")
    p2.add_argument("--json", help="结果摘要 JSON 路径")
    p2.add_argument("--template", help="Word 模板（缺省用 assets/文档模板.docx）")
    p2.add_argument("--workdir", help="算例目录（缺省 <报告目录>/_work）")
    p2.add_argument("--rpm", type=float, help="额定转速 r/min")
    p2.add_argument("--step", help="STEP 几何文件（给了则叶身实体参与模态求解）")
    p2.add_argument("--material", help="材料牌号（见 SKILL.md 材料库）")
    p2.add_argument("--nd-max", type=int, help="最大节径数（≤ N/2）")
    p2.add_argument("--n-modes", type=int, help="每个节径的模态数（≥2）")
    p2.add_argument("--rpm-points", help="频率求解转速点（×额定，逗号分隔）")
    p2.add_argument("--eo-up", type=int, help="上游静子叶片数（必填 EO）")
    p2.add_argument("--eo-down", type=int, help="下游静子叶片数（必填 EO）")
    p2.add_argument("--harmonics", help="低阶谐波阶次（逗号分隔，缺省 1,2,3）")
    p2.add_argument("--temp-bore", type=float, help="轮毂温度 ℃（给了才有温度场）")
    p2.add_argument("--temp-rim", type=float, help="轮缘温度 ℃")
    p2.add_argument("--no-tenon", action="store_true", help="不带榫头")
    p2.add_argument("--no-blade-pull", action="store_true", help="不计叶片离心拉力")
    p2.add_argument("--set", action="append", metavar="KEY=VALUE",
                    help="覆盖任意字段（可重复）")
    p2.add_argument("--viewer", metavar="URL",
                    help="把结果推给独立前端（如 http://127.0.0.1:8123）；"
                         "缺省自动探测本机 8123，也可用环境变量 BLISK_VIEWER；"
                         "写 auto 则强制自动探测")
    p2.add_argument("--figs", help="插图目录（缺省 <报告目录>/figs）")
    p2.add_argument("--no-figs", action="store_true", help="不生成插图")
    p2.add_argument("--dump-dir", help="前端未启动时的落盘目录（缺省 blisk-viewer/data）")
    p2.add_argument("--no-dump", action="store_true", help="不落盘数据")
    p2.set_defaults(func=cmd_analyze)

    p3 = sub.add_parser("selftest", help="环境/内核/链路自检")
    p3.add_argument("--quick", action="store_true", help="跳过耗时的 ccx 算例")
    p3.set_defaults(func=cmd_selftest)

    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
