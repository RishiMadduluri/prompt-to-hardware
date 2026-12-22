"""Stage 4: verification gates on the CAD.

- DFM (FDM printing): validity, watertight, build volume, best of 6 orientations by
  support-needing overhang area, minimum wall thickness by inward ray casting, mass.
- Interference: pairwise solid intersections of the assembly over the range of motion;
  the first finger-finger contact sets the closing joint limit.
- Strength: beam check of the weakest section of the proximal phalanx at servo stall.
Every check returns numbers with margins so a repair step (rules or an LLM) can act on them.
"""
from __future__ import annotations

import math

import numpy as np
import trimesh

from .render import to_mesh
from .cad import BEVEL
from .sizing import CATALOG

OVERHANG_DEG = 45.0
MIN_WALL = 0.8       # mm, two 0.4 mm perimeters
PLA_ALLOW_MPA = 25.0  # conservative in-plane allowable for printed PLA (assumption)
INFILL_MASS_FACTOR = 0.55  # printed mass / solid mass at ~4 walls + 20-30% infill (rough)

ORIENTS = {"+z": np.eye(3)}


def _rotations():
    r = {}
    for name, (axis, ang) in {"as-modelled": ((1, 0, 0), 0), "x+90": ((1, 0, 0), 90), "x-90": ((1, 0, 0), -90),
                              "y+90": ((0, 1, 0), 90), "y-90": ((0, 1, 0), -90), "x180": ((1, 0, 0), 180)}.items():
        r[name] = trimesh.transformations.rotation_matrix(math.radians(ang), axis)
    return r


def overhang_area(mesh: trimesh.Trimesh):
    zmin = mesh.bounds[0, 2]
    n = mesh.face_normals
    cz = mesh.triangles_center[:, 2]
    down = n[:, 2] < -math.cos(math.radians(OVERHANG_DEG))
    on_bed = cz < zmin + 0.2
    return float(mesh.area_faces[down & ~on_bed].sum()), float(mesh.area_faces[down & on_bed].sum())


def min_wall(mesh: trimesh.Trimesh, n=3000, seed=0):
    rng = np.random.default_rng(seed)
    pts, fid = trimesh.sample.sample_surface(mesh, n, seed=int(rng.integers(1 << 31)))
    dirs = -mesh.face_normals[fid]
    origins = pts + dirs * 1e-3
    loc, idx_ray, _ = mesh.ray.intersects_location(origins, dirs, multiple_hits=False)
    th = np.full(n, np.inf)
    th[idx_ray] = np.linalg.norm(loc - origins[idx_ray], axis=1)
    th = th[np.isfinite(th)]
    return float(np.percentile(th, 1)), float((th < MIN_WALL).mean()), th


def dfm_part(name, shape, bed=(220, 220, 250), material="PLA"):
    m = to_mesh(shape, 0.05)
    res = {"part": name, "valid_brep": bool(shape.is_valid), "solids": len(shape.solids()),
           "watertight": bool(m.is_watertight)}
    best = None
    for oname, R in _rotations().items():
        mm = m.copy()
        mm.apply_transform(R)
        oh, bed_area = overhang_area(mm)
        ext = mm.extents
        fits = bool(np.all(np.sort(ext[:2]) <= np.sort(bed[:2])) and ext[2] <= bed[2])
        cand = (not fits, oh, -bed_area, oname, ext)
        if best is None or cand < best:
            best = cand
    res.update({"orientation": best[3], "overhang_mm2": round(best[1], 1), "bed_contact_mm2": round(-best[2], 1),
                "fits_bed": not best[0], "extents_mm": [round(v, 1) for v in best[4]]})
    p1, frac_thin, _ = min_wall(m)
    res.update({"wall_p1_mm": round(p1, 2), "frac_below_min_wall": round(frac_thin, 4)})
    dens = CATALOG["materials"][material]["density_g_cm3"]
    res["solid_mass_g"] = round(shape.volume / 1000 * dens, 2)
    res["printed_mass_g_est"] = round(res["solid_mass_g"] * INFILL_MASS_FACTOR, 2)
    fails = []
    if not res["valid_brep"] or res["solids"] != 1:
        fails.append("invalid or multi-solid B-rep")
    if not res["watertight"]:
        fails.append("mesh not watertight")
    if not res["fits_bed"]:
        fails.append("does not fit the build volume")
    if res["frac_below_min_wall"] > 0.02:
        fails.append(f"{100*res['frac_below_min_wall']:.1f}% of sampled walls thinner than {MIN_WALL} mm")
    res["pass"] = not fails
    res["fails"] = fails
    return res


def interference(assembly_fn, d, angles, allowed=()):
    """Return per-pair worst overlap and the first angle each pair collides."""
    out = {}
    for ang in angles:
        asm = assembly_fn(d, ang)
        names = [n for n in asm]
        boxes = {n: asm[n][0].bounding_box() for n in names}
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                if (a, b) in allowed or (b, a) in allowed:
                    continue
                ba, bb = boxes[a], boxes[b]
                if (ba.max.X < bb.min.X or bb.max.X < ba.min.X or ba.max.Y < bb.min.Y or bb.max.Y < ba.min.Y
                        or ba.max.Z < bb.min.Z or bb.max.Z < ba.min.Z):
                    continue
                try:
                    v = (asm[a][0] & asm[b][0]).volume
                except Exception:
                    v = float("inf")   # the boolean failed: count it as an overlap, never as clear
                if v > 1.0:   # mm^3; ignore tessellation-level slivers
                    rec = out.setdefault(f"{a}|{b}", {"first_deg": ang, "max_mm3": 0.0})
                    rec["max_mm3"] = max(rec["max_mm3"], round(v, 1))
    return out


def strength_proximal(d):
    """Bending stress at the fork root of the proximal under the servo's stall torque."""
    tau = d.servo_stall_nm * (2 if d.spec.get("differential_abduction") else 1)
    arm_tip = (d.L1 + d.L2) / 1000
    F = tau / arm_tip                                   # worst case: all torque reacted at the tip
    z_root = d.L1 - d.T / 2 - d.clearance - 0.5
    M = F * ((d.L1 - z_root) + d.L2) / 1000             # N*m at the root
    cheek = (d.W - d.tongue_w) / 2 - d.clearance
    t = d.T - 2 * BEVEL                                  # ignore the chamfered strips (conservative)
    I = 2 * cheek * t ** 3 / 12 * 1e-12                  # m^4, bending about Y
    sigma = M * (t / 2 / 1000) / I / 1e6                 # MPa
    return {"tip_force_at_stall_n": round(F, 2), "root_moment_nmm": round(M * 1000, 1),
            "cheek_width_mm": round(cheek, 2), "stress_mpa": round(sigma, 2), "allow_mpa": PLA_ALLOW_MPA,
            "safety_factor": round(PLA_ALLOW_MPA / sigma, 2), "pass": PLA_ALLOW_MPA / sigma >= 2.0,
            "assumes": "printed lying on its side so bending is along the layers; pin hole not deducted"}


# ---------------------------------------------------------------- build-pack consistency
def aperture(d):
    """Open fingers must clear the largest object with margin (gripper2)."""
    gap = d.S - d.T
    need = d.spec["object_diam_mm"][1] + 6.0
    return {"open_gap_mm": round(gap, 1), "need_mm": need, "pass": gap >= need}


def build_pack_checks(d, out, closing_limit_deg, bom_rows, fasteners):
    """Cross-checks between the design and the files a person builds from. Each returns pass + why."""
    import re
    from .outputs import FASTENERS_PER_FINGER, FASTENERS_PER_SERVO
    s = CATALOG["servos"][d.servo]
    res = {}
    lo, hi = s["volt_range"]
    res["supply_in_servo_range"] = {"pass": lo <= d.servo_v <= hi and lo <= d.spec["supply_v"] <= hi,
                                    "why": f"supply {d.spec['supply_v']} V, servo rated {lo}-{hi} V"}
    psu = [r for r in bom_rows if r["item"] == "Power supply"]
    pv = next((p["v"] for p in CATALOG["power"].values() if psu and p["mpn"] == psu[0]["mpn"] and "v" in p), None)
    res["supply_matches_design"] = {"pass": len(psu) == 1 and pv is not None and abs(pv - d.servo_v) <= 0.1,
                                    "why": f"BOM supply {f'{pv:g} V' if pv else 'missing'}, design runs the servos at {d.servo_v:g} V"}
    ctrl = [r for r in bom_rows if r["item"] in ("Controller", "Bus servo driver")]
    want = "Controller" if s["kind"] == "pwm" else "Bus servo driver"
    res["controller_matches_servo"] = {"pass": len(ctrl) == 1 and ctrl[0]["item"] == want,
                                       "why": f"{s['kind']} servo needs a {want}"}
    nserv = sum(r["qty"] for r in bom_rows if r["item"] == "Servo")
    res["servo_count"] = {"pass": nserv == d.n_servos, "why": f"BOM {nserv} vs design {d.n_servos}"}
    need = {n: q * d.spec["n_fingers"] for n, q, _ in FASTENERS_PER_FINGER}
    need.update({n: q * d.n_servos for n, q, _ in FASTENERS_PER_SERVO})
    have = {n: q for n, q, _ in fasteners}
    missing = {n: q - have.get(n, 0) for n, q in need.items() if have.get(n, 0) < q}
    res["fasteners_complete"] = {"pass": not missing, "why": f"missing {missing}" if missing else "all joints have screws"}
    fw = out / "firmware" / "gripper_esp32.ino"
    if fw.exists():
        m = re.search(r"CLOSE_LIMIT = ([0-9.]+)", fw.read_text())
        ok = m is not None and float(m.group(1)) <= closing_limit_deg + 1e-6
        res["firmware_limit_safe"] = {"pass": ok, "why": f"firmware {m.group(1) if m else '?'} deg vs collision limit {closing_limit_deg} deg"}
    mu = d.spec["friction"]
    plaus = 0.95 if d.spec.get("tpu_pads") else 0.6
    res["friction_plausible"] = {"pass": mu <= plaus, "why": f"assumed friction {mu} (max believable {plaus})"}
    return res
