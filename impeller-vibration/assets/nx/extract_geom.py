# -*- coding: utf-8 -*-
# NX journal template -- run by run_journal.exe (NX 11 / Python 2.7).
# Placeholders __PRT__ __XTOUT__ __JSONOUT__ __LOGFILE__ are replaced by nx_bridge.py.
# All paths handed in are pure ASCII: the caller copies the part to a temp dir first.
#
# Verified APIs on NX 11.0.0.33 (do NOT change without re-testing):
#   ufs.Modeling.AskFaceData(face_tag)
#       -> (type, point[3], dir[3], box[6], radius, rad_data, norm_dir)
#          face type: 16=cylinder 17=cone 18=sphere 19=torus 22=plane 23=blend 43=bsurface
#   ufs.ModlGeneral.AskBoundingBox(body_tag)
#       -> [xmin, ymin, zmin, xmax, ymax, zmax]
#   ufs.Ps.ExportData(list_of_body_tags, out_path)
#       -> writes a Parasolid transmit file with FORMAT=text
import NXOpen
import NXOpen.UF as UF
import os
import json
import glob
import traceback

PRT = r"__PRT__"
XTOUT = r"__XTOUT__"
JSONOUT = r"__JSONOUT__"
LOG = r"__LOGFILE__"

fp = open(LOG, "w")


def w(s):
    fp.write(str(s) + "\n")
    fp.flush()


FTYPE_NAME = {
    16: "cylinder", 17: "cone", 18: "sphere", 19: "torus",
    20: "extruded", 22: "plane", 23: "blend", 43: "bsurface",
    65: "offset", 66: "foreign", 67: "convergent",
}


def main():
    session = NXOpen.Session.GetSession()
    session.Parts.OpenDisplay(PRT)
    work = session.Parts.Work
    ufs = UF.UFSession.GetUFSession()
    bodies = [b for b in work.Bodies]
    w("part=%s bodies=%d unit_code=%s" % (work.Leaf, len(bodies), str(work.PartUnits)))
    if not bodies:
        raise Exception("no solid body in part")

    xt_ok = False
    for f in glob.glob(XTOUT):
        try:
            os.remove(f)
        except Exception:
            pass
    try:
        ufs.Ps.ExportData([b.Tag for b in bodies], XTOUT)
        xt_ok = os.path.exists(XTOUT)
        w("xt exported=%s size=%d" % (str(xt_ok), os.path.getsize(XTOUT) if xt_ok else 0))
    except Exception as ex:
        w("xt export FAIL: %s" % repr(ex))

    bbox = None
    try:
        bbox = [round(float(v), 6) for v in ufs.ModlGeneral.AskBoundingBox(bodies[0].Tag)]
        w("bbox=%s" % str(bbox))
    except Exception as ex:
        w("bbox FAIL: %s" % repr(ex))

    cyls, planes, others = [], [], {}
    for body in bodies:
        for face in body.GetFaces():
            try:
                d = ufs.Modeling.AskFaceData(face.Tag)
            except Exception:
                others["askfail"] = others.get("askfail", 0) + 1
                continue
            ftype = int(d[0])
            dr = [round(float(v), 6) for v in d[2]]
            rad = float(d[4])
            rec = {"tag": int(face.Tag), "type": ftype,
                   "type_name": FTYPE_NAME.get(ftype, str(ftype)),
                   "point": [round(float(v), 6) for v in d[1]],
                   "dir": dr, "radius": round(rad, 6)}
            if ftype == 16:
                cyls.append(rec)
            elif ftype == 22:
                planes.append(rec)
            else:
                nm = FTYPE_NAME.get(ftype, str(ftype))
                others[nm] = others.get(nm, 0) + 1

    w("cyl=%d plane=%d others=%s" % (len(cyls), len(planes), str(others)))
    radii = sorted(set(round(c["radius"], 4) for c in cyls if c["radius"] > 1e-9))
    w("cylinder radii: %s" % str(radii))

    # Rotational axis: one direction starts exactly at 0 while the other two
    # are symmetric about 0 (bbox = [0, -R, -R, L, R, R]).  "spans[i]==max" is
    # NOT a valid test -- for a thin disk the axial span is the *shortest*.
    axis = None
    if bbox:
        spans = [bbox[3] - bbox[0], bbox[4] - bbox[1], bbox[5] - bbox[2]]
        w("spans=%s" % str([round(s, 4) for s in spans]))
        for i in (0, 1, 2):
            o1, o2 = [j for j in (0, 1, 2) if j != i]
            if (abs(bbox[i]) < 1e-6
                    and abs(bbox[o1] + bbox[o1 + 3]) < 1e-6
                    and abs(bbox[o2] + bbox[o2 + 3]) < 1e-6):
                axis = "XYZ"[i]
                break
        w("axis=%s" % str(axis))

    axial_len, outer_r = None, None
    if bbox and axis:
        a = "XYZ".index(axis)
        axial_len = bbox[a + 3] - bbox[a]
        o1, o2 = [j for j in (0, 1, 2) if j != a]
        outer_r = max(abs(bbox[o1]), abs(bbox[o1 + 3]),
                      abs(bbox[o2]), abs(bbox[o2 + 3]))

    # 轴孔：只认"轴线上的"圆柱面。偏心孔（螺栓孔/油孔）的 axis point 在
    # 横向上不为零，不能当成轴孔 —— 否则会把 2 mm 的偏心孔报成孔径。
    on_axis_r = []
    if axis:
        a = "XYZ".index(axis)
        for c in cyls:
            lateral = [c["point"][j] for j in (0, 1, 2) if j != a]
            if max(abs(v) for v in lateral) < 1e-3:
                on_axis_r.append(c["radius"])
    w("on-axis radii=%s" % str(sorted(on_axis_r)))

    out = {
        "ok": True,
        "part_name": work.Leaf,
        "unit_code": str(work.PartUnits),
        "rotational_axis": axis,
        "bbox_mm": bbox,
        "outer_radius_mm": round(outer_r, 4) if outer_r else None,
        "axial_length_mm": round(axial_len, 4) if axial_len else None,
        "bore_radius_mm": (min(on_axis_r) if on_axis_r
                           else (radii[0] if radii else None)),
        "cylinder_radii_mm": radii,
        "on_axis_cylinder_radii_mm": sorted(on_axis_r),
        "cylinders": cyls,
        "planes": planes,
        "other_faces": others,
        "xt_file": XTOUT if xt_ok else None,
        "nx_version": str(os.environ.get("UGII_BASE_DIR", "")),
    }
    f = open(JSONOUT, "w")
    json.dump(out, f, indent=1)
    f.close()
    w("JSON=%s" % JSONOUT)
    w("=== done ===")
    fp.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as ex:
        try:
            w("[EXC] %s" % repr(ex))
            w(traceback.format_exc())
            try:
                f = open(JSONOUT, "w")
                json.dump({"ok": False, "error": str(ex)}, f)
                f.close()
            except Exception:
                pass
            fp.close()
        except Exception:
            pass
