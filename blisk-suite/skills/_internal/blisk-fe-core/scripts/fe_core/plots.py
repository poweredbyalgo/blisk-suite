"""报告插图：把 FE 结果渲染成 PNG（matplotlib 可选，缺库时 `available()` 返回 False）。

本模块**只画图**，不下结论、不做评定；图题由调用方给（`report.py`）。

四类图：

* `mesh_png`      —— 三维扇区网格 + 节点场量云图（von Mises / 位移 / 环向应力）
* `bars_png`      —— 分组柱状图（网格敏感性对照等）
* `campbell_png`  —— 坎贝尔图（各节径模态线 + EO 激励线 + 工作带 + 共振点）
* `fsm_png`       —— 频率分离裕度横向条形图（含下限线）

所有图都用 Microsoft YaHei（缺字体时自动回退 DejaVu Sans），只保存 PNG，不弹窗。
"""
from __future__ import annotations

import os

import numpy as np

_CJK = ["Microsoft YaHei", "SimHei", "DengXian", "SimSun"]


def available() -> bool:
    try:
        import matplotlib  # noqa: F401
        return True
    except Exception:
        return False


def _setup():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    names = {f.name for f in font_manager.fontManager.ttflist}
    fam = next((n for n in _CJK if n in names), "DejaVu Sans")
    matplotlib.rcParams["font.sans-serif"] = [fam, "DejaVu Sans"]
    matplotlib.rcParams["font.family"] = "sans-serif"
    matplotlib.rcParams["axes.unicode_minus"] = False
    matplotlib.rcParams["font.size"] = 8.5
    matplotlib.rcParams["axes.linewidth"] = 0.8
    return plt


# ---------------------------------------------------------------- 场量云图

def mesh_png(path: str, nodes, tris, values, title: str, unit: str,
             vmin: float = None, vmax: float = None, cmap: str = "turbo",
             elev: float = 22.0, azim: float = -58.0,
             size=(6.6, 4.3), dpi: int = 170, sectors: int = 1,
             angle_deg: float = 0.0, symmetric: bool = False,
             gamma: float = 1.0) -> str:
    """三维网格云图。`nodes` 单位 mm，`tris` 为节点下标，`values` 逐节点。

    `sectors>1` 时按扇区角复制一圈（只用于"看形态"，不做定量）。
    `vmin/vmax` 给定时色标截断（超范围饱和显示）；`symmetric=True` 用于有正负的
    场量（径向位移），把色标摆成围绕 0 对称，避免 0 落在色带中间以外。
    `gamma<1` 时对色标做幂次拉伸，让低应力区也能看出层次（只影响显示）。
    """
    plt = _setup()
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    from matplotlib import colors
    import matplotlib as mpl

    pts = np.asarray(nodes, dtype=float)
    tri = np.asarray(tris, dtype=np.int64)
    val = np.asarray([np.nan if v is None else v for v in values], dtype=float)

    if sectors > 1:
        ang = np.deg2rad(angle_deg)
        pts_all, tri_all, val_all = [], [], []
        for k in range(sectors):
            c, s = np.cos(ang * k), np.sin(ang * k)
            rot = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
            pts_all.append(pts @ rot.T)
            tri_all.append(tri + k * pts.shape[0])
            val_all.append(val)
        pts, tri = np.vstack(pts_all), np.vstack(tri_all)
        val = np.concatenate(val_all)

    vmin = float(np.nanmin(val)) if vmin is None else vmin
    vmax = float(np.nanmax(val)) if vmax is None else vmax
    if not np.isfinite(vmin) or not np.isfinite(vmax) or vmax <= vmin:
        vmin, vmax = 0.0, 1.0
    if symmetric:                              # 有正负的场量：色标以 0 为中心
        m = max(abs(vmin), abs(vmax)) or 1.0
        vmin, vmax = -m, m

    verts = pts[tri]                                   # (n_tri, 3, 3)
    fval = np.nanmean(val[tri], axis=1)
    norm = _norm(vmin, vmax, gamma)
    face = mpl.colormaps[cmap](norm(np.nan_to_num(fval, nan=vmin)))

    fig = plt.figure(figsize=size, dpi=dpi)
    ax = fig.add_subplot(111, projection="3d")
    ax.set_proj_type("ortho")
    coll = Poly3DCollection(verts, facecolors=face, edgecolors=(0, 0, 0, 0.12),
                            linewidths=0.15, antialiased=False)
    ax.add_collection3d(coll)

    lo, hi = pts.min(axis=0), pts.max(axis=0)
    pad = 0.04 * max(hi - lo)
    ax.set_xlim(lo[0] - pad, hi[0] + pad)
    ax.set_ylim(lo[1] - pad, hi[1] + pad)
    ax.set_zlim(lo[2] - pad, hi[2] + pad)
    try:
        ax.set_box_aspect(tuple((hi - lo) + 1e-9))
    except Exception:
        pass
    ax.view_init(elev=elev, azim=azim)
    ax.set_axis_off()
    if title:                                  # 报告里图题由 Word 题注给出，图内不重复标题
        ax.set_title(title, fontsize=9.5, pad=2)

    sm = _sm(plt, cmap, vmin, vmax, gamma)
    cb = fig.colorbar(sm, ax=ax, shrink=0.62, pad=0.02, aspect=18)
    cb.set_label(unit, fontsize=7.5)
    cb.ax.tick_params(labelsize=7)

    fig.tight_layout(pad=0.4)
    fig.savefig(path, dpi=dpi, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    _trim_white(path)
    return path


def _trim_white(path: str, pad: int = 6) -> str:
    """裁掉 PNG 四周的纯白边（matplotlib 3D 轴会留下大片空白，
    直接插进 Word 会让图与题注之间空出一大截）。"""
    try:
        from PIL import Image, ImageChops
        im = Image.open(path).convert("RGB")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        box = ImageChops.difference(im, bg).getbbox()
        if box:
            l, t, r, b = box
            im.crop((max(0, l - pad), max(0, t - pad),
                     min(im.width, r + pad), min(im.height, b + pad))).save(path)
    except Exception:
        pass
    return path


def _norm(vmin, vmax, gamma=1.0):
    from matplotlib import colors
    if gamma and gamma != 1.0:
        return colors.PowerNorm(gamma=float(gamma), vmin=vmin, vmax=vmax)
    return colors.Normalize(vmin=vmin, vmax=vmax)


def _sm(plt, cmap, vmin, vmax, gamma=1.0):
    import matplotlib as mpl
    sm = mpl.cm.ScalarMappable(norm=_norm(vmin, vmax, gamma),
                               cmap=mpl.colormaps[cmap])
    sm.set_array([])
    return sm


# ---------------------------------------------------------------- 柱状图

def bars_png(path: str, categories, series, ylabel: str, title: str,
             limit: float = None, size=(6.4, 3.1), dpi: int = 170,
             fmt: str = "%.1f") -> str:
    """分组柱状图。`series` = [(name, values, color)]。"""
    plt = _setup()
    fig, ax = plt.subplots(figsize=size, dpi=dpi)
    n = len(categories)
    m = max(len(series), 1)
    w = 0.72 / m
    x = np.arange(n)
    for i, (name, vals, color) in enumerate(series):
        vals = np.asarray(vals, dtype=float)
        off = (i - (m - 1) / 2.0) * w
        bars = ax.bar(x + off, vals, width=w * 0.92, color=color, label=name,
                      edgecolor="white", linewidth=0.4)
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v, fmt % v,
                    ha="center", va="bottom", fontsize=6.8)
    if limit is not None:
        ax.axhline(limit, color="#c0392b", lw=1.0, ls="--")
        # 标注放左侧：右侧会被最高的柱子及柱顶数字压住
        ax.text(-0.42, limit, "许用/下限 %s" % (fmt % limit), color="#c0392b",
                fontsize=7, ha="left", va="bottom")
    ax.set_xticks(x)
    ax.set_xticklabels(categories, fontsize=7.5)
    ax.set_ylabel(ylabel, fontsize=8)
    ax.set_title(title, fontsize=9.5)
    ax.grid(axis="y", ls=":", lw=0.6, color="#bbb")
    ax.legend(fontsize=7, frameon=False, ncol=min(m, 3))
    ax.set_ylim(0, ax.get_ylim()[1] * 1.12)
    fig.tight_layout(pad=0.4)
    fig.savefig(path, dpi=dpi, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


# ---------------------------------------------------------------- 坎贝尔图

def campbell_png(path: str, matrix: dict, branches, excitations, crossings,
                 band: tuple, rated: float, nd_max: int = None,
                 size=(6.6, 3.9), dpi: int = 170) -> str:
    """坎贝尔图：模态频率 vs 转速、EO 激励线、工作带与共振交点。"""
    plt = _setup()
    import matplotlib as mpl

    fig, ax = plt.subplots(figsize=size, dpi=dpi)
    rpm_top = max(1.25 * rated,
                  max((float(k) for row in matrix.values() for k in row), default=rated))
    pts = np.array([0.0, rpm_top])
    for e in excitations:
        ax.plot(pts, pts * float(e["eo"]) / 60.0, color="#888", lw=0.7,
                ls=(0, (5, 3)), zorder=1)
        ax.text(pts[1], pts[1] * float(e["eo"]) / 60.0, " EO%d" % int(e["eo"]),
                fontsize=6.2, color="#666", va="bottom", ha="right")
    nds = sorted({nd for nd, _ in matrix})
    cols = mpl.colormaps["viridis"](np.linspace(0.05, 0.92, max(len(nds), 2)))
    labels = []
    for (nd, order), row in sorted(matrix.items()):
        rr = np.array(sorted(float(k) for k in row))
        ff = np.array([row[k] for k in sorted(row, key=float)], dtype=float)
        col = cols[nds.index(nd) % len(cols)]
        ax.plot(rr, ff, lw=1.3, color=col, zorder=3)
        # 只标每族一阶与最高节径族的全部阶次，避免右侧文字堆叠
        if int(order) == 1 or nd == nds[-1]:
            labels.append([float(rr[-1]), float(ff[-1]), "ND%d-%d" % (nd, order), col])
    # 标签去重叠：同一右端竖排，按频率升序依次抬高
    yspan = max((t[1] for t in labels), default=1.0) or 1.0
    gap = yspan * 0.035
    placed = []
    for x, y, txt, col in sorted(labels, key=lambda t: t[1]):
        yy = y
        for py in placed:
            if yy - py < gap:
                yy = py + gap
        placed.append(yy)
        ax.text(x + rpm_top * 0.005, yy, txt, fontsize=5.6, color=col,
                va="center", ha="left")
    def _cf(c):
        """交点频率字段在不同结果里叫 `f` 或 `f_n`，两者都兼容。"""
        v = c.get("f", c.get("f_n"))
        return None if v is None else float(v)

    shown = [c for c in (crossings or [])
             if c.get("rpm") is not None and _cf(c) is not None]
    for c in shown:
        ax.plot(float(c["rpm"]), _cf(c), "o", ms=4.2, color="#c0392b", zorder=5)
    if shown:
        rc = max(shown, key=lambda c: _cf(c) or 0.0)
        ax.annotate("共振 %.0f r/min\nND%d-%d × EO%d"
                    % (float(rc["rpm"]), int(rc["nd"]), int(rc["order"]), int(rc["eo"])),
                    xy=(float(rc["rpm"]), _cf(rc) or 0.0),
                    xytext=(-8, -26), textcoords="offset points", fontsize=6.4,
                    color="#7b241c",
                    arrowprops=dict(arrowstyle="->", color="#c0392b", lw=0.7))
    if band:
        ax.axvspan(band[0], band[1], color="#f39c12", alpha=0.10, zorder=0)
        ytop = ax.get_ylim()[1]
        ax.text((band[0] + band[1]) / 2, ytop * 0.955,
                "工作带 %.0f~%.0f r/min" % band, fontsize=6.5, color="#b9770e",
                ha="center", va="top",
                bbox=dict(facecolor="white", alpha=0.55, edgecolor="none", pad=1.5))
    ax.axvline(rated, color="#2c3e50", lw=0.8, ls=":")
    ax.set_xlim(0, rpm_top)
    ax.set_xlabel("转速 / (r/min)", fontsize=8)
    ax.set_ylabel("固有频率 / Hz", fontsize=8)
    ax.set_title("坎贝尔图（实线=各节径模态，虚线=EO·N/60，橙带=工作转速带）", fontsize=9.5)
    ax.grid(ls=":", lw=0.5, color="#ccc")
    ax.tick_params(labelsize=7.2)
    fig.tight_layout(pad=0.4)
    fig.savefig(path, dpi=dpi, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


# ---------------------------------------------------------------- FSM

def fsm_png(path: str, rows, limit: float, size=(6.6, 3.4), dpi: int = 170) -> str:
    """频率分离裕度横向条形图（按 FSM 升序，红=低于下限）。"""
    plt = _setup()
    rows = sorted(rows, key=lambda r: (r.get("fsm") is None, r.get("fsm") or 0))
    rows = rows[:16]
    labels = ["ND%d-%d / EO%d" % (int(r["nd"]), int(r["order"]), int(r["eo"])) for r in rows]
    vals = [float(r["fsm"]) if r.get("fsm") is not None else 0.0 for r in rows]
    cols = ["#c0392b" if v < limit else "#2e86c1" for v in vals]
    fig, ax = plt.subplots(figsize=size, dpi=dpi)
    y = np.arange(len(rows))
    # 个别项 FSM 会到几百 %（远离下限的"安全"项），线性坐标会把真正关心的
    # 低裕度项压成一条线；这里截断到 100 %（或 4 倍下限），截断项标注真值。
    cap = max(100.0, float(limit) * 4.0)
    shown = [min(v, cap) for v in vals]
    ax.barh(y, shown, color=cols, height=0.66, edgecolor="white", linewidth=0.4)
    for yi, v, s in zip(y, vals, shown):
        if v > cap:
            ax.text(s * 0.985, yi, "%.0f%% →" % v, va="center", ha="right",
                    fontsize=6.2, color="white", fontweight="bold")
        else:
            ax.text(v, yi, " %.2f%%" % v, va="center", fontsize=6.6)
    ax.axvline(limit, color="#7f8c8d", lw=1.0, ls="--")
    ax.text(limit, len(rows) - 0.35, "下限 %.1f%%" % limit, fontsize=7, color="#555",
            ha="left", va="top")
    ax.set_xlim(0, cap)
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=7)
    ax.invert_yaxis()
    ax.set_xlabel("频率分离裕度 FSM / %", fontsize=8)
    ax.set_title("频率分离裕度（红=低于下限）", fontsize=9.5)
    ax.grid(axis="x", ls=":", lw=0.5, color="#ccc")
    ax.tick_params(labelsize=7)
    fig.tight_layout(pad=0.4)
    fig.savefig(path, dpi=dpi, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path
