"""报告插图（matplotlib 出 PNG，供 report_docx 内嵌）。

三张图与网页版「整盘振型 / 坎贝尔图」两张卡片同源同数据：
  fig1  子午剖面振型（轮盘变形 + 叶片板，取最低阶轮盘主导模态）
  fig2  整盘周向振型（各节径 1 阶，极坐标云图，含节径线）
  fig3  坎贝尔图（模态频率曲线 + 激励阶次 + 共振点）

设计约定：
  * 依赖 matplotlib 为「可选」—— 未安装时 render_all() 返回空列表，
    报告照常生成，只是没有图（不静默吞异常，由调用方在报告里注明）。
  * 只用 matplotlib 3.x 与 3.7（Python 3.8 能装的最后版本）都存在的 API，
    不用 set_box_aspect / layout='constrained' 之类新接口。
  * 中文用宋体（SimSun），缺失时回退黑体系；负号用 ASCII，避免字形缺失。
  * 所有图按 300 dpi 出图，宽 6.2 英寸（版心 6.5 英寸），嵌入后不缩放失真。
"""
from __future__ import annotations

import os

import numpy as np

FIG_W = 6.2          # 英寸，版心 6.5 留边
DPI = 300
# 整盘振型图是大面积渐变位图，300dpi 单张就 1.5MB、整份报告会撑到 10MB；
# 按 6.2 英寸版面插入，200dpi 已有 1240px，打印分辨足够。
DPI_PANEL = 200


def available() -> bool:
    """matplotlib 是否可用（决定报告里出图还是降级）。"""
    try:
        import matplotlib  # noqa: F401
        return True
    except Exception:
        return False


def _setup():
    """初始化无界面后端与中文字体。必须在 pyplot 导入前调用 use()。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    names = {f.name for f in font_manager.fontManager.ttflist}
    for fam in ("SimSun", "宋体", "Microsoft YaHei", "SimHei", "DejaVu Sans"):
        if fam in names:
            matplotlib.rcParams["font.sans-serif"] = [fam, "DejaVu Sans"]
            break
    matplotlib.rcParams["font.family"] = "sans-serif"
    matplotlib.rcParams["axes.unicode_minus"] = False   # 宋体缺 U+2212
    # 对数轴的刻度标签走 mathtext（10^{-2}），若用 default 字体集仍会缺 U+2212
    matplotlib.rcParams["mathtext.fontset"] = "dejavusans"
    matplotlib.rcParams["font.size"] = 8.5
    matplotlib.rcParams["axes.linewidth"] = 0.8
    return plt


# --------------------------------------------------------------------------
# 取振型：优先「最低阶轮盘主导模态」，与正文结论一一对应
# --------------------------------------------------------------------------
def _primary_shape(result):
    shapes = result.get("shapes") or {}
    prim = (result.get("blisk") or {}).get("primary") or {}
    nd = prim.get("nd", 0)
    k = int(prim.get("mode", 1)) - 1
    arr = shapes.get(str(nd))
    if not arr:
        for key in sorted(shapes, key=lambda s: int(s)):
            if shapes[key]:
                return shapes[key][0]
        return None
    return arr[k] if 0 <= k < len(arr) else arr[0]


def _meridional_mesh(mer, key):
    """把扁平列表还原成 (n_r+1) x (n_t+1) 的二维场（q = i*nT + j）。"""
    nR, nT = mer["n_r"] + 1, mer["n_t"] + 1
    return np.asarray(mer[key], dtype=float).reshape(nR, nT)


def _spread(vals, gap):
    """纵向去重叠：按 y 升序贪心推挤，整体再居中回原区间，避免越界。"""
    n = len(vals)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: vals[i])
    out = [0.0] * n
    prev = None
    for i in order:
        v = float(vals[i])
        if prev is not None and v - prev < gap:
            v = prev + gap
        out[i] = v
        prev = v
    shift = (sum(vals) - sum(out)) / n
    return [v + shift for v in out]


# --------------------------------------------------------------------------
# 图 1：轮盘子午剖面振型
#   叶片在子午面上是从叶根到叶尖的一大块平行四边形，与轮盘同图必然互相遮挡，
#   故本图只画轮盘（图面主体），叶片位置用叶根/叶尖两条参考线示意。
# --------------------------------------------------------------------------
def fig_meridional(result, path):
    plt = _setup()

    sh = _primary_shape(result)
    if not sh or "meridional" not in sh:
        return None

    mer = sh["meridional"]
    R = _meridional_mesh(mer, "r")
    Z = _meridional_mesh(mer, "z")
    U = _meridional_mesh(mer, "U")
    W = _meridional_mesh(mer, "W")

    nR, nT = R.shape
    r_max = float(np.max(R))
    amp = 0.050 * r_max * float(sh.get("amp_disc", 1.0))

    fig, ax = plt.subplots(figsize=(FIG_W, 3.2))

    # 轮盘：轴向位移 W 的正负 -> 发散色（红正蓝负），直接读出伞形/节径形态
    lim = float(np.max(np.abs(W))) or 1.0
    mesh = ax.pcolormesh(R, Z, W, shading="gouraud", cmap="coolwarm",
                         vmin=-lim, vmax=lim, zorder=2, rasterized=True)

    # 未变形轮廓（灰虚，闭合）与变形后的前后表面（分开画：
    # 盘厚方向位移反号时闭合环会自交，拆成两条线反而能读出「盘在呼吸」）
    outline_r = np.concatenate([R[:, -1], R[::-1, 0]])
    outline_z = np.concatenate([Z[:, -1], Z[::-1, 0]])
    ax.plot(outline_r, outline_z, color="#9aa5b1", lw=0.7, ls=(0, (3, 2)),
            zorder=4, label="未变形轮廓")

    ax.plot(R[:, -1] + U[:, -1] * amp, Z[:, -1] + W[:, -1] * amp,
            color="#111827", lw=1.1, zorder=5, label="变形·前表面（放大）")
    ax.plot(R[:, 0] + U[:, 0] * amp, Z[:, 0] + W[:, 0] * amp,
            color="#4b5563", lw=0.9, ls=(0, (5, 2)), zorder=5,
            label="变形·背面（放大）")

    # 轮盘厚度方向网格线：直观给出「实体在弯」
    for i in range(0, nR, 4):
        j = min(i, nR - 1)
        ax.plot([R[j, 0] + U[j, 0] * amp, R[j, -1] + U[j, -1] * amp],
                [Z[j, 0] + W[j, 0] * amp, Z[j, -1] + W[j, -1] * amp],
                color="#6b7280", lw=0.45, alpha=0.55, zorder=3)

    cb = fig.colorbar(mesh, ax=ax, fraction=0.033, pad=0.02)
    cb.set_label("盘面轴向位移（归一化）", fontsize=7.5)
    cb.ax.tick_params(labelsize=7)

    ax.set_aspect("equal")
    ax.set_xlim(0.0, r_max * 1.06)
    ax.set_xlabel("半径 r / mm")
    ax.set_ylabel("轴向 z / mm")
    ax.legend(loc="upper left", fontsize=6.5, frameon=False, framealpha=0.85)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)

    fig.tight_layout()
    fig.savefig(path, dpi=DPI, bbox_inches="tight", pad_inches=0.06)
    plt.close(fig)
    return path


# --------------------------------------------------------------------------
# 图 2：整盘周向振型（各节径取轮盘参与度最高阶）
# --------------------------------------------------------------------------
def fig_circumferential(result, path, max_nd=None):
    plt = _setup()
    shapes = result.get("shapes") or {}
    keys = sorted((k for k in shapes if shapes[k]), key=lambda s: int(s))
    if max_nd is None:
        max_nd = max((int(k) for k in keys), default=0)
    keys = [k for k in keys if int(k) <= max_nd]
    if not keys:
        return None

    ncol = 3
    nrow = int(np.ceil(len(keys) / float(ncol)))
    fig, axes = plt.subplots(nrow, ncol, figsize=(FIG_W, 1.92 * nrow + 0.35),
                             squeeze=False)
    cmap = plt.get_cmap("coolwarm")
    n_blade = int((result.get("geometry") or {}).get("blade_count") or 0)
    norm = _norm_unit()

    for idx, key in enumerate(keys):
        ax = axes[idx // ncol][idx % ncol]
        # 取该节径下轮盘参与度最高的阶次——这样才能看到「整盘」节径形态；
        # 一阶在各节径下几乎都是叶片主导（α≈0），画出来只是叶片振型的盘面投影。
        arr = [s for s in shapes[key] if s.get("surface")]
        if not arr:
            ax.set_axis_off()
            continue
        sh = max(arr, key=lambda s: s.get("alpha_disc", 0))
        surf = sh["surface"]
        r = np.asarray(surf["r"], dtype=float)
        W = np.asarray(surf["W"], dtype=float)
        n = int(sh["n"])

        th = np.linspace(0.0, 2.0 * np.pi, 181)
        Rg, Tg = np.meshgrid(r, th, indexing="ij")     # (nr, nth)
        # 与按阶次那张图同一约定：乘 √α_d 加权，色标固定 ±1
        _D = float(sh.get("amp_disc", 1.0)) * W[:, None] * np.cos(n * Tg)
        D = np.sign(_D) * np.abs(_D) ** _GAMMA
        X, Y = Rg * np.cos(Tg), Rg * np.sin(Tg)

        ax.pcolormesh(X, Y, D, shading="gouraud", cmap=cmap,
                      vmin=-1.0, vmax=1.0, rasterized=True)
        # 叶片裁到盘缘：本图视图由 tight_layout 按图元自动框定，不裁剪时叶尖
        # 会把画幅撑大、盘面云图被压小一圈。压深一档避免与盘面同色相融合。
        _blade_wedge(ax, sh, n_blade, cmap, norm, r_clip=float(np.max(r)),
                     darken=0.30)

        # 节径线：cos(nθ)=0 处，共 n 条直径；以盘面外径为基准贯穿整盘
        if n > 0:
            rr = float(np.max(r)) * 1.02
            for kk in range(n):
                a = (2 * kk + 1) * np.pi / (2 * n)
                ax.plot([-rr * np.cos(a), rr * np.cos(a)],
                        [-rr * np.sin(a), rr * np.sin(a)],
                        color="#334155", lw=0.6, ls=(0, (4, 3)), alpha=0.75)

        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_visible(False)
        ax.set_title("ND %d 第 %d 阶 · %.0f Hz\nα_d=%.0f%% · %s"
                     % (n, sh["mode"], sh["freq"],
                        sh.get("alpha_disc", 0) * 100, sh.get("type", "")),
                     fontsize=7.8)

    for idx in range(len(keys), nrow * ncol):
        axes[idx // ncol][idx % ncol].set_axis_off()

    fig.tight_layout()
    fig.savefig(path, dpi=DPI_PANEL, bbox_inches="tight", pad_inches=0.06)
    plt.close(fig)
    return path


# --------------------------------------------------------------------------
# 图 2b：全部节径 × 全部阶次的整盘振型（带叶片）
#   每个子图 = 一个模态：圆盘俯视，盘面按轴向位移 W·cos(nθ) 着色；
#   17 片叶片按 u_z·cos(nθ_j) 同色标着色，节径形态可直接在叶片上数出来。
#   叶片按视觉厚度绘制（本模型叶片为展开面内的板，真实周向厚度为零），
#   并按出口安装角的包角 θ(s)=∫ds/(r·tanβ₂) 画成后弯螺旋带。
# --------------------------------------------------------------------------
# 显示用非线性标度：振型幅值在叶片上大部分区域只有峰值的两三成，
# 线性映射会把叶片画成一片浅灰，节径的正负交替看不出来。取 0.6 次幂做增强，
# 只改变显示，不改变数值；色条文字已注明。
_GAMMA = 0.45


def _gamma(v):
    """带符号的幂次增强：保留正负，压缩幅值。"""
    v = float(v)
    return float(np.sign(v) * (abs(v) ** _GAMMA))


# 叶片填充的压深基色（深蓝灰）。与盘面云图同色标的色相按比例混合后，
# 叶片整体比其所处盘面位置深一档，边界自然浮现。
_SHADE_RGB = np.array([0.16, 0.19, 0.24])


def _shade(rgba, darken=0.0):
    """把 cmap 颜色按 darken 比例向深蓝灰压深，保留红蓝语义、只降明度。"""
    if darken <= 0.0:
        return rgba
    k = float(min(max(darken, 0.0), 0.85))
    rgb = np.asarray(rgba[:3], dtype=float) * (1.0 - k) + _SHADE_RGB * k
    return tuple(rgb) + (float(rgba[3]) if len(rgba) > 3 else 1.0,)


def _norm_unit():
    """整盘振型图的统一色标（模态位移已归一化到 ±1）。"""
    from matplotlib import colors
    return colors.Normalize(vmin=-1.0, vmax=1.0)


def _blade_wedge(ax, sh, n_blade, cmap, norm, vis_deg=8.5, r_clip=None,
                 alpha=None, halo_lw=1.5, edge_lw=0.40, darken=0.0):
    """把叶片画成后弯的窄带（俯视投影），带内颜色沿弦向渐变。

    颜色量 = 盘面轴向位移（按 √α_d 加权）+ 叶片自身周向位移（按 √(1-α_d) 加权），
    取叶尖一行的逐站值，再乘该叶片的相位 cos(nθ_j)。于是：
      · 叶片主导模态 → 盘面项趋零，带内由叶根到叶尖由浅到深，看得见叶片自身的弯曲；
      · 盘-叶耦合模态 → 盘面项主导，带内随半径渐变，叶片像是「驮」在盘面上；
      · 无论哪种，相邻叶片的 cos(nθ_j) 正负交替仍在，节径数照旧可以数出来。

    形状按 blade_geom["theta"] 的后弯包角逐站旋转（β₂=90° 时 θ≡0，退回径向直条）；
    视觉角宽按半径反比收缩，使物理宽度近似恒定，避免叶尖糊成一片遮住盘面。

    r_clip : 叶片半径上限（mm）。离心叶轮的叶片几何伸到叶尖半径，而盘面云图
        只到盘缘——两者不等时（本模型 130 vs 112 mm）叶片必然露到盘体轮廓之外。
        工程图惯例是叶片落在盘体内，故传入盘面外径即可截断，叶片母线刚好压在
        盘缘上。默认 None 表示不裁剪（保留旧行为）。截断后不足 2 个站则忽略。
    alpha : 覆盖 sh["blade_op"]，用于让盘面纹路透出的场合。
    halo_lw / edge_lw : 叶片轮廓的白色晕圈与深灰边线宽度（磅）。晕圈是必需的：
        叶片与盘面同属红蓝族，无晕圈时二者融成一片，叶片看起来「没画」。
    darken : 0~0.85，叶片填充向深蓝灰压深的比例。盘-叶耦合模态下叶片位移场与
        同在半径处的盘面轴向位移数值相近，同一色标下带内颜色与背景完全相同，
        填充被「隐身」、只剩边线可见。压深一档即分离两个语义层，红蓝含义不变。
    """
    bg = sh.get("blade_geom") or {}
    if not bg or n_blade <= 0:
        return
    br = np.asarray(bg["r"], dtype=float)
    if br.ndim != 2 or br.shape[0] < 2:
        return
    nxi1 = br.shape[1]
    rr = br[:, nxi1 // 2]              # 沿叶高的中弧半径（定位用）
    ns = rr.size
    th_s = np.asarray(bg.get("theta") or [], dtype=float)
    if th_s.size != ns:
        th_s = np.zeros(ns)

    # 逐站着色量：取该叶片后缘一列的位移（该列幅值最大、沿叶高梯度最明显）
    amp_d = float(sh.get("amp_disc", 1.0))
    amp_b = float(sh.get("amp_blade", 1.0))
    val = np.zeros(ns)
    wb = np.asarray(sh.get("blade") or [], dtype=float)
    if wb.shape == br.shape:
        val = amp_b * wb[:, -1]

    # 半径裁剪：叶片不得越出盘体轮廓
    if r_clip is not None:
        keep = rr <= float(r_clip)
        if int(keep.sum()) >= 2 and int(keep.sum()) < ns:
            rr, th_s, val = rr[keep], th_s[keep], val[keep]
            ns = rr.size
    # 按叶片自身位移的峰值归一化。若改用「盘面项 + 叶片项」的整盘统一色标，
    # 盘面项在叶片半径范围外取盘缘值、近似一个常数偏置（耦合模态下约占七成），
    # 叶片自身弯曲只能挤在色带顶端一小段里，叶根到叶尖的梯度被压平——
    # 这正是「叶片内部看不出颜色变化」的成因。分开标定后，叶根位移为零故呈白色，
    # 叶尖位移最大故呈满色，每片叶片自根到尖由白转深，梯度直接可读。
    _vmax = float(np.max(np.abs(val))) if val.size else 0.0
    if _vmax > 0:
        val = val / _vmax

    op = float(sh.get("blade_op", 0.92)) if alpha is None else float(alpha)
    n = int(sh["n"])
    half = np.radians(vis_deg) * 0.5
    r0 = float(np.median(rr)) or 1.0
    hw = np.clip(half * (r0 / np.maximum(rr, 1e-6)), np.radians(1.2), np.radians(11.0))

    from matplotlib.patches import Polygon

    for j in range(n_blade):
        th0 = 2.0 * np.pi * j / n_blade + np.pi * 0.5
        cj = float(np.cos(n * th0))
        ang = th0 + th_s               # 后弯：随弦向（半径增大）转过的角

        def _pt(i, sgn):
            a = ang[i] + sgn * hw[i]
            return (rr[i] * np.cos(a), rr[i] * np.sin(a))

        # 沿弦向逐段着色：同一叶片内部因此有颜色梯度，而不是一整片单色
        for i in range(ns - 1):
            quad = [_pt(i, -1), _pt(i, +1), _pt(i + 1, +1), _pt(i + 1, -1)]
            v = 0.5 * (val[i] + val[i + 1]) * cj
            col = _shade(cmap(norm(_gamma(v))), darken)
            ax.add_patch(Polygon(quad, closed=True, facecolor=col,
                                 edgecolor="none", lw=0.0, alpha=op, zorder=3))
        # 叶片外轮廓。叶片填充色与盘面云图同属红蓝族，不描边就会与盘面融成
        # 一片、看起来像「没有叶片」——这是本图最容易被误读的地方。故先压一道
        # 白色宽线作晕圈，把叶片从盘面背景里剥出来，再压深灰细线定边界。
        xs = np.concatenate([rr * np.cos(ang - hw), (rr * np.cos(ang + hw))[::-1]])
        ys = np.concatenate([rr * np.sin(ang - hw), (rr * np.sin(ang + hw))[::-1]])
        xc, yc = np.append(xs, xs[0]), np.append(ys, ys[0])
        ax.plot(xc, yc, color="#ffffff", lw=float(halo_lw), alpha=0.70,
                solid_joinstyle="round", zorder=3.9)
        ax.plot(xc, yc, color="#0f172a", lw=float(edge_lw),
                alpha=0.30 + 0.42 * op, zorder=4)


def _draw_mode_panel(ax, sh, n_blade, cmap, norm, title=None, freq_size=None,
                     blade_clip=True, blade_alpha=0.86, darken=0.30):
    """单个模态的整盘俯视图：盘面云图 + 叶片 + 节径线。

    blade_clip : 叶片按盘面外径裁剪（默认开）。离心叶轮的 blade_geom 半径一直
        铺到叶尖，而盘面云图只到盘缘，两者不等时（本模型 130 vs 112 mm）叶片
        必然露到盘体轮廓之外。开启后叶片母线压在盘缘内侧，视图范围也只框到
        盘缘，不再被叶尖撑大，盘面云图因此占满画幅。
    blade_alpha : 叶片填充不透明度，默认 0.86——留一成底透，使盘面节径形态在
        叶片覆盖区仍可辨。设 1.0 得到完全不透明的叶片面。
    darken : 0~0.85，叶片填充向深蓝灰压深的比例。盘-叶耦合模态下叶片与盘面
        位移同源，同一色标下带内颜色与背景相同、填充被「隐身」。压深一档即
        分离两个语义层，红蓝含义不变（默认 0.30）。
    """
    surf = sh.get("surface") or {}
    n = int(sh["n"])
    rc = 1.0
    r_face = None
    amp_d = float(sh.get("amp_disc", 1.0))
    if surf:
        r = np.asarray(surf["r"], dtype=float)
        W = np.asarray(surf["W"], dtype=float)
        rc = float(np.max(r))
        r_face = rc
        th = np.linspace(0.0, 2.0 * np.pi, 181)
        Rg, Tg = np.meshgrid(r, th, indexing="ij")
        # 按 √α_d 加权：叶片主导模态下盘面几乎不动，若按自身最大值归一化，
        # 会把 1e-15 量级的数值噪声放大成满幅云图。色标固定 ±1 与色条一致。
        _D = amp_d * W[:, None] * np.cos(n * Tg)
        D = np.sign(_D) * np.abs(_D) ** _GAMMA
        ax.pcolormesh(Rg * np.cos(Tg), Rg * np.sin(Tg), D,
                      shading="gouraud", cmap=cmap,
                      vmin=-1.0, vmax=1.0, rasterized=True, zorder=1)
    bg = sh.get("blade_geom") or {}
    br = np.asarray(bg.get("r") or [], dtype=float)
    if br.size and not (blade_clip and r_face):
        # 不裁剪时才需要把视图撑到叶片外径，否则叶片被 set_xlim 裁成半截
        rc = max(rc, float(np.max(br)))
    _blade_wedge(ax, sh, n_blade, cmap, norm,
                 r_clip=(r_face * 0.995 if (blade_clip and r_face) else None),
                 alpha=blade_alpha, darken=darken)
    if n > 0:                       # 节径线：cos(nθ)=0 处共 n 条直径
        for kk in range(n):
            a = (2 * kk + 1) * np.pi / (2 * n)
            ax.plot([-rc * 1.02 * np.cos(a), rc * 1.02 * np.cos(a)],
                    [-rc * 1.02 * np.sin(a), rc * 1.02 * np.sin(a)],
                    color="#0f172a", lw=0.4, ls=(0, (3, 2)), alpha=0.5, zorder=5)
    ax.set_xlim(-rc * 1.08, rc * 1.08)
    ax.set_ylim(-rc * 1.08, rc * 1.08)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_visible(False)
    if freq_size:
        ax.text(0.98, 0.02, "%.0f Hz" % sh["freq"], transform=ax.transAxes,
                fontsize=freq_size, ha="right", va="bottom", color="#111827",
                bbox=dict(boxstyle="round,pad=0.18", fc="white", ec="none", alpha=0.78),
                zorder=6)
    if title:
        ax.set_title(title, fontsize=7.4, pad=4, linespacing=1.4)


def fig_modes_by_order(result, path, k, ncol=3):
    """第 k+1 阶在**全部节径**下的整盘振型（带叶片）。

    按阶次成图是为了把子图做大：9 个节径一组 3×3 排布，每格约 2 英寸，
    叶片与频率才看得清；按「节径×阶次」摊在一页里会缩到 1.3 英寸，细节全糊。
    """
    plt = _setup()
    from matplotlib import cm

    shapes = result.get("shapes") or {}
    nds = sorted((int(x) for x in shapes), key=int)
    nds = [n for n in nds if len(shapes[str(n)]) > k]
    if not nds:
        return None
    n_blade = int((result.get("geometry") or {}).get("blade_count") or 0)
    nrow = int(np.ceil(len(nds) / float(ncol)))
    fig, axes = plt.subplots(nrow, ncol, figsize=(FIG_W, 1.96 * nrow + 0.62),
                             squeeze=False,
                             gridspec_kw={"hspace": 0.40, "wspace": 0.05})
    cmap = plt.get_cmap("coolwarm")
    norm = _norm_unit()

    for idx, n in enumerate(nds):
        ax = axes[idx // ncol][idx % ncol]
        sh = shapes[str(n)][k]
        _draw_mode_panel(ax, sh, n_blade, cmap, norm,
                         title="ND %d \u00b7 %.0f Hz\n\u03b1_d=%.0f%% \u00b7 %s"
                               % (n, sh["freq"], sh.get("alpha_disc", 0) * 100,
                                  sh.get("type", "")))
    for idx in range(len(nds), nrow * ncol):
        axes[idx // ncol][idx % ncol].set_axis_off()

    # 色标单独占一条轴：fig.colorbar(ax=axes) 会挤压/覆盖最后一行子图
    fig.subplots_adjust(left=0.03, right=0.97, top=0.945, bottom=0.085,
                        hspace=0.40, wspace=0.05)
    cax = fig.add_axes([0.22, 0.042, 0.56, 0.016])
    sm = cm.ScalarMappable(norm=norm, cmap=cmap)
    sm.set_array([])
    cb = fig.colorbar(sm, cax=cax, orientation="horizontal")
    cb.set_label("归一化位移：盘面 √α_d·W，叶片 √(1-α_d)·w 各自按峰值归一\n"
                 "（|v|^0.45 增强显示；蓝负 / 红正；叶片沿长度渐变）", fontsize=6.4, labelpad=3)
    cb.ax.tick_params(labelsize=6.2, length=2, pad=1)

    fig.savefig(path, dpi=DPI_PANEL, bbox_inches="tight", pad_inches=0.06)
    plt.close(fig)
    return path


def fig_campbell(result, path):
    plt = _setup()
    camp = result.get("campbell") or {}
    curves = camp.get("curves") or []
    if not curves:
        return None

    rpm = np.asarray(camp["rpm"], dtype=float)
    rpm_max = float(np.max(rpm)) or 1.0
    rpm_rated = float(camp.get("rpm_rated") or result.get("rpm_rated") or 0)

    shown = [c for c in curves if c["mode"] <= 3]      # 只画前三阶，更高阶过于密集
    if not shown:
        return None
    f_max = max(float(np.max(c["f"])) for c in shown) * 1.06

    fig, ax = plt.subplots(figsize=(FIG_W, 3.6))

    # 激励阶次线：低阶 1/2/3 与上下游静子叶片数（EO 经差拍混叠到有效节径）
    for e in camp.get("eo_lines") or []:
        eo = e["eo"]
        if eo * rpm_max / 60.0 > f_max:
            continue
        ax.plot([0, rpm_max], [0, eo * rpm_max / 60.0], color="#c7ced8",
                lw=0.8, ls=(0, (4, 4)), zorder=1)
        # 沿各自射线取不同 x 位置：固定 x 会让低阶射线标签全挤在左下角一点上
        x_lab = rpm_max * min(0.22 + 0.045 * eo, 0.93)
        y_lab = eo * x_lab / 60.0
        if y_lab < f_max * 0.95:
            ax.text(x_lab, y_lab + f_max * 0.012, "EO %d" % eo, fontsize=6.4,
                    color="#9aa5b1", ha="center", va="bottom")

    # 模态曲线：按阶次着色；同阶次不同节径在额定转速下频率重合者合并为一条标注
    palette = ["#1d4ed8", "#0f766e", "#b45309", "#7c3aed", "#be123c", "#0369a1"]
    by_mode = {}
    for c in shown:
        by_mode.setdefault(c["mode"], []).append(c)

    labels = []      # (y_end, color, text)
    for mode in sorted(by_mode):
        lst = sorted(by_mode[mode], key=lambda c: c["nd"])
        groups = []
        for c in lst:
            f_end = c["f"][-1]
            g0 = groups[-1] if groups else None
            if g0 and abs(f_end - g0["f_end"]) / max(g0["f_end"], 1.0) < 0.015:
                g0["nds"].append(c["nd"])
            else:
                groups.append({"f_end": f_end, "nds": [c["nd"]], "c": c})
        for gp in groups:
            c = gp["c"]
            col = palette[mode % len(palette)]
            ax.plot(rpm, c["f"], color=col, lw=1.5 if mode <= 2 else 1.0,
                    alpha=0.92 if mode <= 2 else 0.6, zorder=2)
            nds = gp["nds"]
            tag = ("ND %d–%d" % (nds[0], nds[-1])) if len(nds) > 1 else ("ND %d" % nds[0])
            labels.append((gp["f_end"], col, "%d 阶 %s" % (mode, tag)))

    # 右侧标注：先纵向推挤去重叠，再画引线（否则曲线密集处文字叠在一起）
    # gap 要按字号反推：6.5 pt 文本在 3.6 in 高、f_max 量程下约合 0.045 f_max，
    # 取 0.033 会让相邻两行标签仍然压在一起。
    ys = _spread([y for y, _, _ in labels], f_max * 0.052)
    x_lab = rpm_max * 1.035
    for (y0, col, txt), yv in zip(labels, ys):
        yv = min(max(yv, f_max * 0.02), f_max * 0.985)   # 越界夹回，不丢标签
        if abs(yv - y0) > f_max * 0.004:
            ax.plot([rpm_max, x_lab], [y0, yv], color=col, lw=0.5,
                    alpha=0.45, zorder=2)
        ax.text(x_lab, yv, txt, fontsize=6.5, color=col, va="center")

    # 额定转速
    if rpm_rated:
        ax.axvline(rpm_rated, color="#64748b", lw=0.9, ls="-.", zorder=1)
        ax.text(rpm_rated, f_max * 0.02, " 额定 %d" % round(rpm_rated),
                fontsize=6.8, color="#64748b", rotation=90, va="bottom")

    # 共振点
    res = result.get("resonance") or []
    if res:
        ax.scatter([d["rpm"] for d in res], [d["freq"] for d in res],
                   s=12, c="#dc2626", zorder=4, linewidths=0, label="共振交点")

    ax.set_xlim(0, rpm_max * 1.30)
    ax.set_ylim(0, f_max)
    ax.set_xlabel("转速 / (r/min)")
    ax.set_ylabel("频率 / Hz")
    ax.grid(True, color="#eef2f7", lw=0.7)
    ax.set_axisbelow(True)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    if res:
        ax.legend(loc="upper left", fontsize=7, frameon=False)

    fig.tight_layout()
    fig.savefig(path, dpi=DPI, bbox_inches="tight", pad_inches=0.06)
    plt.close(fig)
    return path


# --------------------------------------------------------------------------
def render_all(result, outdir):
    """生成全部插图，返回 [{"key","path","caption","width"}]（按报告出现顺序）。"""
    if not available():
        return []
    try:
        os.makedirs(outdir, exist_ok=True)
    except Exception:
        return []

    jobs = [
        ("shape_meridional", fig_meridional, "子午剖面振型"),
        ("shape_circum", fig_circumferential, "各节径整盘振型"),
        ("campbell", fig_campbell, "坎贝尔图"),
    ]
    # 全部阶次 × 全部节径的整盘振型：每阶一张，ND 0..nd_max 按 3 列排布
    nd_max = int((result.get("blisk") or {}).get("nd_max", 0))
    shapes = result.get("shapes") or {}
    n_mode = max((len(v) for v in shapes.values()), default=0)
    for ki in range(n_mode):
        jobs.insert(2 + ki, (
            "shape_order_%d" % (ki + 1),
            (lambda kk: (lambda r, p: fig_modes_by_order(r, p, kk)))(ki),
            "整盘振型 第 %d 阶（ND 0-%d 全部节径）" % (ki + 1, nd_max),
        ))
    out = []
    for key, fn, cap in jobs:
        path = os.path.join(outdir, key + ".png")
        try:
            got = fn(result, path)
        except Exception as exc:      # 单张图失败不影响其余图与报告
            out.append({"key": key, "path": None, "caption": cap,
                        "error": "%s: %s" % (type(exc).__name__, exc)})
            continue
        if got and os.path.isfile(got) and os.path.getsize(got) > 0:
            out.append({"key": key, "path": got, "caption": cap})
        else:
            out.append({"key": key, "path": None, "caption": cap,
                        "error": "无可用振型数据"})
    return out
