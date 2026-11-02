"""后处理层：坎贝尔扫描、共振交点、频率分离裕度、行波分裂、耦合筛查、不确定度。"""
from __future__ import annotations

import math

import numpy as np

from .model import TWO_PI, BladeGeometry, BladeModel, MaterialProps

BETA_L = np.array([1.875104068711961, 4.694091132974175, 7.854757438237613,
                   10.995540734875467, 14.137168391046471, 17.278759532088236,
                   20.42035225104124, 23.561944901923447])


def analytical_cantilever(E: float, rho: float, A: float, I: float, L: float,
                          n: int = 8) -> np.ndarray:
    """等截面悬臂梁弯曲频率解析解 f_n = (βL)²/(2π) · sqrt(EI/(ρAL⁴))。"""
    base = math.sqrt(E * I / (rho * A * L ** 4)) / TWO_PI
    return base * BETA_L[:n] ** 2


# --------------------------------------------------------------------------
# 坎贝尔扫描与共振
# --------------------------------------------------------------------------

def campbell(model: BladeModel, rpm_min: float, rpm_max: float,
             eos: list[int], n_modes: int = 4, n_scan: int = 81) -> dict:
    speeds = np.linspace(rpm_min, rpm_max, n_scan)
    freqs = np.zeros((n_scan, n_modes))
    for i, n in enumerate(speeds):
        freqs[i] = model.solve(float(n), n_modes)["freqs"]

    # 交点：解 f_m(n) = EO·n/60，在扫描网格上找变号区间后二分细化
    roots = []
    for m in range(n_modes):
        for eo in eos:
            g = freqs[:, m] - eo * speeds / 60.0
            for i in range(n_scan - 1):
                if g[i] == 0.0:
                    roots.append((m, eo, float(speeds[i])))
                    continue
                if g[i] * g[i + 1] < 0:
                    lo, hi = float(speeds[i]), float(speeds[i + 1])
                    glo = g[i]
                    for _ in range(60):
                        mid = 0.5 * (lo + hi)
                        fm = model.solve(mid, n_modes)["freqs"][m]
                        gm = fm - eo * mid / 60.0
                        if abs(hi - lo) < 1e-9 * max(1.0, hi):
                            break
                        if glo * gm <= 0:
                            hi = mid
                        else:
                            lo, glo = mid, gm
                    roots.append((m, eo, 0.5 * (lo + hi)))

    seen = set()
    unique = []
    for m, eo, n in roots:
        key = (m, eo, round(n, 3))
        if key in seen:
            continue
        seen.add(key)
        unique.append((m, eo, n))
    unique.sort(key=lambda t: t[2])

    intersections = []
    for m, eo, n in unique:
        f = float(np.interp(n, speeds, freqs[:, m]))
        intersections.append({
            "mode": m + 1,
            "eo": eo,
            "rpm": n,
            "ratio": n / rpm_max * 100.0 if rpm_max else 0.0,
            "freq": f,
            "in_range": True,
        })

    covered = {(i["mode"], i["eo"]) for i in intersections}
    missing = [{"mode": m + 1, "eo": eo} for m in range(n_modes) for eo in eos
               if (m + 1, eo) not in covered]

    return {
        "speeds": speeds.tolist(),
        "freqs": freqs.tolist(),
        "intersections": intersections,
        "no_intersection": missing,
        "eos": list(eos),
    }


def fsm_table(model: BladeModel, rpm: float, eos: list[int],
              n_modes: int = 4, limit: float = 5.0) -> dict:
    """额定转速下的频率分离裕度 FSM = |f_exc − f_n| / f_n。"""
    res = model.solve(rpm, n_modes)
    freqs = res["freqs"]
    rows = []
    for m, f in enumerate(freqs):
        best = None
        per_eo = []
        for eo in eos:
            fexc = eo * rpm / 60.0
            val = abs(fexc - f) / f * 100.0
            per_eo.append({"eo": eo, "f_exc": fexc, "fsm": val})
            if best is None or val < best["fsm"]:
                best = {"eo": eo, "f_exc": fexc, "fsm": val}
        rows.append({
            "mode": m + 1,
            "freq": float(f),
            "critical_eo": best["eo"] if best else None,
            "f_exc": best["f_exc"] if best else None,
            "fsm": best["fsm"] if best else None,
            "pass": bool(best and best["fsm"] >= limit),
            "per_eo": per_eo,
        })
    worst = min((r["fsm"] for r in rows if r["fsm"] is not None), default=None)
    return {"rows": rows, "limit": limit, "worst": worst,
            "pass": bool(worst is not None and worst >= limit)}


def danger_zones(camp: dict, limit: float = 5.0, min_width: float = 1.0) -> list[dict]:
    """扫描网格上裕度不足的连续转速区间。"""
    speeds = np.array(camp["speeds"])
    freqs = np.array(camp["freqs"])
    eos = camp["eos"]
    bad = np.zeros(len(speeds), dtype=bool)
    detail = [[] for _ in range(len(speeds))]
    for i, n in enumerate(speeds):
        for m in range(freqs.shape[1]):
            for eo in eos:
                f = freqs[i, m]
                if f <= 0:
                    continue
                val = abs(eo * n / 60.0 - f) / f * 100.0
                if val < limit:
                    bad[i] = True
                    detail[i].append({"mode": m + 1, "eo": eo, "fsm": val})
    zones = []
    i = 0
    while i < len(speeds):
        if bad[i]:
            j = i
            while j + 1 < len(speeds) and bad[j + 1]:
                j += 1
            lo, hi = float(speeds[i]), float(speeds[j])
            if hi - lo >= min_width or i == j:
                modes = sorted({(d["mode"], d["eo"]) for k in range(i, j + 1) for d in detail[k]})
                zones.append({
                    "rpm_lo": lo, "rpm_hi": hi,
                    "width": hi - lo,
                    "critical": [{"mode": a, "eo": b} for a, b in modes],
                })
            i = j + 1
        else:
            i += 1
    return zones


# --------------------------------------------------------------------------
# 循环对称：节径与行波
# --------------------------------------------------------------------------

def nodal_diameters(model: BladeModel, rpm: float, n_modes: int = 3) -> dict:
    """给定节径数得到一族模态，并在静止坐标系中分裂为前行波 / 后行波。

    f_FW = f0 + ND·n/60，f_BW = f0 − ND·n/60。忽略分裂会漏掉后行波的低转速共振点。
    """
    res = model.solve(rpm, n_modes)
    freqs = res["freqs"]
    n_blade = model.geo.blade_count
    rev = rpm / 60.0
    nd_max = n_blade // 2
    rows = []
    for nd in range(nd_max + 1):
        for m, f in enumerate(freqs):
            rows.append({
                "nd": nd,
                "mode": m + 1,
                "f0": float(f),
                "f_fw": float(f + nd * rev),
                "f_bw": float(f - nd * rev),
                "split": float(2 * nd * rev),
            })
    return {
        "rows": rows,
        "nd_max": nd_max,
        "sector_angle_deg": math.degrees(model.geo.sector_angle),
        "rev_hz": rev,
    }


# --------------------------------------------------------------------------
# 叶片-轮盘耦合筛查（等效圆环模型）
# --------------------------------------------------------------------------

def disk_ring_freqs(radius: float, thickness: float, E: float, rho: float,
                    nd_max: int) -> dict[int, float]:
    """薄环面内弯曲（非伸长）模态的经典解，用于轮盘族频率的等效筛查。

    f_m = m(m²−1) / (2π·sqrt(m²+1)) · sqrt(E h² / (12 ρ R⁴))
    """
    out: dict[int, float] = {}
    for m in range(2, nd_max + 1):
        coef = m * (m * m - 1) / (TWO_PI * math.sqrt(m * m + 1))
        out[m] = coef * math.sqrt(E * thickness ** 2 / (12.0 * rho * radius ** 4))
    return out


def coupling_screen(model: BladeModel, n_modes: int = 4,
                    threshold: float = 0.10) -> dict:
    geo = model.geo
    disk_r = geo.root_radius
    disk_h = max(0.02, 0.35 * geo.span)
    nd_max = geo.blade_count // 2
    disk = disk_ring_freqs(disk_r, disk_h, model.mat.E, model.mat.rho, nd_max)
    blade = model.solve(0.0, n_modes)["freqs"]
    pairs = []
    for m, fb in enumerate(blade):
        for nd, fd in disk.items():
            gap = abs(fd - fb) / fb
            if gap < threshold:
                pairs.append({
                    "mode": m + 1, "nd": nd,
                    "blade": float(fb), "disk": float(fd),
                    "gap": float(gap * 100),
                })
    pairs.sort(key=lambda p: p["gap"])
    return {
        "model": "等效薄环面内弯曲模态（筛查用）",
        "disk_radius": disk_r,
        "disk_thickness": disk_h,
        "pairs": pairs,
        "threshold": threshold * 100,
        "blade_freqs": [float(f) for f in blade],
        "disk_freqs": [{"nd": nd, "f": float(f)} for nd, f in sorted(disk.items())],
    }


# --------------------------------------------------------------------------
# 不确定度传播与敏感性
# --------------------------------------------------------------------------

def sensitivity(model: BladeModel, rpm: float, n_elem_small: int | None = None) -> list[dict]:
    """一阶相对敏感度 d ln f1 / d ln x，用中心差分在确定性模型上计算。"""
    geo, mat = model.geo, model.mat
    base = model.solve(rpm, 2)["freqs"][0]
    out = []

    def rebuild(**kw):
        g = BladeGeometry(
            blade_count=geo.blade_count,
            root_radius=kw.get("root_radius", geo.root_radius),
            tip_radius=kw.get("tip_radius", geo.tip_radius),
            chord_root=kw.get("chord_root", geo.chord_root),
            chord_tip=kw.get("chord_tip", geo.chord_tip),
            thick_root=kw.get("thick_root", geo.thick_root),
            thick_tip=kw.get("thick_tip", geo.thick_tip),
        )
        m = MaterialProps(
            E=kw.get("E", mat.E), rho=kw.get("rho", mat.rho),
            nu=mat.nu, damping=mat.damping,
        )
        return BladeModel(g, m, model.n_elem)

    for key, label in (("E", "弹性模量"), ("rho", "密度"),
                       ("thick_root", "叶根厚度"), ("thick_tip", "叶尖厚度"),
                       ("chord_root", "叶根弦长")):
        h = 0.01
        cur = getattr(mat, key, None) if hasattr(mat, key) else getattr(geo, key)
        f_plus = rebuild(**{key: cur * (1 + h)}).solve(rpm, 2)["freqs"][0]
        f_minus = rebuild(**{key: cur * (1 - h)}).solve(rpm, 2)["freqs"][0]
        dlnf = math.log(f_plus / f_minus) / (2 * h)
        out.append({"key": key, "label": label, "sensitivity": float(dlnf),
                    "f1": base})
    out.sort(key=lambda r: -abs(r["sensitivity"]))
    return out


def monte_carlo(model: BladeModel, rpm: float, n_samples: int = 120,
                seed: int = 20261027) -> dict:
    """材料与几何分散性的蒙特卡洛传播，输出分位数而非单点值。"""
    rng = np.random.default_rng(seed)
    geo, mat = model.geo, model.mat
    f1 = np.zeros(n_samples)
    f2 = np.zeros(n_samples)
    sigma_root = np.zeros(n_samples)
    n_elem = min(model.n_elem, 40)
    for i in range(n_samples):
        E = mat.E * (1.0 + rng.normal(0.0, 0.03))
        rho = mat.rho * (1.0 + rng.normal(0.0, 0.005))
        tr = geo.thick_root * (1.0 + rng.normal(0.0, 0.02))
        tt = geo.thick_tip * (1.0 + rng.normal(0.0, 0.02))
        g = BladeGeometry(geo.blade_count, geo.root_radius, geo.tip_radius,
                          geo.chord_root, geo.chord_tip, tr, tt)
        m = MaterialProps(E=E, rho=rho, nu=mat.nu, damping=mat.damping)
        bm = BladeModel(g, m, n_elem)
        r = bm.solve(rpm, 2)
        f1[i] = r["freqs"][0]
        f2[i] = r["freqs"][1]
        sigma_root[i] = bm.root_stress(rpm)

    def pct(a):
        return {
            "mean": float(np.mean(a)),
            "std": float(np.std(a, ddof=1)),
            "p05": float(np.percentile(a, 5)),
            "p50": float(np.percentile(a, 50)),
            "p95": float(np.percentile(a, 95)),
            "cov": float(np.std(a, ddof=1) / np.mean(a)),
        }

    return {
        "n_samples": n_samples,
        "f1": pct(f1), "f2": pct(f2), "sigma_root": pct(sigma_root),
        "assumption": "E ~ N(·,3%)，ρ ~ N(·,0.5%)，叶根/叶尖厚度 ~ N(·,2%)",
    }
