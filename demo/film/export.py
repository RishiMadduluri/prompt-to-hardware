"""Export a finished design for the film: one mesh per part (in its own body frame) plus the
rigid-body motion that MuJoCo computed. Blender only replays these files, so what you see
moving is the simulation, not hand animation.

Scene file: {"fps", "meshes": {name: {"file", "mat"}}, "inst": [{"mesh", "body", "name"}],
             "bodies": [...], "frames": [[x, y, z, qw, qx, qy, qz] per body] , "objects": [...], "meta"}
Lengths in the frames are metres; meshes are mm and get scaled by 0.001 on import.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
from build123d import Axis, Box, Cylinder, Plane, Pos, Rot, chamfer, export_stl, mirror

from p2h import cad, hand
from p2h.cad import bx, cyl_y
from p2h.sizing import CATALOG

MM = 0.001


# ---------------------------------------------------------------- render-only parts
def servo_pretty(servo: str):
    """Servo with the catalog's outline dimensions; shaft along +Y at the origin, y=0 at the case top.
    Seams, bevels and the spline are cosmetic. Returns (case, metal)."""
    s = CATALOG["servos"][servo]
    L, W, H = s["body_mm"]
    off, tl, tt = s["shaft_offset_mm"], s["tab_len_mm"], s["tab_thk_mm"]
    case = bx(-off - L / 2, -off + L / 2, -H, 0, -W / 2, W / 2)
    case = chamfer(case.edges(), 0.6)
    yt = -H + s["tab_z_from_bottom_mm"]
    tabs = bx(-off - tl / 2, -off + tl / 2, yt - tt, yt, -W / 2, W / 2)
    tabs = chamfer(tabs.edges().filter_by(Axis.Y), 1.0)
    for sx in (-1, 1):
        tabs -= cyl_y(-off + sx * s["tab_hole_spacing_mm"] / 2, 0, 1.1, yt - tt - 1, yt + 1)
    case += tabs
    for y in (-H + 4.5, -4.0):                                  # case seams
        ring = bx(-off - L / 2 - 1, -off + L / 2 + 1, y - 0.15, y + 0.15, -W / 2 - 1, W / 2 + 1)
        ring -= bx(-off - L / 2 + 0.35, -off + L / 2 - 0.35, y - 1, y + 1, -W / 2 + 0.35, W / 2 - 0.35)
        case -= ring
    metal = cyl_y(0, 0, 2.3, -0.1, 3.0)
    return case, metal


def screw(length, d=2.0, head_d=3.8, head_h=2.0):
    """M2 socket-head screw along +Y: head underside at y=0, shank toward +Y."""
    k = cyl_y(0, 0, head_d / 2, -head_h, 0)
    k = chamfer(k.faces().sort_by(Axis.Y)[0].edges(), 0.3)
    k -= Pos(0, -head_h + 0.5, 0) * (Rot(90, 0, 0) * _hex(1.5, 1.2))
    return k + cyl_y(0, 0, d / 2, 0, length)


def _hex(af, h):
    from build123d import RegularPolygon, extrude
    return extrude(RegularPolygon(af / math.sqrt(3), 6), h / 2, both=True)


def horn_arm():
    """Single-arm servo horn that sits in the proximal's pocket (same nominal outline as the pocket)."""
    h = cyl_y(0, 0, 3.4, 0, 1.7) + bx(-2.6, 2.6, 0, 1.7, 0, 16) + cyl_y(0, 16, 2.6, 0, 1.7)
    return h


class Scene:
    def __init__(self, out: Path, fps=60):
        self.out = Path(out)
        (self.out / "mesh").mkdir(parents=True, exist_ok=True)
        self.d = {"fps": fps, "meshes": {}, "inst": [], "bodies": [], "frames": [], "objects": [], "meta": {}}

    def mesh(self, name, shape, mat):
        f = self.out / "mesh" / f"{name}.stl"
        export_stl(shape, str(f), tolerance=0.01, angular_tolerance=0.08)
        self.d["meshes"][name] = {"file": f"mesh/{name}.stl", "mat": mat}

    def add(self, mesh, body, name=None):
        if body not in self.d["bodies"]:
            self.d["bodies"].append(body)
        self.d["inst"].append({"mesh": mesh, "body": body, "name": name or f"{mesh}@{body}"})

    def save(self, name="scene.json"):
        (self.out / name).write_text(json.dumps(self.d))


# ---------------------------------------------------------------- gripper
def gripper_scene(d, out, tpu=True):
    sc = Scene(out)
    ym = lambda s, m: mirror(s, Plane.YZ) if m else s
    y_top = -d.W / 2 - 3.0
    case, metal = servo_pretty(d.servo)
    yp0, yp1 = cad.y_plate(d)
    fb = d.fourbar
    G = fb.G
    yl = cad.y_link(d)
    base_s = {"base": cad.base_gripper(d)}
    sc.mesh("base", base_s["base"], "print_dark")
    sc.add("base", "palm")
    for n, xm, mir in cad.finger_frames(d):
        at = lambda s: Pos(xm, 0, 0) * ym(s, mir)
        L = CATALOG["servos"][d.servo]
        sc.mesh(f"servo_{n}", at(Pos(0, y_top, 0) * case), "servo")
        sc.mesh(f"shaft_{n}", at(Pos(0, y_top, 0) * metal), "brass")
        sc.add(f"servo_{n}", "palm"); sc.add(f"shaft_{n}", "palm")
        _, ytb = cad.servo_dummy(d)
        yt = ytb + L["tab_thk_mm"]
        for k, sx in enumerate((-1, 1)):
            x = -L["shaft_offset_mm"] + sx * L["tab_hole_spacing_mm"] / 2
            s = Pos(x, yt, 0) * (Rot(0, 0, 180) * screw(8))
            sc.mesh(f"screw_tab{k}_{n}", at(s), "steel"); sc.add(f"screw_tab{k}_{n}", "palm")
        s = Pos(0, yp1, 0) * (Rot(0, 0, 180) * screw(12))
        sc.mesh(f"screw_mcp_{n}", at(s), "steel"); sc.add(f"screw_mcp_{n}", "palm")
        s = Pos(G[0], yl - cad.TL / 2, G[1]) * screw(5)
        sc.mesh(f"screw_g_{n}", at(s), "steel"); sc.add(f"screw_g_{n}", "palm")
        sc.mesh(f"proximal_{n}", ym(cad.proximal(d), mir), "print_main"); sc.add(f"proximal_{n}", f"prox_{n}")
        sc.mesh(f"horn_{n}", ym(Pos(0, -d.W / 2 + 0.05, 0) * horn_arm(), mir), "horn"); sc.add(f"horn_{n}", f"prox_{n}")
        s = Pos(0, -d.W / 2, d.L1) * screw(16)
        sc.mesh(f"screw_pip_{n}", ym(s, mir), "steel"); sc.add(f"screw_pip_{n}", f"prox_{n}")
        sc.mesh(f"distal_{n}", ym(cad.distal(d), mir), "print_main"); sc.add(f"distal_{n}", f"dist_{n}")
        s = Pos(fb.D[0], yl + cad.TL / 2, fb.D[1]) * (Rot(0, 0, 180) * screw(6))
        sc.mesh(f"screw_d_{n}", ym(s, mir), "steel"); sc.add(f"screw_d_{n}", f"dist_{n}")
        if tpu:
            sc.mesh(f"pad_{n}", ym(cad.pad(d), mir), "tpu"); sc.add(f"pad_{n}", f"dist_{n}")
        sc.mesh(f"link_{n}", ym(Pos(0, yl, 0) * cad.link(d), mir), "accent"); sc.add(f"link_{n}", f"link_{n}")
    return sc


def _quat_mat(q):
    w, x, y, z = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def _mat_quat(R):
    import mujoco
    q = np.zeros(4)
    mujoco.mju_mat2Quat(q, np.asarray(R, float).ravel())
    return q


def _roty(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def link_body(d, name, mir, xm, palm_p, palm_R, dist_p, dist_R):
    """Pose of the coupler from its two real pivots (G on the base, D on the distal)."""
    sg = -1 if mir else 1
    G = palm_p + palm_R @ (np.array([xm + sg * d.fourbar.G[0], 0, d.fourbar.G[1]]) * MM)
    D = dist_p + dist_R @ (np.array([sg * d.fourbar.D[0], 0, d.fourbar.D[1]]) * MM)
    v = palm_R.T @ (D - G)
    return G, palm_R @ _roty(math.atan2(v[0], v[2]))


def gripper_pose(d, ang_deg, sc):
    """Kinematic pose (no physics) at one proximal angle, palm at the origin, fingers up."""
    th = math.radians(ang_deg)
    t2 = cad.finger_theta2(d, th)
    P = {"palm": (np.zeros(3), np.eye(3))}
    for n, xm, mir in cad.finger_frames(d):
        s = -1 if mir else 1
        R1, R2 = _roty(s * th), _roty(s * (th + t2))
        p0 = np.array([xm, 0, 0]) * MM
        p1 = p0 + R1 @ np.array([0, 0, d.L1 * MM])
        P[f"prox_{n}"], P[f"dist_{n}"] = (p0, R1), (p1, R2)
        P[f"link_{n}"] = link_body(d, n, mir, xm, *P["palm"], p1, R2)
    return [[*P[b][0], *_mat_quat(P[b][1])] for b in sc.d["bodies"]]


def record(m, dd, sc, d=None):
    """One frame of world poses from MuJoCo data."""
    P = {}
    for b in sc.d["bodies"]:
        if b.startswith("link_"):
            continue
        i = m.body(b).id
        P[b] = (dd.xpos[i].copy(), dd.xmat[i].reshape(3, 3).copy())
    if d is not None:
        for n, xm, mir in cad.finger_frames(d):
            P[f"link_{n}"] = link_body(d, n, mir, xm, *P["palm"], *P[f"dist_{n}"])
    return [[*P[b][0], *_mat_quat(P[b][1])] for b in sc.d["bodies"]]


# ---------------------------------------------------------------- hand
def hand_scene(g, out):
    sc = Scene(out)
    P = hand.hand_parts(g)
    case, metal = servo_pretty(g.servo)
    names = [(f"f{j}", yj, False) for j, yj in enumerate(g.ys)] + [("th", 0.0, True)]
    my = lambda s, m: mirror(s, Plane.YZ) if m else s
    for k, m in (("", False), ("_m", True)):
        sc.mesh("finger" + k, my(P["finger"], m), "print_main")
        sc.mesh("pad" + k, my(P["pad"], m), "tpu")
        # knuckle body origin is on the abduction axis
        sc.mesh("knuckle" + k, my(Pos(0, 0, -g.Z_A) * P["knuckle"], m), "accent")
        for side, tag in ((1, "p"), (-1, "m")):
            lever = P["horn"] if g.hdir(side) < 0 else Rot(0, 0, 180) * P["horn"]
            sc.mesh(f"horn{tag}{k}", my(Pos(0, side * (g.y_horn - g.s_ball), 0) * lever, m), "horn")
    for side, tag in ((1, "p"), (-1, "m")):
        R = hand.rod_len(g, side)
        sc.mesh(f"rod{tag}", hand.rod_shape((0.0, 0.0, 0.0), (0.0, 0.0, R)), "steel")
    pf, pt, plate, spots = hand.chassis(g)
    pt = Pos(g.S_h, 0, 0) * mirror(pt, Plane.YZ)
    sc.mesh("palm_fingers", pf, "print_dark"); sc.mesh("palm_thumb", pt, "print_dark"); sc.mesh("chassis_plate", plate, "print_dark")
    zb = pf.bounding_box().min.Z - hand.PLATE_T + 2.2
    for k, (x, y) in enumerate(spots):
        sc.mesh(f"screw_plate{k}", Pos(x, y, zb) * (Rot(90, 0, 0) * screw(12)), "steel"); sc.add(f"screw_plate{k}", "palm")
    pin = lambda L: Rot(0, 0, 0) * screw(L)
    for k, m in (("", False), ("_m", True)):
        sc.mesh("pin_flex" + k, my(Pos(0, -g.W / 2, 0) * pin(16), m), "steel")
        sc.mesh("pin_abd" + k, my(Pos(-(4.0 + g.c + 3.0), 0, 0) * (Rot(0, 0, -90) * pin(14)), m), "steel")
    for x in ("palm_fingers", "palm_thumb", "chassis_plate"):
        sc.add(x, "palm")
    for n, yj, mir in names:
        k = "_m" if mir else ""
        sc.add("finger" + k, f"{n}_finger"); sc.add("pad" + k, f"{n}_finger"); sc.add("knuckle" + k, f"{n}_knuckle")
        sc.add("pin_flex" + k, f"{n}_finger"); sc.add("pin_abd" + k, f"{n}_knuckle")
        for side, tag in ((1, "p"), (-1, "m")):
            sc.add(f"horn{tag}{k}", f"{n}_horn{tag}"); sc.add(f"rod{tag}", f"{n}_rod{tag}")
            z = g.z1 if side > 0 else g.z2
            y_top = side * (g.y_horn - hand.HORN_T / 2 - 3.0)
            flip = Rot(0, 0, 0) if side > 0 else Rot(180, 0, 0)
            # keep the case on the same x side as servo_body: shaft offset direction follows hdir
            fx = (lambda s: s) if g.hdir(side) > 0 else (lambda s: mirror(s, Plane.YZ))
            for nm, shp, mat in (("servo", case, "servo"), ("shaft", metal, "brass")):
                s = Pos(g.xs(side), y_top, z) * (flip * fx(shp))
                s = Pos(g.S_h if mir else 0, yj, 0) * my(s, mir)
                sc.mesh(f"{nm}_{n}{tag}", s, mat); sc.add(f"{nm}_{n}{tag}", "palm")
    return sc
