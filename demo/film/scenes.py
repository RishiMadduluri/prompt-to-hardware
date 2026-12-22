"""Turn two finished runs into film scenes: real parts + the same MuJoCo trials the gates grade.

    python demo/film/scenes.py --gripper runs/film/gripper --hand runs/film/hand4 --out runs/film/scenes
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(Path(__file__).parent)]

import mujoco  # noqa: E402
import export as ex  # noqa: E402
from p2h import cad, hand, hand_agent, sim  # noqa: E402
from p2h.sizing import Design, FourBar, size_design  # noqa: E402
from p2h.spec import DesignSpec  # noqa: E402

FPS = 30


def load_design(run: Path):
    j = json.loads((run / "design.json").read_text())
    j = j.get("design", j)
    j["fourbar"] = FourBar(**j["fourbar"])
    return Design(**j)


class Rec:
    """Samples world poses at the film's frame rate from the simulator's own loop."""
    def __init__(self, sc, d=None):
        self.sc, self.d, self.fr, self.ob, self.next = sc, d, [], [], 0.0

    def __call__(self, m, dd):
        if dd.time + 1e-9 >= self.next:
            self.fr.append(ex.record(m, dd, self.sc, self.d or None))
            i = m.body("object").id if self.d is not False else -1
            if i >= 0:
                self.ob.append([*dd.xpos[i], *dd.xquat[i]])
            self.next += 1 / FPS


def grasp_job(a):
    d, stl, lim, obj, (frac, follow), tag, kw, bodies = a
    sc = type("S", (), {"d": {"bodies": bodies}})()
    r = Rec(sc, d)
    xml = sim.gripper_mjcf(d, Path(stl), obj, flex_limit_deg=lim, approach_frac=frac, **kw)
    res = sim.run_grasp(xml, math.radians(lim), on_step=r, track=sim.tip_track(d, obj, frac) if follow else None)
    return {"object": obj, "variant": tag, "frames": r.fr, "obj_frames": r.ob, "held": res["held"], "shake": res["survived_shake"]}


def gripper(run, out, pool):
    d = load_design(run)
    ck = json.loads((run / "checks.json").read_text())
    sc = ex.gripper_scene(d, out / "grip")
    sc.d["frames"] = [ex.gripper_pose(d, a, sc) for a in range(0, int(ck["limit"]) + 1)]   # index = proximal degrees
    sc.d["meta"] = {"limit": ck["limit"], "L1": d.L1, "L2": d.L2, "S": d.S, "base_z_mm": cad.base_top(d) - cad.BASE_T}
    sc.save()
    var = {"nominal": {}, "half_dt": {"timestep": 0.0005}, "low_friction": {"friction": d.spec["friction"] * 0.7}}
    fr = {r["object"]: (r["approach_frac"], r.get("follow_tips", False)) for r in ck["suite"]}
    jobs = [(d, str((run / "stl").resolve()), ck["limit"], o, fr[o["name"]], t, kw, sc.d["bodies"])
            for t, kw in var.items() for o in sim.object_suite(d)]
    # the design one repair earlier: same spec, fingers not yet shortened
    d0 = size_design(DesignSpec.from_json((run / "spec.json").read_text()), {})
    cad.export_parts(d0, out / "before_cad")
    from p2h.agent import closing_limit, finger_parts
    lim0 = closing_limit(d0, finger_parts(d0))
    s0 = ex.gripper_scene(d0, out / "grip_before")
    s0.d["frames"] = [ex.gripper_pose(d0, a, s0) for a in range(0, lim0 + 1)]
    s0.d["meta"] = {"limit": lim0, "L1": d0.L1, "L2": d0.L2, "S": d0.S, "base_z_mm": cad.base_top(d0) - cad.BASE_T}
    s0.save()
    jobs0 = [(d0, str((out / "before_cad" / "stl").resolve()), lim0, o, fr[o["name"]], t, kw, s0.d["bodies"])
             for t, kw in var.items() for o in sim.object_suite(d0)]
    return [("suite.json", pool.submit(grasp_job, j)) for j in jobs] + [("suite_before.json", pool.submit(grasp_job, j)) for j in jobs0]


def hand_load(run):
    j = json.loads((run / "design.json").read_text())
    return hand.HandGeom(**j["hand_geom"]), load_design(run), json.loads((run / "checks.json").read_text())


def hand_grasp_job(a):
    g, d, mesh, obj, lim, bodies, preset = a
    r = Rec(type("S", (), {"d": {"bodies": bodies}})(), None)
    res = hand_agent.sim_grasp(g, d, Path(mesh), obj, lim, on_step=r, preset=preset)
    return {"object": obj, "variant": "nominal", "shake": res["survived_shake"], "frames": r.fr, "obj_frames": r.ob, "held": res["held"]}


def _ss(t, a, b):
    x = min(1.0, max(0.0, (t - a) / (b - a)))
    return x * x * (3 - 2 * x)


def choreography(t, lim):
    """(abduction, flexion) targets in degrees per finger at time t: ripple, spread, grasp, open."""
    out = {}
    for j, n in enumerate(("f0", "f1", "f2", "th")):
        flex = 62 * (_ss(t, 0.4 + 0.22 * j, 1.0 + 0.22 * j) - _ss(t, 1.2 + 0.22 * j, 1.9 + 0.22 * j))     # ripple
        s = {"f0": 1, "f2": -1}.get(n, 0)
        abd = 13 * s * (_ss(t, 2.8, 3.3) - _ss(t, 3.8, 4.3))                                         # spread
        flex += 14 * (_ss(t, 2.8, 3.3) - _ss(t, 3.8, 4.3))
        flex += (lim - 2) * (_ss(t, 4.4, 5.4) - _ss(t, 6.2, 7.2))                                      # close and open
        out[n] = (abd, flex)
    return out


def hand_motion_job(a):
    g, d, mesh, lim, bodies = a
    m = mujoco.MjModel.from_xml_string(hand.hand_mjcf(g, d, Path(mesh), None))
    m.opt.gravity[2] *= -1            # the model hangs palm-down; the film shows it palm-up on a table
    dd = mujoco.MjData(m)
    r = Rec(type("S", (), {"d": {"bodies": bodies}})(), False)
    worst = 0.0
    while dd.time < 7.6:
        for n, (abd, flex) in choreography(dd.time, lim).items():
            q = hand.ik(g, math.radians(abd), math.radians(flex))
            dd.ctrl[m.actuator(f"{n}_servop").id], dd.ctrl[m.actuator(f"{n}_servom").id] = q
            worst = max(worst, abs(math.degrees(dd.qpos[m.jnt_qposadr[m.joint(f"{n}_flex").id]]) - flex))
        mujoco.mj_step(m, dd)
        r(m, dd)
    return {"variant": "motion", "frames": r.fr, "worst_lag_deg": round(worst, 1)}


def hand_(run, out, pool):
    g, d, ck = hand_load(run)
    sc = ex.hand_scene(g, out / "hand")
    mesh = str((run / "stl" / "collision").resolve())
    m = mujoco.MjModel.from_xml_string(hand.hand_mjcf(g, d, Path(mesh), None))
    dd = mujoco.MjData(m); mujoco.mj_forward(m, dd)
    sc.d["frames"] = [ex.record(m, dd, sc)]
    bb = hand.chassis(g)[2].bounding_box()
    sc.d["meta"] = {"S_h": g.S_h, "plate_z_mm": bb.min.Z, "center_mm": [(bb.min.X + bb.max.X) / 2, (bb.min.Y + bb.max.Y) / 2]}
    sc.save()
    dmin, dmax = d.spec["object_diam_mm"]
    pg = d.spec["payload_g"]
    objs = [{"name": f"cylinder_d{x:.0f}", "type": "cylinder", "d": x, "h": 70, "mass_g": pg} for x in (dmin, (dmin + dmax) / 2, dmax)]
    objs.append({"name": f"sphere_d{(dmin+dmax)/2:.0f}", "type": "sphere", "d": (dmin + dmax) / 2, "mass_g": pg})
    lim = ck["thumb_limit"]
    ps = {r["object"]: (r["preset"]["palm_offset_mm"], r["preset"]["inward_deg"]) for r in ck["grasps"]}
    return ([("hand_suite.json", pool.submit(hand_grasp_job, (g, d, mesh, o, lim, sc.d["bodies"], ps[o["name"]]))) for o in objs]
            + [("hand_motion.json", pool.submit(hand_motion_job, (g, d, mesh, lim, sc.d["bodies"])))])


def field_job(a):
    """One prompt of the sweep: its own parts and one of its own graded trials (nominal physics)."""
    key, run, out, pick = a
    d = load_design(run)
    ck = json.loads((run / "checks.json").read_text())
    sc = ex.gripper_scene(d, out / key)
    sc.d["frames"] = [ex.gripper_pose(d, 0, sc)]
    sc.d["meta"] = {"limit": ck["limit"], "S": d.S, "status": ck["status"], "payload_g": d.spec["payload_g"], "max_mm": d.spec["object_diam_mm"][1], "servo": d.servo}
    sc.save()
    row = ck["suite"][pick]
    obj = next(o for o in sim.object_suite(d) if o["name"] == row["object"])
    r = grasp_job((d, str((run / "stl").resolve()), ck["limit"], obj, (row["approach_frac"], row.get("follow_tips", False)), "nominal", {}, sc.d["bodies"]))
    assert r["held"] == row["nominal"]["held"], (key, "the replay must match the graded trial")
    (out / f"{key}.json").write_text(json.dumps(r))
    return key, r["held"], r["shake"]


def field(sweep, out):
    from train.prompt_sweep import prompts
    out.mkdir(parents=True, exist_ok=True)
    pick = (2, 3, 1, 4)     # largest cylinder, sphere, middle cylinder, box
    jobs = [(k, sweep / k, out, pick[(i + i // 8) % 4]) for i, k in enumerate(prompts()) if (sweep / k / "design.json").exists()]
    with ProcessPoolExecutor(4) as pool:
        res = list(pool.map(field_job, jobs))
    (out / "field.json").write_text(json.dumps([k for k, *_ in res]))
    print("field", len(res), "designs; held", sum(h for _, h, _ in res), "survived shake", sum(s for *_, s in res))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gripper", type=Path, default=ROOT / "runs/film/gripper")
    ap.add_argument("--hand", type=Path, default=ROOT / "runs/film/hand4")
    ap.add_argument("--out", type=Path, default=ROOT / "runs/film/scenes")
    ap.add_argument("--field", type=Path, help="only build the wide shot of every design in this sweep folder")
    a = ap.parse_args()
    if a.field:
        return field(a.field, a.out / "field")
    a.out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(6) as pool:
        futs = hand_(a.hand, a.out, pool) + gripper(a.gripper, a.out, pool)
        res = {}
        for f, x in futs:
            res.setdefault(f, []).append(x.result())
    for f, rows in res.items():
        (a.out / f).write_text(json.dumps(rows))
        for r in rows:
            z = [q[2] for q in r.get("obj_frames", [])]
            print(f, r["variant"], (r.get("object") or {}).get("name", ""), len(r["frames"]), "held", r.get("held"), "shake", r.get("shake"),
                  "z0/hold/end-of-shake mm", [round(1000 * z[k]) for k in (0, 118, 148) if k < len(z)], r.get("worst_lag_deg", ""))


if __name__ == "__main__":
    main()
