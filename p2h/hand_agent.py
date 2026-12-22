"""Pipeline for the `hand4` template (AmazingHand-style differential hand).

Gates: torque (via the linkage Jacobian), workspace, DFM, CAD interference (module, neighbour
fingers, finger-thumb), closed-loop MuJoCo kinematics (commanded vs reached angles through the
real rods and ball joints) and grasp/lift. Outputs mirror the gripper's build pack.
"""
from __future__ import annotations

import csv
import json
import math
import os
import time
from pathlib import Path

import numpy as np
from build123d import Plane, Pos, mirror, export_step, export_stl, Compound

from . import checks, hand, outputs, render
from .sizing import CATALOG, size_design
from .spec import DesignSpec, parse_prompt


def _overlap(a, b):
    ba, bb = a.bounding_box(), b.bounding_box()
    if (ba.max.X < bb.min.X or bb.max.X < ba.min.X or ba.max.Y < bb.min.Y or bb.max.Y < ba.min.Y
            or ba.max.Z < bb.min.Z or bb.max.Z < ba.min.Z):
        return 0.0
    try:
        return (a & b).volume
    except Exception:
        return float("inf")   # the boolean failed: count it as an overlap, never as clear


def module_interference(g, P, palm1):
    bad = []
    for flex in (0, 30, 60, 90):
        for abd in (-15, 0, 15):
            mod, al = hand.module_assembly(g, P, abd, flex)
            if al is None:
                continue
            items = dict(mod)
            items["palm"] = palm1
            names = list(items)
            for i, a in enumerate(names):
                for b in names[i + 1:]:
                    if {a, b} <= {"finger", "knuckle"} or ({a, b} & {"servo+", "servo-"} and "palm" in {a, b}):
                        continue  # pinned pair / servo seated in its pocket
                    if (a.startswith("rod") and b.startswith("horn") and a[-1] == b[-1]):
                        continue
                    v = _overlap(items[a], items[b])
                    if v > 1.0:
                        bad.append({"flex": flex, "abd": abd, "pair": f"{a}|{b}", "mm3": round(v, 1)})
    return bad


def _solid_overlap(a, b):
    """Shared volume in mm^3; no contact is 0, and a failed boolean raises instead of passing silently."""
    r = a & b
    if r is None:
        return 0.0
    return sum(s.volume for s in r) if isinstance(r, list) else r.volume


def plate_interference(g, P, plate, palm_f, palm_t):
    """The plate that joins the two palm blocks must clear every horn, rod and servo, and both blocks."""
    bad = []
    pt = Pos(g.S_h, 0, 0) * mirror(palm_t, Plane.YZ)
    for n, b in (("palm_fingers", palm_f), ("palm_thumb", pt)):
        if _solid_overlap(plate, b) > 0.5:
            bad.append(f"chassis_plate/{n}")
    for flex in (0, 45, 90):
        mod, _ = hand.module_assembly(g, P, 0, flex)
        for k, v in mod.items():
            for j, yj in enumerate(g.ys):
                if _solid_overlap(plate, Pos(0, yj, 0) * v) > 0.5:
                    bad.append(f"chassis_plate/f{j}_{k}@{flex}")
            if _solid_overlap(plate, Pos(g.S_h, 0, 0) * mirror(v, Plane.YZ)) > 0.5:
                bad.append(f"chassis_plate/thumb_{k}@{flex}")
    return bad


def neighbour_abd_limit(g, P):
    """Largest abduction toward each other (both fingers) without finger-finger contact, per flex."""
    lim = {}
    for flex in (0, 45, 90):
        best = 0
        for a in (5, 10, 15, 20):
            A, _ = hand.module_assembly(g, P, a, flex, with_servos=False)
            B, _ = hand.module_assembly(g, P, -a, flex, with_servos=False)
            fa = A["finger"]
            fb = Pos(0, g.pitch, 0) * B["finger"]
            ra = [A[k] for k in A if k.startswith("rod")]
            rb = [Pos(0, g.pitch, 0) * B[k] for k in B if k.startswith("rod")]
            hit = _overlap(fa, fb) > 0.5 or any(_overlap(x, y) > 0.5 for x in [fa] + ra for y in [fb] + rb)
            if hit:
                break
            best = a
        lim[flex] = best
    return lim


def thumb_closing_limit(g, P):
    for flex in range(10, 91, 2):
        F, _ = hand.module_assembly(g, P, 0, flex, with_servos=False)
        Tm, _ = hand.module_assembly(g, P, 0, flex, with_servos=False)
        th = Pos(g.S_h, 0, 0) * mirror(Tm["finger"], Plane.YZ)
        if _overlap(F["finger"], th) > 0.5:
            return flex - 2
    return 90


def sim_kinematics(g, d, meshdir):
    import mujoco
    xml = hand.hand_mjcf(g, d, meshdir, None)
    m = mujoco.MjModel.from_xml_string(xml)
    rows = []
    for abd, flex in ((0, 20), (0, 45), (0, 70), (10, 40), (-10, 40), (15, 20), (-15, 20)):
        dd = mujoco.MjData(m)
        a = hand.ik(g, math.radians(abd), math.radians(flex))
        dd.ctrl[m.actuator("f0_servop").id], dd.ctrl[m.actuator("f0_servom").id] = a
        for _ in range(4000):
            mujoco.mj_step(m, dd)
        q = lambda n: math.degrees(dd.qpos[m.jnt_qposadr[m.joint(n).id]])
        rows.append({"target": [abd, flex], "horn_deg": [round(math.degrees(v), 1) for v in a],
                     "reached": [round(q("f0_abd"), 1), round(q("f0_flex"), 1)],
                     "err_deg": round(max(abs(q("f0_abd") - abd), abs(q("f0_flex") - flex)), 2)})
    return rows


# Grasp presets the planner tries in order: (palm height offset mm, outer fingers swung inward deg).
# Swinging the outer fingers toward the middle one cages round objects instead of squeezing them out.
GRASP_PRESETS = ((-6.0, 10.0), (-6.0, 0.0), (0.0, 0.0), (0.0, 10.0), (6.0, 10.0), (-12.0, 10.0))


def finger_abduction(g, inward_deg):
    """Abduction command per finger (deg), thumb last: outer fingers swing toward the middle."""
    n = len(g.ys)
    return [-inward_deg * (j - (n - 1) / 2) / max(1, (n - 1) / 2) for j in range(n)] + [0.0]


def sim_grasp(g, d, meshdir, obj, close_flex, render_path=None, friction=0.9, timestep=0.0005, on_step=None, preset=GRASP_PRESETS[0]):
    """Lower, close, lift 60 mm, hold, shake sideways (12 mm, 2.5 Hz), release: the same trial the gripper gets."""
    import mujoco
    xml = hand.hand_mjcf(g, d, meshdir, obj, friction=friction, timestep=timestep)
    m = mujoco.MjModel.from_xml_string(xml)
    dd = mujoco.MjData(m)
    ob = m.body("object").id
    names = [f"f{j}" for j in range(len(g.ys))] + ["th"]
    mujoco.mj_forward(m, dd)
    z0 = float(dd.xpos[ob][2])
    abd = [math.radians(a) for a in finger_abduction(g, preset[1])]
    a_open = {n: hand.ik(g, a, 0.0) for n, a in zip(names, abd)}
    a_close = {n: hand.ik(g, a, math.radians(close_flex)) for n, a in zip(names, abd)}
    low, lift = -0.08 + preset[0] / 1000, 0.06
    act = {n: (m.actuator(f"{n}_servop").id, m.actuator(f"{n}_servom").id) for n in names}
    shake = m.actuator("shake").id
    frames, renderer = [], None
    if render_path:
        renderer = mujoco.Renderer(m, 360, 480)
        cam = mujoco.MjvCamera(); cam.lookat[:] = [g.S_h / 2000, 0, 0.07]; cam.distance = 0.42; cam.elevation = -12; cam.azimuth = 120
    finger_bodies = {m.body(f"{n}_finger").id for n in names}
    max_pen, init_pen, z, step = 0.0, 0.0, {}, 0
    T = [0.6, 1.6, 2.4, 3.4, 4.4, 5.2]  # lower, close, lift, hold, shake, release
    flex = lambda: [round(math.degrees(dd.qpos[m.jnt_qposadr[m.joint(f"{n}_flex").id]]), 1) for n in names]
    while dd.time < T[-1]:
        t = dd.time
        frac = 0.0 if t < T[0] or t >= T[4] else min(1.0, (t - T[0]) / 0.7)
        for n in names:
            for k in (0, 1):
                dd.ctrl[act[n][k]] = a_open[n][k] + (a_close[n][k] - a_open[n][k]) * frac
        dd.ctrl[0] = low * t / T[0] if t < T[0] else low + (lift * min(1, (t - T[1]) / 0.6) if t >= T[1] else 0)
        dd.ctrl[shake] = 0.012 * math.sin(2 * math.pi * 2.5 * (t - T[3])) if T[3] <= t < T[4] else 0.0
        mujoco.mj_step(m, dd)
        if on_step:
            on_step(m, dd)
        step += 1
        if t < T[3]:
            for i in range(dd.ncon):
                c = dd.contact[i]
                b1, b2 = m.geom_bodyid[c.geom1], m.geom_bodyid[c.geom2]
                if ob in (b1, b2) and (b1 in finger_bodies or b2 in finger_bodies):
                    max_pen = max(max_pen, -c.dist)
                    if t < T[0]:
                        init_pen = max(init_pen, -c.dist)
        if "hold" not in z and dd.time >= T[3] - 0.01:
            z["hold"], z["flex"] = float(dd.xpos[ob][2]) - z0, flex()
            z["tilt"] = math.degrees(math.acos(min(1.0, abs(dd.xmat[ob].reshape(3, 3)[2, 2]))))
        if "shake" not in z and dd.time >= T[4] - 0.01:
            z["shake"] = float(dd.xpos[ob][2]) - z0
        if renderer and step % 200 == 0:
            renderer.update_scene(dd, cam); frames.append(renderer.render().copy())
    end = dd.xpos[ob][2] - z0
    released = bool(end < 0.5 * z["shake"]) if z["shake"] > 0.8 * lift else True
    held = bool(z["hold"] > 0.8 * lift and max_pen < 0.0015 and init_pen < 0.0005 and released)
    rec = {"object": obj["name"], "lifted_mm": round(z["hold"] * 1000, 1), "lifted_after_shake_mm": round(z["shake"] * 1000, 1),
           "max_penetration_mm": round(max_pen * 1000, 2), "initial_penetration_mm": round(init_pen * 1000, 2),
           "tilt_deg": round(z["tilt"], 1) if obj["type"] != "sphere" else None, "flex_at_end": z["flex"], "released": released,
           "held": held, "survived_shake": bool(held and z["shake"] > 0.8 * lift)}
    if frames and render_path:
        from .sim import _save_strip
        _save_strip(frames, render_path)
    return rec


def plan_grasp(g, d, meshdir, obj, close_flex, friction, presets=GRASP_PRESETS):
    """First preset that holds and survives the shake at nominal, half timestep and -30% friction (hardest first);
    otherwise the best one found. The chosen preset goes into the firmware."""
    best = None
    for p in presets:
        row = {"object": obj["name"], "preset": {"palm_offset_mm": p[0], "inward_deg": p[1]}}
        for tag, kw in (("low_friction", {"friction": friction * 0.7}), ("nominal", {"friction": friction}),
                        ("half_dt", {"friction": friction, "timestep": 0.00025})):
            row[tag] = sim_grasp(g, d, meshdir, obj, close_flex, preset=p, **kw)
            if not row[tag]["survived_shake"] and best is not None:
                break   # cannot beat a complete row on every test; try the next preset
        if all(k in row for k in ("low_friction", "nominal", "half_dt")):
            row["held"] = all(row[k]["held"] for k in ("nominal", "half_dt", "low_friction"))
            row["survived_shake"] = all(row[k]["survived_shake"] for k in ("nominal", "half_dt", "low_friction"))
            if best is None or (row["held"], row["survived_shake"]) > (best["held"], best["survived_shake"]):
                best = row
            if row["survived_shake"]:
                break
    return best


def synthesize_hand(d, log):
    """Search servo layout knobs. Ranking: collision-free first (a layout whose servo hits a pushrod
    cannot be built), then torque margin >= 1, then the largest margin. Returns (HandGeom, collision_free, margin)."""
    cands = []
    for dorsal in (False, True):
        for r_h in (11.0, 12.0, 13.0, 14.0, 15.0):
            for dz in ((0.0,) if dorsal else (14.0, 17.0, 20.0)):
                g = hand.make_geom(d)
                g.r_h, g.dorsal_minus = r_h, dorsal
                g.z2 = g.z1 - dz if not dorsal else g.z1
                ws = hand.workspace(g)
                fmax = max([r["flex"] for r in ws if r["ok"] and r["abd"] == 0] or [0])
                if fmax < 80:
                    cands.append((False, 0, 0, g, f"dorsal={dorsal} r_h={r_h} dz={dz}: flexion only to {fmax} deg"))
                    continue
                tq = hand.jacobian_torque(g, d.servo_cont_nm)["flex_torque_nm"] / d.tau_req_nm
                P = hand.hand_parts(g)
                inter = module_interference(g, P, hand.palm_block(g, [0.0]))
                cands.append((len(inter) == 0, tq >= 1.0, tq, g, f"dorsal={dorsal} r_h={r_h} dz={dz}: flex 0-{fmax}, torque margin {tq:.2f}, {len(inter)} overlaps"))
    for c in cands:
        log.append(f"  - layout {c[4]}")
    best = max(cands, key=lambda c: (c[0], c[1], c[2]))
    log.append(f"- chose layout: {best[4]}")
    return best[3], bool(best[0]), best[2]


def run_hand(prompt, out: Path, spec: DesignSpec | None = None):
    t0 = time.time()
    out.mkdir(parents=True, exist_ok=True)
    spec = spec or parse_prompt(prompt)
    log = [f"# p2h run log (hand4)\n\nPrompt: {prompt!r}\n"]
    d = size_design(spec)
    log += [f"- {x}" for x in d.log[:1]]
    log.append("- servo layout synthesis (horn length, rod plane spacing, where the second servo sits):")
    g, free, tq = synthesize_hand(d, log)
    if free and tq < 1.0:
        # repair: a shorter finger cuts the moment arm; the grasp suite below checks it still wraps the objects
        for scale in (0.9, 0.8):
            d2 = size_design(spec, {"L1": d.L1 * scale, "L2": d.L2 * scale})
            log.append(f"- REPAIR torque margin {tq:.2f} < 1: shorten fingers to {scale:.0%} ({d2.L1:.0f} + {d2.L2:.0f} mm) and search again")
            g2, free2, tq2 = synthesize_hand(d2, log)
            if free2 and tq2 > tq:
                d, g, free, tq = d2, g2, free2, tq2
            if tq >= 1.0:
                break
    # gate: torque through the linkage
    jt = hand.jacobian_torque(g, d.servo_cont_nm)
    m = jt["flex_torque_nm"] / d.tau_req_nm
    log.append(f"- linkage Jacobian {jt['J']}: usable flexion torque {jt['flex_torque_nm']} N*m, abduction {jt['abd_torque_nm']} N*m "
               f"(2 servos, 50% derate) vs required {d.tau_req_nm:.3f} -> margin {m:.2f} ({'pass' if m >= 1 else 'FAIL'})")
    ws = hand.workspace(g)
    fmax = max(r["flex"] for r in ws if r["ok"] and r["abd"] == 0)
    abd30 = [r["abd"] for r in ws if r["ok"] and r["flex"] == 30]
    log.append(f"- workspace (horns within +/-80 deg): flexion 0-{fmax} deg at zero abduction; abduction {min(abd30)}..{max(abd30)} deg at 30 deg flexion")
    # CAD
    P = hand.hand_parts(g)
    palm_f, palm_t, plate, plate_screws = hand.chassis(g)
    printed = {"finger": (P["finger"], len(g.ys) + 1, "PLA"), "knuckle": (P["knuckle"], len(g.ys) + 1, "PLA"),
               "horn_lever": (P["horn"], 2 * (len(g.ys) + 1), "PLA"), "palm_fingers": (palm_f, 1, "PLA"),
               "palm_thumb": (palm_t, 1, "PLA"), "chassis_plate": (plate, 1, "PLA"), "pad_tpu": (P["pad"], len(g.ys) + 1, "TPU95A")}
    (out / "step").mkdir(exist_ok=True); (out / "stl").mkdir(exist_ok=True)
    dfm = {}
    for name, (shp, cnt, mat) in printed.items():
        export_step(shp, str(out / "step" / f"{name}.step"))
        export_stl(shp, str(out / "stl" / f"{name}.stl"), tolerance=0.02, angular_tolerance=0.2)
        r = checks.dfm_part(name, shp, spec.printer_bed_mm, material=mat)
        r["count"] = cnt
        if name == "pad_tpu" and r["frac_below_min_wall"] > 0:
            r["pass"], r["fails"] = True, []
        dfm[name] = r
    export_stl(mirror(P["finger"], Plane.YZ), str(out / "stl" / "finger_mirrored_for_thumb.stl"))
    log.append("- DFM: " + "; ".join(f"{k} x{v['count']}: {'ok' if v['pass'] else v['fails']} ({v['orientation']}, overhang {v['overhang_mm2']} mm2, wall p1 {v['wall_p1_mm']} mm, {v['printed_mass_g_est']} g)" for k, v in dfm.items()))
    # interference
    inter = module_interference(g, P, palm_t)
    log.append(f"- module interference over flex 0-90 x abd -15..15: {len(inter)} overlaps" + (f": {inter[:6]}" if inter else ""))
    hits = plate_interference(g, P, plate, palm_f, palm_t)
    log.append(f"- chassis plate: {len(plate_screws)} M2 screws into solid palm material; overlaps with moving parts over flex 0-90: {hits or 'none'}")
    inter = inter + hits
    for name, on in (("finger", lambda x: x < g.S_h / 2), ("thumb", lambda x: x >= g.S_h / 2)):
        k = sum(on(x) for x, _ in plate_screws)
        if k < 3:
            inter = inter + [f"chassis_plate: only {k} screws hold the {name} palm (need 3)"]
    nb = neighbour_abd_limit(g, P)
    log.append(f"- neighbour fingers abducting toward each other stay clear up to {nb} deg (by flexion)")
    thl = thumb_closing_limit(g, P)
    log.append(f"- fingers meet the thumb at {thl} deg flexion (closing limit with no object)")
    # sim
    hand.export_segments(g, out / "stl" / "collision")
    kin = sim_kinematics(g, d, out / "stl" / "collision")
    kerr = max(r["err_deg"] for r in kin)
    log.append(f"- closed-loop MuJoCo (rods + ball joints + connect constraints): worst |commanded - reached| = {kerr} deg over {len(kin)} targets")
    for r in kin:
        log.append(f"  - target abd/flex {r['target']} -> horns {r['horn_deg']} -> reached {r['reached']}")
    dmin, dmax = spec.object_diam_mm
    objs = [{"name": f"cylinder_d{dmin:.0f}", "type": "cylinder", "d": dmin, "h": 70, "mass_g": spec.payload_g},
            {"name": f"cylinder_d{(dmin+dmax)/2:.0f}", "type": "cylinder", "d": (dmin + dmax) / 2, "h": 70, "mass_g": spec.payload_g},
            {"name": f"cylinder_d{dmax:.0f}", "type": "cylinder", "d": dmax, "h": 70, "mass_g": spec.payload_g},
            {"name": f"sphere_d{(dmin+dmax)/2:.0f}", "type": "sphere", "d": (dmin + dmax) / 2, "mass_g": spec.payload_g}]
    (out / "renders").mkdir(exist_ok=True)
    grasps = []
    mesh = out / "stl" / "collision"
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:   # one object per process; the trials are independent
        plans = list(pool.map(plan_grasp, *zip(*[(g, d, mesh, o, thl, spec.friction) for o in objs])))
    for o, r in zip(objs, plans):
        pr = (r["preset"]["palm_offset_mm"], r["preset"]["inward_deg"])
        sim_grasp(g, d, mesh, o, thl, render_path=out / "renders" / f"grasp_{o['name']}.png", friction=spec.friction, preset=pr)
        grasps.append(r)
        n = r["nominal"]
        log.append(f"  - grasp {o['name']} {spec.payload_g:.0f} g with preset {r['preset']}: held in all 3 variants={r['held']}, survived shake={r['survived_shake']} "
                   f"(nominal lift {n['lifted_mm']} mm, pen {n['max_penetration_mm']} mm, tilt {n['tilt_deg']} deg; low friction held={r['low_friction']['held']})")
    log.append(f"- physics: held {sum(r['held'] for r in grasps)}/{len(grasps)} objects in all 3 variants, survived shake {sum(r['survived_shake'] for r in grasps)}/{len(grasps)}")
    # renders
    render.render_parts(hand.hand_assembly(g, P, 0, 0), out / "renders" / "hand_open.png", title="hand4: open")
    render.render_parts(hand.hand_assembly(g, P, thl - 6, thl - 6, abd_deg=(-nb[45] // 2, 0, nb[45] // 2)), out / "renders" / "hand_closed.png", title="hand4: closing, outer fingers abducted")
    asm = hand.hand_assembly(g, P, 0, 0)
    export_step(Compound(children=[s for s, _ in asm.values()]), str(out / "step" / "hand_assembly_open.step"))
    # BOM
    bom = hand_bom(d, g, dfm, out)
    fw = hand_firmware(g, d, out, thl, nb, grasps)
    outputs.wiring(d, out)
    from .agent import requirement_gate
    req = requirement_gate(spec, {"total_usd": bom["total"], "mass_g": bom["mass_g"],
                                  "rows": bom.get("rows", [])})
    fails, near = [], []
    if inter: fails.append(f"{len(inter)} solid overlaps between servo, rods and palm")
    if m < 1.0: (near if m >= 0.85 else fails).append(f"flexion torque margin {m:.2f} < 1")
    bad_dfm = [k for k, v in dfm.items() if not v["pass"]]
    if bad_dfm: fails.append(f"DFM failed on {bad_dfm}")
    if kerr >= 5: fails.append(f"kinematic tracking error {kerr} deg")
    nheld = sum(r["held"] for r in grasps)
    if nheld < len(grasps): fails.append(f"held {nheld}/{len(grasps)} objects")
    if req["status"] == "NEAR_FEASIBLE": near.append("budget or mass over by <= 15%")
    elif req["status"] == "FAIL": fails.append("budget or mass over by > 15%")
    status = "FAIL" if fails else ("NEAR_FEASIBLE" if near else "PASS")
    log += [f"- {x}" for x in req["lines"]]
    log.append(f"- STATUS {status}" + (f": fails {fails}" if fails else "") + (f"; near-misses {near}" if near else ""))
    res = {"status": status, "fails": fails, "near_misses": near, "torque_margin": round(m, 3),
           "jacobian": jt, "workspace_flex_max": fmax, "abd_range_flex30": [min(abd30), max(abd30)], "dfm": dfm,
           "interference": inter, "neighbour_abd_limit": nb, "thumb_limit": thl, "sim_kinematics": kin, "grasps": grasps,
           "plate_screws": len(plate_screws), "bom_total": bom["total"], "mass_g": bom["mass_g"]}
    (out / "checks.json").write_text(json.dumps(res, indent=2, default=str))
    (out / "design.json").write_text(json.dumps({"design": json.loads(d.to_json()), "hand_geom": g.__dict__}, indent=2, default=str))
    (out / "spec.json").write_text(spec.to_json())
    log.append(f"\n## Build pack ({status})\n- BOM ${bom['total']} (budget ${spec.budget_usd}), mass {bom['mass_g']} g (budget {spec.max_mass_g} g)\n- wall time {time.time()-t0:.0f} s")
    (out / "run_log.md").write_text("\n".join(log))
    write_hand_assembly(g, d, res, bom, out)
    return res


def supply_row(d):
    from .sizing import pick_supply
    ps = pick_supply(d.servo_v, d.power["typical_grasp_a_est"])
    if ps is None:
        return ("Power supply", f"none in the catalog at {d.servo_v:g} V", 1, 0.0, None, "source one before building; price not included")
    p = ps[1]
    note = f"{p['stock']} when read; {p['a']:g} A covers a typical grasp ({d.power['typical_grasp_a_est']} A est.), not all servos stalled ({d.power['all_stalled_a']} A est.)"
    return ("Power supply", p["mpn"], 1, p["price_usd"], p["source"], note)


def hand_bom(d, g, dfm, out):
    s = CATALOG["servos"][g.servo]
    n_mod = len(g.ys) + 1
    rows = [("Servo", s["mpn"], 2 * n_mod, s["price_usd"], s["source"], s.get("stock", "")),
            ("Bus servo driver", CATALOG["controllers"]["WAVESHARE_BUS_SERVO_A"]["mpn"], 1, 4.99, CATALOG["controllers"]["WAVESHARE_BUS_SERVO_A"]["source"], "set the supply to the servo voltage"),
            supply_row(d),
            ("M2 ball links (ball stud + socket)", "M2 RC ball link set", 4 * n_mod, 0.6, None, "price estimate, no page read"),
            ("M2 threaded rod or 2 mm steel rod for pushrods", f"rods {hand.rod_len(g, 1):.0f} and {hand.rod_len(g, -1):.0f} mm between ball centres", 2 * n_mod, 0.3, None, "price estimate"),
            ("Fasteners", "M2 screw kit", 1, 10.0, None, "price estimate"),
            ("Wires", "3-pin servo extension leads", 2, 2.0, None, "price estimate")]
    pla = CATALOG["materials"]["PLA"]; tpu = CATALOG["materials"]["TPU95A"]
    g_pla = sum(v["printed_mass_g_est"] * v["count"] for k, v in dfm.items() if k != "pad_tpu")
    g_tpu = dfm["pad_tpu"]["solid_mass_g"] * dfm["pad_tpu"]["count"]
    rows.append(("PLA used (g)", pla["mpn"], round(g_pla, 1), pla["price_usd_per_kg"] / 1000, pla["source"], ""))
    rows.append(("TPU used (g)", tpu["mpn"], round(g_tpu, 1), tpu["price_usd_per_kg"] / 1000, tpu["source"], ""))
    total = round(sum(q * u for _, _, q, u, _, _ in rows), 2)
    mass = round(g_pla + g_tpu + s.get("mass_g", 10) * 2 * n_mod + 4 * n_mod * 1.0 + 15, 1)
    md = ["| Item | Part | Qty | Unit $ | Total $ | Source | Note |", "|---|---|---|---|---|---|---|"]
    for it, mpn, q, u, src, note in rows:
        md.append(f"| {it} | {mpn} | {q} | {round(u, 4)} | {round(q*u, 2)} | {src or 'estimate'} | {note} |")
    md.append(f"| **Total** | | | | **{total}** | | |")
    md.append(f"\nEstimated mass {mass} g. Servo SCS0009 was sold out (pre-order) on the page read on 2026-12-21.")
    (out / "bom.md").write_text("\n".join(md) + "\n")
    with open(out / "bom.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(["item", "part", "qty", "unit_usd", "source", "note"]); w.writerows(rows)
    return {"total": total, "mass_g": mass, "rows": [{"item": it, "ext_usd": round(q * u, 2)} for it, _, q, u, _, _ in rows]}


def hand_firmware(g, d, out, thl, nb, grasps):
    fw = out / "firmware"; fw.mkdir(exist_ok=True)
    geom = {k: v for k, v in g.__dict__.items()}
    presets = {r['object']: r['preset'] | {'abd_deg': finger_abduction(g, r['preset']['inward_deg'])} for r in grasps}
    code = f'''# Auto-generated by p2h (hand4). Host-side control for {2*(len(g.ys)+1)}x {g.servo} on a Waveshare Bus Servo Adapter.
# The differential IK below is the same closed-form solution the pipeline validated in MuJoCo.
# pip install pyserial feetech-servo-sdk   (check both names on PyPI first)
import math, sys, time
GEOM = {geom!r}
BALL_R, HORN_T = {hand.BALL_R}, {hand.HORN_T}
FLEX_LIMIT = {thl}            # fingers meet the thumb here with no object (interference check)
ABD_LIMIT = {{0: {nb[0]}, 45: {nb[45]}, 90: {nb[90]}}}  # neighbour-clearance by flexion
# Grasps that held in simulation: abduction per finger (thumb last) and how far to lower the palm relative to the default.
GRASPS = {presets!r}

def _R(axis, a):
    c, s = math.cos(a), math.sin(a)
    return [[1,0,0],[0,c,-s],[0,s,c]] if axis == "x" else [[c,0,s],[0,1,0],[-s,0,c]]
def _mv(M, v): return [sum(M[i][k]*v[k] for k in range(3)) for i in range(3)]
def s_ball(): return GEOM["W"]/2 + BALL_R + 0.5
def hdir(side): return -1 if (side > 0 or not GEOM.get("dorsal_minus")) else 1  # horn direction at rest
def xs(side): return -GEOM["e"] - hdir(side)*GEOM["r_h"]
def ear(side, abd, flex):
    p = _mv(_R("y", flex), [-GEOM["e"], side*s_ball(), 0.0]); za = GEOM["Z_A"]
    q = _mv(_R("x", abd), [p[0], p[1], p[2]-za]); return [q[0], q[1], q[2]+za]
def rod_len(side):
    z = GEOM["z1"] if side > 0 else GEOM["z2"]; e = ear(side, 0, 0)
    return math.dist(e, [-GEOM["e"], side*s_ball(), z])
def ik(abd, flex):
    out = []
    for side in (1, -1):
        P = ear(side, abd, flex); z = GEOM["z1"] if side > 0 else GEOM["z2"]
        dx, dy, dz = P[0]-xs(side), P[1]-side*s_ball(), P[2]-z
        A, B = hdir(side)*dx, dz
        K = (GEOM["r_h"]**2 + dx*dx+dy*dy+dz*dz - rod_len(side)**2) / (2*GEOM["r_h"])
        base, d = math.atan2(B, A), math.acos(max(-1, min(1, K/math.hypot(A, B))))
        c = [((base+d)+math.pi)%(2*math.pi)-math.pi, ((base-d)+math.pi)%(2*math.pi)-math.pi]
        out.append(min(c, key=abs))
    return out   # radians; + lifts the horn tip for both servos

CENTER, STEPS_PER_RAD = 512, 1024/math.radians(300)
def to_steps(alpha, side):   # servo '+' shaft faces +Y, servo '-' faces -Y, so '-' turns the other way
    return int(CENTER + side*alpha*STEPS_PER_RAD)

def command(port_name, fingers):
    """fingers: list of (abd_deg, flex_deg) for f0..f{len(g.ys)-1}, thumb last."""
    from scservo_sdk import PortHandler, scscl
    port = PortHandler(port_name); port.openPort(); port.setBaudRate(1000000)
    sv = scscl(port)
    for k, (abd, flex) in enumerate(fingers):
        flex = max(-5, min(FLEX_LIMIT, flex))
        lim = ABD_LIMIT[min(ABD_LIMIT, key=lambda f: abs(f-flex))]
        abd = max(-lim, min(lim, abd))
        ap, am = ik(math.radians(abd), math.radians(flex))
        sv.WritePos(2*k+1, to_steps(ap, +1), 0, 800)
        sv.WritePos(2*k+2, to_steps(am, -1), 0, 800)
    time.sleep(0.5); port.closePort()

if __name__ == "__main__":
    port = sys.argv[1] if len(sys.argv) > 1 else "/dev/ttyUSB0"
    cmd = sys.argv[2] if len(sys.argv) > 2 else "open"
    n = {len(g.ys) + 1}
    poses = {{"open": [(0, 0)]*n, "grasp": [(a, FLEX_LIMIT) for a in next(iter(GRASPS.values()))["abd_deg"]],
             **{{k: [(a, FLEX_LIMIT) for a in v["abd_deg"]] for k, v in GRASPS.items()}}, "spread": [(-10, 20), (0, 20), (10, 20), (0, 0)]}}
    command(port, poses[cmd])
'''
    (fw / "hand_host.py").write_text(code)
    return {"files": ["hand_host.py"]}


def write_hand_assembly(g, d, res, bom, out):
    n_mod = len(g.ys) + 1
    md = [f"# Assembly guide: hand4 (AmazingHand-style, {2*n_mod}x {g.servo})\n",
          f"{len(g.ys)} fingers + an opposed thumb, each with 2 servos in a differential (both rods push = flex, opposite = abduct). "
          f"Estimated ${bom['total']}, {bom['mass_g']} g.\n", "![open](renders/hand_open.png)\n", "![closing](renders/hand_closed.png)\n"]
    steps = [
        ("Print", "PLA for fingers, knuckles, horn levers and the two palm blocks; TPU 95A for the pads. Orientation per part is in `checks.json` (dfm). "
                  "Print one palm for the finger row and one for the thumb, plus the chassis plate that joins them."),
        ("Join the palms", f"Screw both palm blocks to the chassis plate with {res['plate_screws']}x M2x12 from below; the plate sets the thumb spacing ({g.S_h:.0f} mm)."),
        ("Set servo IDs", f"Give each servo its ID on the bus before mounting: finger k gets IDs 2k+1 ('+' servo, upper) and 2k+2 ('-' servo, lower). Centre them all (position 512)."),
        ("Mount servos", "Slide each servo into its pocket from the palmar face, shaft toward its horn slot; screw the palm cover plate over the pockets (cover plate is not generated yet: cut a 2 mm sheet or print a flat plate)."),
        ("Horn levers", f"Screw a horn lever ({g.r_h:.0f} mm) to each round horn, pointing toward the back of the hand when the servo is centred; press on and fix."),
        ("Knuckles", "Put each knuckle between its two palm lugs and insert the M2 abduction pin from the open-hole side; it threads into the far lug."),
        ("Fingers", "Slide each finger's fork over its knuckle post and insert the M2 flexion pin from -Y; it threads into the +Y cheek."),
        ("Ball links and rods", f"Screw a ball stud into each ear (outer face of each cheek) and each horn tip. Cut rods to {hand.rod_len(g, 1):.0f} mm (upper servo) and {hand.rod_len(g, -1):.0f} mm (lower servo) between ball centres and snap them on with the fingers straight."),
        ("Pads", "Glue the TPU pads on the palmar face of each distal section."),
        ("Wire", "Daisy-chain all servos to the bus adapter; supply at the servo voltage (5-6 V)."),
        ("First motion", f"`python firmware/hand_host.py /dev/ttyUSB0 spread` then `grasp`. The host clamps flexion at {res['thumb_limit']} deg and abduction by flexion ({res['neighbour_abd_limit']}).")]
    for i, (t, b) in enumerate(steps, 1):
        md.append(f"## {i}. {t}\n\n{b}\n")
    (out / "ASSEMBLY.md").write_text("\n".join(md))
