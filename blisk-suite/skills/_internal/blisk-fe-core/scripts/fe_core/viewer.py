"""结果数据导出与推送：把 FE 结果变成前端 / 插图都能吃的 JSON。

设计边界（与用户要求一致）：

* 本模块**只搬数据**，不画图、不下结论；
* 两个上层技能算完后调 `push()` 把中间数据与结果按"消息"推给独立前端项目
  `blisk-viewer`（HTTP POST `/api/push`），前端没起时自动落盘，前端仍可事后加载；
* 前端（`blisk-viewer`）与技能完全独立：技能不实现任何 Web 服务，
  只做一次 4 s 超时的 POST，失败即静默（不影响求解与报告）。

数据口径（前端契约，见 `blisk-viewer/README.md`）：

    mesh   {sectors, angle_deg, nodes[[x,y,z]mm], tris[[i,j,k]], bounds, n_node, n_elem}
    case   {key, name, rpm, vm[], ur[], umag[], metrics{n_node}}
    chart  {rpm_rated, band[lo,hi], branches, excitations, fsm, crossings, verdict}
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

import numpy as np

_TET_FACES = ((0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2))
_HEX_FACES = ((0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1),
              (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0))
_TET_CODES = {3: 4, 6: 10}          # tetra4 / tetra10
_HEX_CODES = {1: 8, 4: 20}          # hexa8 / hexa20


def surface(frd):
    """从 .frd 的体单元提取外表面三角面片。

    C3D10 取 4 个角点、C3D20 取 8 个角点；四面体 4 个面、六面体 6 个面，
    只保留**出现一次**的面（相邻单元共享的内部面出现两次→丢掉），
    得到闭合外表面。返回 (tris, n_node, n_elem)，tris 为节点数组下标。
    """
    n_node = frd.node_ids.size
    faces = {}
    n_elem = 0
    for code, conn in frd.elements:
        conn = np.asarray(conn, dtype=np.int64)
        if code in _TET_CODES:
            corners = conn[:, :4]
            local = _TET_FACES
            n_elem += corners.shape[0]
        elif code in _HEX_CODES:
            corners = conn[:, :8]
            local = _HEX_FACES
            n_elem += corners.shape[0]
        else:
            continue
        for el in corners:
            for f in local:
                key = tuple(sorted(int(el[i]) for i in f))
                faces[key] = faces.get(key, 0) + 1
    idx = np.searchsorted(frd.node_ids, np.array([k[0] for k in faces], dtype=np.int64))
    ids = frd.node_ids
    tris = []
    for key, cnt in faces.items():
        if cnt != 1:
            continue
        i, j, k = (int(np.searchsorted(ids, x)) for x in key)
        tris.append((i, j, k))
    return tris, n_node, n_elem


def mesh_payload(frd, sectors: int, angle_deg: float, scale: float = 1e3) -> dict:
    """网格载荷（坐标折成 mm、保留 3 位小数）。"""
    pts = np.round(np.asarray(frd.points, dtype=float) * scale, 3)
    tris, n_node, n_elem = surface(frd)
    r = np.hypot(pts[:, 0], pts[:, 1])
    return {
        "sectors": int(sectors), "angle_deg": float(angle_deg),
        "nodes": pts.tolist(), "tris": [list(t) for t in tris],
        "n_node": int(n_node), "n_elem": int(n_elem),
        "bounds": {"r_min": float(r.min()), "r_max": float(r.max()),
                   "z_min": float(pts[:, 2].min()), "z_max": float(pts[:, 2].max())},
    }


def fields(frd, step: int = None) -> dict:
    """按节点号对齐的场量（MPa / mm）：vm、ur（径向）、umag。"""
    out = {}
    try:
        s = frd.find("STRESS", step=step)
        from . import results
        vm = results.von_mises(np.asarray(s.values[:, :6], dtype=float))
        out["vm"] = ("STRESS", s.node_ids, np.round(vm / 1e6, 2))
    except Exception:
        pass
    try:
        d = frd.find("DISP", step=step)
        u = np.asarray(d.values[:, :3], dtype=float)
        p = frd.node_coords(d.node_ids)
        r = np.hypot(p[:, 0], p[:, 1])
        r[r == 0] = 1.0
        ur = (u[:, 0] * p[:, 0] + u[:, 1] * p[:, 1]) / r
        umag = np.linalg.norm(u, axis=1)
        out["ur"] = ("DISP", d.node_ids, np.round(ur * 1e3, 4))
        out["umag"] = ("DISP", d.node_ids, np.round(umag * 1e3, 4))
    except Exception:
        pass
    return out


def align(values, node_ids, target_ids) -> list:
    """把稀疏节点值按目标节点号表对齐（缺号填 NaN → JSON 用 null）。"""
    idx = np.searchsorted(np.asarray(node_ids), np.asarray(target_ids))
    idx = np.clip(idx, 0, len(node_ids) - 1)
    ok = np.asarray(node_ids)[idx] == np.asarray(target_ids)
    vals = np.where(ok, np.asarray(values)[idx], np.nan)
    return [None if (v != v) else float(v) for v in vals]


def case_payload(frd, key: str, name: str, rpm, metrics: dict = None) -> dict:
    """单个工况的场量载荷（与 mesh 的 nodes 顺序一一对应）。"""
    f = fields(frd)
    data = {"key": key, "name": name, "rpm": rpm,
            "n_node": int(frd.node_ids.size),
            "metrics": {k: (None if v is None else float(v)) for k, v in (metrics or {}).items()}}
    for field in ("vm", "ur", "umag"):
        if field in f:
            data[field] = align(f[field][2], f[field][1], frd.node_ids)
        else:
            data[field] = [None] * data["n_node"]
    return data


def chart_payload(**kw) -> dict:
    """振动图表载荷：分支频率、激励阶次、FSM 行、共振交点、结论。"""
    return kw


def push(url: str, payload: dict, dump_dir: str = None, timeout: float = 4.0) -> bool:
    """POST 到前端 `/api/push`；失败则落盘到 `dump_dir`（前端可离线加载）。

    返回值只用于日志：True=前端收到了，False=已落盘/跳过（求解不受影响）。
    """
    msg = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "payload": payload}
    ok = False
    if url:
        body = json.dumps(msg, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url.rstrip("/") + "/api/push", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                ok = 200 <= resp.status < 300
        except (urllib.error.URLError, OSError, ValueError):
            ok = False
    if not ok and dump_dir:
        try:
            os.makedirs(dump_dir, exist_ok=True)
            path = os.path.join(dump_dir, "state_%s.json" % payload.get("project", "x"))
            state = {}
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as fh:
                    state = json.load(fh)
            state.setdefault("messages", []).append(msg)
            state["updated"] = msg["ts"]
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False)
        except Exception:
            pass
    return ok


def default_dump_dir() -> str:
    """相对定位前端数据目录：先找包内 `blisk-viewer/data`，再找工作区同级。

    交付包布局：`<包>/skills/_internal/blisk-fe-core/scripts/fe_core` → `<包>/blisk-viewer/data`；
    开发布局：`<工作区>/blisk-suite/skills/...` + `<工作区>/blisk-viewer/data`。
    两处都没有就退回包根下的 `viewer_data/`。
    """
    here = os.path.dirname(os.path.realpath(os.path.abspath(__file__)))
    anc = []
    p = here
    for _ in range(6):
        p = os.path.dirname(p)
        anc.append(p)
    # anc = [scripts, blisk-fe-core, _internal, skills, 包根, 工作区]
    for a in anc:
        cand = os.path.join(a, "blisk-viewer", "data")
        if os.path.isdir(os.path.dirname(cand)):
            return cand
    pkg = anc[4] if len(anc) > 4 else anc[-1]
    return os.path.join(pkg, "viewer_data")


def probe(url: str, timeout: float = 0.6) -> bool:
    """探测前端是否存活（只打一次 `/api/health`，失败不抛）。"""
    if not url:
        return False
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/health", timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def resolve_url(explicit: str = None, timeout: float = 0.6) -> str:
    """定位可用的前端 URL：显式参数 → 环境变量 `BLISK_VIEWER` → 本机自动探测。

    显式值或环境变量写 `auto` 时跳过直接使用，改为自动探测。
    自动探测只打 `127.0.0.1`（端口取 `BLISK_VIEWER_PORT`，缺省 8123），
    没起前端就返回空串，调用方照常落盘、不影响求解与报告。
    """
    for url in (explicit, os.environ.get("BLISK_VIEWER")):
        if url and url.strip() and url.strip().lower() != "auto":
            return url.strip()
    try:
        port = int(os.environ.get("BLISK_VIEWER_PORT") or 8123)
    except ValueError:
        port = 8123
    url = "http://127.0.0.1:%d" % port
    return url if probe(url, timeout=timeout) else ""
