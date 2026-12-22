"""Stage 5: MJCF generation from the same parameters + physics gates in MuJoCo.

The gripper is flipped (fingers down) on a vertical slide, lowered over an object on a
table, closed by position servos whose force is capped at the *derated* stall torque,
lifted 60 mm, held and shaken. Collision uses the convex hulls of the printed STLs, so the
test sees the real finger geometry, not a hand-written proxy. Distal coupling = MuJoCo
joint equality with the polynomial fitted to the synthesized four-bar.

Anti-exploit checks (from the KB's simulator-exploitation notes): max penetration depth is
logged and a grasp that only holds with > 1.5 mm penetration fails; each trial is re-run at
half the timestep and with -30% friction.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .cad import BASE_T, finger_frames
from .checks import INFILL_MASS_FACTOR
from .sizing import CATALOG, Design

PLA_DENS = CATALOG["materials"]["PLA"]["density_g_cm3"] * 1000 * INFILL_MASS_FACTOR  # kg/m^3


def gripper_mjcf(d: Design, stl_dir: Path, obj: dict, timestep=0.001, friction=None, torque_scale=0.5,
                 flex_limit_deg=None, approach_frac=0.35):
    mm = 0.001
    fb = d.fourbar
    lim = flex_limit_deg if flex_limit_deg is not None else d.flex_max_deg
    mu = friction if friction is not None else d.spec["friction"]
    pads = d.spec.get("tpu_pads")
    mu_pla = 0.5 * (mu / d.spec["friction"]) if pads else mu   # bare PLA where there is no pad
    tau = min(d.servo_stall_nm * torque_scale, d.servo_cont_nm)   # never above the rated/derated torque
    if CATALOG["servos"][d.servo]["kind"] == "ttl_bus":
        # bus servos have a torque-limit register: cap grip torque at 2.5x what the payload needs
        tau = min(tau, 2.5 * d.tau_req_nm)
    from .cad import base_top
    z_top = base_top(d)
    poly = " ".join(f"{c:.6g}" for c in fb.polycoef[:5])
    fingers = ""
    for name, xm, mir in finger_frames(d):
        ax = "0 -1 0" if mir else "0 1 0"
        suf = "_mirrored" if mir else ""
        fingers += f"""
      <body name="prox_{name}" pos="{xm*mm} 0 0">
        <joint name="mcp_{name}" axis="{ax}" range="-5 {lim}" damping="0.02" armature="0.0005"/>
        <geom type="mesh" mesh="proximal{suf}" density="{PLA_DENS:.0f}" rgba="0.2 0.45 0.85 1" friction="{mu_pla} 0.005 0.0001"/>
        <body name="dist_{name}" pos="0 0 {d.L1*mm}">
          <joint name="pip_{name}" axis="{ax}" range="-10 110" damping="0.01" armature="0.0002"/>
          <geom type="mesh" mesh="distal{suf}" density="{PLA_DENS:.0f}" rgba="0.25 0.6 0.95 1" friction="{mu_pla} 0.005 0.0001"/>{pad_geom(d, mir, mu) if pads else ""}
          <site name="tip_{name}" pos="0 0 {(d.L2 - 2)*mm}" size="0.002"/>
        </body>
      </body>"""
    eq = "".join(f'\n    <joint joint1="pip_{n}" joint2="mcp_{n}" polycoef="{poly}" solref="0.005 1"/>' for n, _, _ in finger_frames(d))
    acts = "".join(f'\n    <position name="servo_{n}" joint="mcp_{n}" kp="{max(2.0, 40*tau):.3f}" forcelimited="true" forcerange="{-tau:.4f} {tau:.4f}" ctrlrange="-0.1 {math.radians(lim):.3f}"/>'
                   for n, _, _ in finger_frames(d))
    excl = "".join(f'\n    <exclude body1="prox_{n}" body2="dist_{n}"/>\n    <exclude body1="palm" body2="prox_{n}"/>\n    <exclude body1="palm" body2="dist_{n}"/>' for n, _, _ in finger_frames(d))
    span = d.S + 40
    # object
    om = obj["mass_g"] / 1000
    if obj["type"] == "cylinder":
        og = f'<geom type="cylinder" size="{obj["d"]/2*mm} {obj["h"]/2*mm}" mass="{om}" rgba="0.9 0.3 0.3 1" friction="{mu} 0.005 0.0001"/>'
        oh = obj["h"]
    elif obj["type"] == "sphere":
        og = f'<geom type="sphere" size="{obj["d"]/2*mm}" mass="{om}" rgba="0.9 0.3 0.3 1" friction="{mu} 0.005 0.0001"/>'
        oh = obj["d"]
    else:
        og = f'<geom type="box" size="{obj["d"]/2*mm} {obj["d"]/2*mm} {obj["h"]/2*mm}" mass="{om}" rgba="0.9 0.3 0.3 1" friction="{mu} 0.005 0.0001"/>'
        oh = obj["h"]
    finger_len = d.L1 + d.L2
    # grasp planner: fingertips start at 35% of the object's height (the tips rise as the
    # fingers curl, so contact lands near or below the equator instead of above it)
    wrist_z = (max(4.0, oh * approach_frac) + finger_len + 2) * mm
    xml = f"""<mujoco model="p2h_gripper">
  <compiler angle="degree" meshdir="{stl_dir}"/>
  <option timestep="{timestep}" gravity="0 0 -9.81" cone="elliptic" impratio="5"/>
  <asset>
    <mesh name="proximal" file="proximal.stl" scale="{mm} {mm} {mm}"/>
    <mesh name="distal" file="distal.stl" scale="{mm} {mm} {mm}"/>
    <mesh name="proximal_mirrored" file="proximal_mirrored.stl" scale="{mm} {mm} {mm}"/>
    <mesh name="distal_mirrored" file="distal_mirrored.stl" scale="{mm} {mm} {mm}"/>
    <texture name="grid" type="2d" builtin="checker" rgb1=".85 .85 .85" rgb2=".7 .7 .7" width="256" height="256"/>
    <material name="grid" texture="grid" texrepeat="8 8"/>
  </asset>
  <worldbody>
    <light pos="0 -0.3 0.6" dir="0 0.4 -1"/>
    <geom name="table" type="plane" size="0.4 0.4 0.01" material="grid" friction="{mu} 0.005 0.0001"/>
    <body name="lift" pos="0 0 {wrist_z + 0.08:.4f}">
      <joint name="lift_z" type="slide" axis="0 0 1" range="-0.2 0.2" damping="20"/>
      <joint name="shake_x" type="slide" axis="1 0 0" range="-0.05 0.05" damping="20"/>
      <geom type="box" size="0.01 0.01 0.01" mass="0.3" contype="0" conaffinity="0" rgba="0.3 0.3 0.3 1"/>
      <body name="palm" euler="180 0 0">
        <geom name="palm_plate" type="box" pos="0 0 {(z_top - BASE_T/2)*mm}" size="{span/2*mm} {0.018} {BASE_T/2*mm}" density="{PLA_DENS:.0f}" rgba="0.75 0.75 0.78 1"/>
        {fingers}
      </body>
    </body>
    <body name="object" pos="0 0 {oh/2*mm + 0.0005:.4f}">
      <freejoint/>
      {og}
    </body>
  </worldbody>
  <contact>{excl}
  </contact>
  <equality>{eq}
  </equality>
  <actuator>
    <position name="lift" joint="lift_z" kp="4000" ctrlrange="-0.2 0.2"/>
    <position name="shake" joint="shake_x" kp="4000" ctrlrange="-0.05 0.05"/>{acts}
  </actuator>
</mujoco>"""
    return xml


def pad_geom(d, mirrored, mu):
    from .cad import pad_box
    x0, x1, y0, y1, z0, z1 = pad_box(d)
    sx = -1 if mirrored else 1
    mm = 0.001
    return (f'\n          <geom type="box" pos="{sx*(x0+x1)/2*mm} {(y0+y1)/2*mm} {(z0+z1)/2*mm}" '
            f'size="{(x1-x0)/2*mm} {(y1-y0)/2*mm} {(z1-z0)/2*mm}" density="1210" rgba="0.15 0.15 0.15 1" friction="{mu} 0.005 0.0001"/>')


def run_grasp(xml, close_rad, lift=0.06, render_path=None, seconds=(0.5, 1.5, 1.0, 1.0, 1.0, 0.8), on_step=None, track=None):
    """Lower, close, lift, hold, shake, release. Returns metrics. on_step(model, data) sees every step (used by the film).

    Anti-exploit checks: (1) the fingers may not start inside the object (initial penetration);
    `track` = (L1, L2, z0_tip, z_tip) in metres: the arm lowers while the fingers curl, using the measured joint angles, so
    the rising fingertips stay z_tip above the table. Without it a small ball is touched above its middle and squeezed out.
    (2) after release the object must fall, otherwise the 'grasp' was a wedge or a sticky contact."""
    import mujoco
    m = mujoco.MjModel.from_xml_string(xml)
    dd = mujoco.MjData(m)
    obj = m.body("object").id
    n_f = m.nu - 2
    frames = []
    renderer = None
    if render_path:
        try:
            renderer = mujoco.Renderer(m, 360, 480)
            cam = mujoco.MjvCamera()
            cam.lookat[:] = [0, 0, 0.06]; cam.distance = 0.35; cam.elevation = -15; cam.azimuth = 90
        except Exception:
            renderer = None
    max_pen = 0.0
    finger_bodies = {m.body(f"{k}_{n}").id for k in ("prox", "dist") for n in "AB"}
    phases = ["lower", "close", "lift", "hold", "shake", "release"]
    init_pen = 0.0
    low = -0.08
    jq = [m.jnt_qposadr[m.joint(f"{j}_A").id] for j in ("mcp", "pip")]
    t_end = np.cumsum(seconds)
    z0 = dd.xpos[obj][2]
    rec = {}
    step = 0
    while dd.time < t_end[-1]:
        t = dd.time
        ph = phases[int(np.searchsorted(t_end, t, side="right"))] if t < t_end[-1] else "shake"
        if ph == "lower":
            dd.ctrl[0] = -0.08 * min(1, t / seconds[0])
        elif ph in ("close",):
            if track:
                a, b = dd.qpos[jq[0]], dd.qpos[jq[1]]
                rise = track[0] * (1 - math.cos(a)) + track[1] * (1 - math.cos(a + b))
                low = min(low, -0.08 - max(0.0, track[2] + rise - track[3]) * min(1, (t - t_end[0]) / 0.3))
            dd.ctrl[0] = low
            dd.ctrl[2:] = close_rad * min(1, (t - t_end[0]) / 0.6)
        elif ph == "release":
            dd.ctrl[0] = low + lift
            dd.ctrl[1] = 0.0
            dd.ctrl[2:] = 0.0
        elif ph in ("lift", "hold"):
            dd.ctrl[0] = low + lift * (min(1, (t - t_end[1]) / 0.6) if ph == "lift" else 1)
            dd.ctrl[2:] = close_rad
        else:
            dd.ctrl[0] = low + lift
            dd.ctrl[1] = 0.012 * math.sin(2 * math.pi * 2.5 * (t - t_end[3]))
            dd.ctrl[2:] = close_rad
        mujoco.mj_step(m, dd)
        if on_step:
            on_step(m, dd)
        step += 1
        for i in range(dd.ncon):
            c = dd.contact[i]
            b1, b2 = m.geom_bodyid[c.geom1], m.geom_bodyid[c.geom2]
            if obj in (b1, b2) and (b1 in finger_bodies or b2 in finger_bodies):
                if ph in ("lower",):
                    init_pen = max(init_pen, -c.dist)
                if ph not in ("shake", "release"):
                    max_pen = max(max_pen, -c.dist)
        if ph == "close" and t > t_end[1] - 0.01 and "z_closed" not in rec:
            rec["z_closed"] = dd.xpos[obj][2]
            rec["mcp_closed_deg"] = [round(math.degrees(dd.qpos[m.jnt_qposadr[m.joint(f'mcp_{n}').id]]), 1) for n in "AB"]
        if ph == "hold" and t > t_end[3] - 0.01 and "z_hold" not in rec:
            rec["z_hold"] = dd.xpos[obj][2]
        if ph == "shake" and t > t_end[4] - 0.01 and "z_shake" not in rec:
            rec["z_shake"] = dd.xpos[obj][2]
        if renderer and step % 100 == 0:
            renderer.update_scene(dd, cam)
            frames.append(renderer.render().copy())
    rec["z_end"] = dd.xpos[obj][2]
    lifted_hold = rec.get("z_hold", 0) - z0
    lifted_end = rec.get("z_shake", rec["z_end"]) - z0
    rec.update({"lifted_hold_mm": round(lifted_hold * 1000, 1), "lifted_end_mm": round(lifted_end * 1000, 1),
                "max_penetration_mm": round(max_pen * 1000, 2)})
    released = (rec["z_end"] - z0) < 0.5 * lifted_end if lifted_end > 0.8 * lift else True
    rec.update({"initial_penetration_mm": round(init_pen * 1000, 2), "released": bool(released)})
    rec["held"] = bool(lifted_hold > 0.8 * lift and max_pen < 0.0015 and init_pen < 0.0005 and released)
    rec["survived_shake"] = bool(rec["held"] and lifted_end > 0.8 * lift)
    rec["success"] = rec["held"]
    if frames and render_path:
        _save_strip(frames, render_path)
    return rec


def _save_strip(frames, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    idx = np.linspace(0, len(frames) - 1, 6).astype(int)
    fig, axs = plt.subplots(1, 6, figsize=(18, 3.4), dpi=90)
    for a, i in zip(axs, idx):
        a.imshow(frames[i]); a.axis("off")
    fig.tight_layout(); fig.savefig(path); plt.close(fig)
    try:
        import imageio.v2 as iio
        iio.mimsave(str(Path(path).with_suffix(".gif")), frames[::2], duration=0.04)
    except Exception:
        pass


def object_suite(d: Design):
    dmin, dmax = d.spec["object_diam_mm"]
    mid = (dmin + dmax) / 2
    pg = d.spec["payload_g"]
    return [
        {"name": f"cylinder_d{dmin:.0f}", "type": "cylinder", "d": dmin, "h": 60, "mass_g": pg},
        {"name": f"cylinder_d{mid:.0f}", "type": "cylinder", "d": mid, "h": 60, "mass_g": pg},
        {"name": f"cylinder_d{dmax:.0f}", "type": "cylinder", "d": dmax, "h": 60, "mass_g": pg},
        {"name": f"sphere_d{mid:.0f}", "type": "sphere", "d": mid, "mass_g": pg},
        {"name": f"box_{mid*0.8:.0f}", "type": "box", "d": mid * 0.8, "h": 50, "mass_g": pg},
    ]


def tip_track(d: Design, obj, frac, z_tip=2.0):
    """run_grasp's `track` for a descent that keeps the fingertips z_tip mm above the table while they curl."""
    oh = obj["d"] if obj["type"] == "sphere" else obj["h"]
    return d.L1 / 1000, d.L2 / 1000, (max(4.0, oh * frac) + 2) / 1000, z_tip / 1000


def grasp_suite(d: Design, stl_dir, flex_limit_deg, render_dir=None):
    results = []
    close = math.radians(flex_limit_deg)
    for obj in object_suite(d):
        # a tiny grasp planner: try approach heights (fraction of object height for the
        # fingertips), keep the first that holds in every robustness variant
        for frac, follow in ((0.35, False), (0.2, False), (0.5, False), (0.35, True)):
            row = {"object": obj["name"], "approach_frac": frac, "follow_tips": follow}
            tr = tip_track(d, obj, frac) if follow else None
            for tag, kw in {"nominal": {}, "half_dt": {"timestep": 0.0005}, "low_friction": {"friction": d.spec["friction"] * 0.7}}.items():
                xml = gripper_mjcf(d, Path(stl_dir), obj, flex_limit_deg=flex_limit_deg, approach_frac=frac, **kw)
                r = run_grasp(xml, close, track=tr)
                row[tag] = r
            row["pass_all"] = all(row[k]["held"] for k in ("nominal", "half_dt", "low_friction"))
            row["shake_all"] = all(row[k]["survived_shake"] for k in ("nominal", "half_dt", "low_friction"))
            if row["pass_all"]:
                break
        if render_dir:
            xml = gripper_mjcf(d, Path(stl_dir), obj, flex_limit_deg=flex_limit_deg, approach_frac=row["approach_frac"])
            run_grasp(xml, close, render_path=Path(render_dir) / f"grasp_{obj['name']}.png",
                      track=tip_track(d, obj, row["approach_frac"]) if row["follow_tips"] else None)
        results.append(row)
    return results
