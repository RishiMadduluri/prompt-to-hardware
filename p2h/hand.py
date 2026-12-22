"""Stretch template `hand4`: an AmazingHand-style hand from the same pipeline.

3 fingers + 1 opposed thumb. Every finger has 2 DoF (abduction about X below the knuckle,
flexion about Y) driven by TWO servos through two pushrods with ball links, exactly the
differential idea of Pollen's AmazingHand: both rods push the same way -> flexion, opposite
ways -> abduction.  v1 simplification (stated in the report): each finger is one rigid
curved piece (proximal + distal at a fixed bend), so there is no distal joint.

Frames (mm): finger j has its flexion axis along +Y through (0, y_j, 0); abduction axis along
+X through (0, y_j, Z_A). Flexion is +rotation about Y (tip toward +X = palmar). The thumb is
the same module mirrored across a YZ plane at x = S_h.
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from build123d import (Axis, Box, Circle, Compound, Cylinder, Plane, Polyline, Pos, Rot, Sphere, chamfer, export_step,
                       export_stl, extrude, fillet, make_hull, mirror)

from .cad import BEVEL, FREE, TAP, TIP_R, bevel_y, bx, cyl_y, distal_segment
from .sizing import CATALOG, Design, servo_torque

BALL_R = 2.4      # M2 ball link ball, ~4.8 mm (estimate; check the kit you buy)
HORN_T = 2.5


def cyl_x(y, z, r, x0, x1):
    return Pos((x0 + x1) / 2, y, z) * (Rot(0, 90, 0) * Cylinder(r, abs(x1 - x0)))


@dataclass
class HandGeom:
    L1: float
    L2: float
    W: float
    T: float
    bend_deg: float = 28.0      # fixed distal bend (rigid curved finger, v1)
    tongue_w: float = 9.0       # knuckle post width = fork slot width
    c: float = 0.3
    Z_A: float = -12.0          # abduction axis height
    e: float = 9.0              # dorsal offset of the ear balls
    r_h: float = 11.0           # horn lever length
    pitch: float = 28.0
    z1: float = -25.0           # servo+ shaft height (keeps a 2.5 mm skin under the lugs)
    z2: float = -42.0           # servo- shaft height
    dorsal_minus: bool = False  # put the '-' servo dorsal of the rod line (shares z1) instead of below
    S_h: float = 94.0           # finger-row to thumb MCP spacing
    servo: str = "SCS0009"
    ys: list = field(default_factory=lambda: [-28.0, 0.0, 28.0])

    @property
    def s_ball(self):  # y of the ball centres relative to the finger plane
        return self.W / 2 + BALL_R + 0.5

    @property
    def y_horn(self):  # horn lever mid-plane: just inside the ball so the ball sits on its stud
        return self.s_ball - BALL_R - HORN_T / 2 - 0.3

    @property
    def x_sh(self):
        return -self.e + self.r_h

    def hdir(self, side):
        """Horn direction at rest: '+' servo palmar of the rod line, horn points -X; '-' servo dorsal, horn points +X."""
        return -1 if (side > 0 or not self.dorsal_minus) else 1

    def xs(self, side):
        return -self.e - self.hdir(side) * self.r_h


def make_geom(d: Design) -> HandGeom:
    dmin, dmax = d.spec["object_diam_mm"]
    g = HandGeom(L1=d.L1, L2=d.L2, W=d.W, T=d.T, servo=d.servo)
    # the fixed distal bend curls the open fingertips inward by L2*sin(bend) on each side
    g.S_h = dmax + d.T + 2 * d.L2 * math.sin(math.radians(g.bend_deg)) + 8
    n = d.spec["n_fingers"] - 1
    g.ys = [(k - (n - 1) / 2) * g.pitch for k in range(n)]
    return g


# ------------------------------------------------------------------ kinematics
def _R(axis, a):
    c, s = math.cos(a), math.sin(a)
    if axis == "x":
        return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])  # about +Y: z->x positive


def ear_world(g: HandGeom, side, abd, flex):
    """Ball centre on the finger (finger-module frame, origin at the MCP)."""
    p = np.array([-g.e, side * g.s_ball, 0.0])
    p = _R("y", flex) @ p
    za = np.array([0, 0, g.Z_A])
    return _R("x", abd) @ (p - za) + za


def horn_tip(g: HandGeom, side, alpha):
    """Horn tip; at alpha = 0 it sits under the ear (x = -e); +alpha lifts the tip (+Z) for both servos."""
    z = g.z1 if side > 0 else g.z2
    return np.array([g.xs(side) + g.hdir(side) * g.r_h * math.cos(alpha), side * g.s_ball, z + g.r_h * math.sin(alpha)])


def rod_len(g, side):
    return float(np.linalg.norm(ear_world(g, side, 0, 0) - horn_tip(g, side, 0)))


def ik(g: HandGeom, abd, flex):
    """(abduction, flexion) [rad] -> horn angles (alpha+, alpha-) [rad], closed form per servo."""
    out = []
    for side in (1, -1):
        P = ear_world(g, side, abd, flex)
        Rr = rod_len(g, side)
        z = g.z1 if side > 0 else g.z2
        c = np.array([g.xs(side), side * g.s_ball, z])
        # tip = c + r(dir cos a, 0, sin a); |tip - P|^2 = R^2  ->  A cos a + B sin a = K
        dvec = P - c
        A, B = g.hdir(side) * dvec[0], dvec[2]
        K = (g.r_h ** 2 + dvec @ dvec - Rr ** 2) / (2 * g.r_h)
        Rm = math.hypot(A, B)
        if Rm < 1e-9 or abs(K / Rm) > 1:
            return None
        base = math.atan2(B, A)
        cands = [base + math.acos(K / Rm), base - math.acos(K / Rm)]
        cands = [(a + math.pi) % (2 * math.pi) - math.pi for a in cands]
        out.append(min(cands, key=abs))
    return tuple(out)


def workspace(g: HandGeom, flex_max=90, abd_max=20):
    """Map reachable (abd, flex) with horn angles within +/-80 deg and rod transmission ok."""
    rows = []
    for flex in range(0, flex_max + 1, 5):
        for abd in range(-abd_max, abd_max + 1, 5):
            a = ik(g, math.radians(abd), math.radians(flex))
            ok = a is not None and all(abs(math.degrees(v)) <= 80 for v in a)
            rows.append({"flex": flex, "abd": abd, "ok": ok,
                         "horn_deg": None if a is None else [round(math.degrees(v), 1) for v in a]})
    return rows


def jacobian_torque(g: HandGeom, tau_servo, flex=0.4, abd=0.0, h=1e-4):
    """Finger torques available from servo torques via virtual work: tau_q = J^T tau_s, J = d alpha/d q."""
    a0 = np.array(ik(g, abd, flex))
    J = np.zeros((2, 2))
    for k, (da, df) in enumerate(((h, 0), (0, h))):
        a1 = np.array(ik(g, abd + da, flex + df))
        J[:, k] = (a1 - a0) / h
    # both servos at full (derated) torque in the direction that helps the joint
    t_abd = float(np.abs(J[:, 0]).sum() * tau_servo)
    t_flex = float(np.abs(J[:, 1]).sum() * tau_servo)
    return {"J": J.round(3).tolist(), "flex_torque_nm": round(t_flex, 4), "abd_torque_nm": round(t_abd, 4)}


# ------------------------------------------------------------------ CAD
def finger_rigid(g: HandGeom, pad=False):
    """One curved rigid finger with base fork and two dorsal ears carrying ball studs."""
    T, W, L1, L2, c = g.T, g.W, g.L1, g.L2, g.c
    prox = bx(-T / 2, T / 2, -W / 2, W / 2, 0, L1) + cyl_y(0, 0, T / 2, -W / 2, W / 2)
    prox = bevel_y((prox + cyl_y(0, L1, T / 2, -W / 2, W / 2)).clean())
    dist = (distal_segment(T, W, L2, 0) + bevel_y(cyl_y(0, 0, T / 2, -W / 2, W / 2)))
    dist = Pos(0, 0, L1) * Rot(0, g.bend_deg, 0) * dist
    f = prox + dist
    # fork slot for the knuckle post + flexion pin
    f -= bx(-T / 2 - 1, T / 2 + 1, -(g.tongue_w / 2 + c), g.tongue_w / 2 + c, -T / 2 - 1, T / 2 + c + 0.5)
    f -= cyl_y(0, 0, FREE / 2, -W / 2 - 1, 0)
    f -= cyl_y(0, 0, TAP / 2, 0, W / 2 + 1)
    # dorsal ears on both cheeks, tapped for M2 ball studs along +/-Y
    for sgn in (1, -1):
        y0, y1 = sorted((sgn * (g.tongue_w / 2 + c), sgn * W / 2))
        ear = bx(-g.e - 3, -T / 2 + 0.5, y0, y1, -3, 3) + cyl_y(-g.e, 0, 3, y0, y1)
        f += ear
        f -= cyl_y(-g.e, 0, TAP / 2, y0 - 1, y1 + 1)
    if pad:
        f = f  # pads exported separately
    return f


def finger_pad(g: HandGeom):
    p = bx(g.T / 2, g.T / 2 + 1.5, -g.W / 2 + BEVEL, g.W / 2 - BEVEL, 4, g.L2 - TIP_R)
    return Pos(0, 0, g.L1) * Rot(0, g.bend_deg, 0) * p


def knuckle(g: HandGeom):
    w, t = g.tongue_w, 8.0
    k = bx(-t / 2, t / 2, -w / 2, w / 2, g.Z_A, 0) + cyl_x(0, g.Z_A, w / 2 if w / 2 < t / 2 else t / 2, -t / 2, t / 2) \
        + cyl_y(0, 0, t / 2, -w / 2, w / 2)
    k -= cyl_x(0, g.Z_A, FREE / 2, -t, t)       # abduction pin (through the palm lugs)
    k -= cyl_y(0, 0, FREE / 2, -w, w)           # flexion pin (through the finger fork)
    return k


def horn_lever(g: HandGeom):
    """Printed lever screwed to the servo's round horn; in the XZ plane, pointing -X at rest."""
    r = g.r_h
    h = bx(-r, 0, -HORN_T / 2, HORN_T / 2, -3, 3) + cyl_y(0, 0, 5.5, -HORN_T / 2, HORN_T / 2) + cyl_y(-r, 0, 3, -HORN_T / 2, HORN_T / 2)
    h -= cyl_y(-r, 0, TAP / 2, -2, 2)
    h -= cyl_y(0, 0, 1.2, -2, 2)
    return h


def servo_body(g: HandGeom, side):
    """Servo dummy in module frame: shaft along +Y (side=+1) or -Y (side=-1)."""
    s = CATALOG["servos"][g.servo]
    L, Wd, H = s["body_mm"]
    off = s["shaft_offset_mm"]
    z = g.z1 if side > 0 else g.z2
    y_top = side * (g.y_horn - HORN_T / 2 - 3.0)
    y0, y1 = sorted((y_top, y_top - side * H))
    cx = g.xs(side) - g.hdir(side) * off
    body = bx(cx - L / 2, cx + L / 2, y0, y1, z - Wd / 2, z + Wd / 2)
    yt = y_top - side * (H - s["tab_z_from_bottom_mm"])
    ty0, ty1 = sorted((yt, yt + side * s["tab_thk_mm"]))
    tabs = bx(cx - s["tab_len_mm"] / 2, cx + s["tab_len_mm"] / 2, ty0, ty1, z - Wd / 2, z + Wd / 2)
    by0, by1 = sorted((y_top, side * (g.y_horn - HORN_T / 2)))
    return body + tabs + cyl_y(g.xs(side), z, 2.5, by0, by1)


def palm_block(g: HandGeom, ys, mirrored=False):
    """Palm for a row of finger modules at the given y offsets (module frame x)."""
    s = CATALOG["servos"][g.servo]
    L, Wd, H = s["body_mm"]
    off = s["shaft_offset_mm"]
    top = g.Z_A - 4.0
    bot = g.z2 - Wd / 2 - 4
    x0 = g.xs(-1) - off - s["tab_len_mm"] / 2 - 3
    x1 = g.xs(1) + off + s["tab_len_mm"] / 2 + 3
    half = max(g.pitch / 2, g.s_ball + 3.75) + 2.5
    y0, y1 = min(ys) - half, max(ys) + half + 6.5     # +6.5: solid wall for the plate screws beside the lower servo
    p = bx(x0, x1, y0, y1, bot, top)
    p = chamfer(p.edges().filter_by(Axis.Z), 2.0)
    p = chamfer(p.faces().sort_by(Axis.Z)[-1].edges(), 0.8)
    for yj in ys:
        # abduction lugs (front and back of the knuckle post)
        for sx in (1, -1):
            xa, xb = sorted((sx * (4.0 + g.c), sx * (4.0 + g.c + 3.0)))
            lug = bx(xa, xb, yj - g.tongue_w / 2, yj + g.tongue_w / 2, top - 2.0, g.Z_A) + cyl_x(yj, g.Z_A, g.tongue_w / 2 if g.tongue_w < 8 else 4.0, xa, xb)
            lug -= cyl_x(yj, g.Z_A, (TAP if sx > 0 else FREE) / 2, xa - 1, xb + 1)
            p += lug
        for side in (1, -1):
            z = g.z1 if side > 0 else g.z2
            # servo pocket incl. tabs, open towards +X so the servo slides in; a cover plate retains it
            sb = servo_body(g, side)
            bb = sb.bounding_box()
            if side > 0:   # palmar pocket opens to +X
                p -= bx(bb.min.X - 0.4, x1 + 1, yj + bb.min.Y - 0.4, yj + bb.max.Y + 0.4, bb.min.Z - 0.4, bb.max.Z + 0.4)
            else:          # dorsal pocket opens to -X
                p -= bx(x0 - 1, bb.max.X + 0.4, yj + bb.min.Y - 0.4, yj + bb.max.Y + 0.4, bb.min.Z - 0.4, bb.max.Z + 0.4)
            # horn sweep and rod channel
            yh = yj + side * g.y_horn
            yb = yj + side * g.s_ball
            p -= Pos(0, yh, 0) * cyl_y(g.xs(side), z, g.r_h + 4.0, -HORN_T / 2 - 1.0, HORN_T / 2 + 1.0)
            p -= Pos(0, yb, 0) * cyl_y(g.xs(side), z, g.r_h + 4.0, -BALL_R - 1.0, BALL_R + 1.0)
            p -= bx(-g.e - 5.5, 3.5, yb - 3.75, yb + 3.75, z, top + 1)
    # cover plate screw taps on the +X face
    for yy in (y0 + 4, y1 - 4):
        for zz in (bot + 4, top - 4):
            p -= cyl_x(yy, zz, TAP / 2, x1 - 6, x1 + 1)
    return p


PLATE_T = 5.0


def _screw_spots(block, n=4, depth=9.0, wall=2.0, step=0.5):
    """Up to n spread-out (x, y) spots on the block's underside where a screw boss is fully solid:
    `depth` mm of material with `wall` mm radius all round. Sampled on the mesh, then confirmed on the B-rep."""
    from .render import to_mesh
    m = to_mesh(block)
    lo, hi = m.bounds
    xs, ys = np.arange(lo[0] + wall + 0.6, hi[0] - wall - 0.5, step), np.arange(lo[1] + wall + 0.6, hi[1] - wall - 0.5, step)
    ang = np.linspace(0, 2 * math.pi, 8, endpoint=False)
    ring = np.array([[0, 0]] + [[wall * math.cos(a), wall * math.sin(a)] for a in ang])
    zs = lo[2] + np.array([0.2, depth / 3, 2 * depth / 3, depth])
    grid = np.array([(x, y) for x in xs for y in ys])
    ok = np.ones(len(grid), bool)
    for z in zs[::-1]:                      # deepest first: it rejects most spots
        for r in ring:
            idx = np.flatnonzero(ok)
            if len(idx) == 0:
                return []
            q = np.column_stack([grid[idx] + r, np.full(len(idx), z)])
            ok[idx] = m.contains(q)
    pts = [tuple(map(float, q)) for q in grid[ok]]
    chosen = []
    for sx, sy in ((-1, -1), (1, 1), (-1, 1), (1, -1))[:n]:   # the solid spot nearest each corner
        for x, y in sorted(pts, key=lambda p: -(sx * p[0] + sy * p[1]))[:20]:
            if all(math.hypot(x - u, y - v) > 6 for u, v in chosen):
                boss = Pos(x, y, float(lo[2]) + depth / 2) * Cylinder(wall - 0.05, depth)
                if (boss - block).volume < 0.5:
                    chosen.append((x, y))
                    break
    return chosen


def chassis(g: HandGeom):
    """The two palm blocks (thumb in its own module frame) and the plate that joins them.
    Returns (palm_fingers, palm_thumb, plate, screw positions in the hand frame)."""
    pf, pt = palm_block(g, g.ys), palm_block(g, [0.0])
    sf, st = _screw_spots(pf), _screw_spots(pt)
    bf, bt = pf.bounding_box(), pt.bounding_box()
    bot = bf.min.Z
    corners = [(bf.min.X, bf.min.Y), (bf.min.X, bf.max.Y), (bf.max.X, bf.min.Y), (bf.max.X, bf.max.Y),
               (g.S_h - bt.min.X, bt.min.Y), (g.S_h - bt.min.X, bt.max.Y), (g.S_h - bt.max.X, bt.min.Y), (g.S_h - bt.max.X, bt.max.Y)]
    r = 5.0
    cx, cy = [c[0] for c in corners], [c[1] for c in corners]
    mid = ((min(cx) + max(cx)) / 2, (min(cy) + max(cy)) / 2)
    edges = [e for x, y in corners for e in (Pos(x + (r if x < mid[0] else -r), y + (r if y < mid[1] else -r)) * Circle(r)).edges()]
    plate = Pos(0, 0, bot - PLATE_T) * extrude(make_hull(edges), PLATE_T)
    plate = chamfer(plate.faces().sort_by(Axis.Z)[0].edges(), 1.0)
    # windows under every horn and rod sweep (the lower horns reach below the blocks)
    for x0, ys, mir in ((0.0, g.ys, 1), (g.S_h, [0.0], -1)):
        for yj in ys:
            for side in (1, -1):
                z = g.z1 if side > 0 else g.z2
                for yc, hw in ((g.y_horn, HORN_T / 2 + 1.0), (g.s_ball, BALL_R + 1.0)):
                    plate -= Pos(x0 + mir * g.xs(side), yj + side * yc, z) * (Rot(90, 0, 0) * Cylinder(g.r_h + 4.0, 2 * hw))
    # lightening slots across the open middle
    lo, hi = bf.max.X + 5, g.S_h - bt.max.X - 5
    n = int((hi - lo) // 9)
    for k in range(n):
        slot = Pos((lo + hi) / 2 + (k - (n - 1) / 2) * 9.0, 0, bot - PLATE_T / 2) * Box(4.5, 0.55 * bt.size.Y, PLATE_T + 2)
        plate -= fillet(slot.edges().filter_by(Axis.Z), 2.2)
    screws = [(x, y) for x, y in sf] + [(g.S_h - x, y) for x, y in st]
    for x, y in screws:
        plate -= Pos(x, y, bot - PLATE_T / 2) * Cylinder(FREE / 2, PLATE_T + 2)
        plate -= Pos(x, y, bot - PLATE_T + 1.1) * Cylinder(2.2, 2.2)       # screw head recess
    for x, y in sf:
        pf -= Pos(x, y, bot + 4.4) * Cylinder(TAP / 2, 8.8)
    for x, y in st:
        pt -= Pos(x, y, bot + 4.4) * Cylinder(TAP / 2, 8.8)
    return pf, pt, plate, screws


def hand_parts(g: HandGeom):
    return {"finger": finger_rigid(g), "pad": finger_pad(g), "knuckle": knuckle(g), "horn": horn_lever(g),
            "servo+": servo_body(g, 1), "servo-": servo_body(g, -1)}


def rod_shape(a, b):
    a, b = np.asarray(a), np.asarray(b)
    v = b - a
    L = float(np.linalg.norm(v))
    pitch = math.degrees(math.atan2(math.hypot(v[0], v[1]), v[2]))
    yaw = math.degrees(math.atan2(v[1], v[0]))
    rod = Pos(*a) * Rot(0, 0, yaw) * Rot(0, pitch, 0) * Pos(0, 0, L / 2) * Cylinder(1.25, max(L - 2 * BALL_R, 1))
    return rod + Pos(*a) * Sphere(BALL_R) + Pos(*b) * Sphere(BALL_R)


def module_assembly(g: HandGeom, parts, abd_deg, flex_deg, with_servos=True):
    abd, flex = math.radians(abd_deg), math.radians(flex_deg)
    al = ik(g, abd, flex)
    out = {}
    za = g.Z_A
    fing = Rot(0, flex_deg, 0) * parts["finger"]
    fing = Pos(0, 0, za) * Rot(abd_deg, 0, 0) * Pos(0, 0, -za) * fing
    out["finger"] = fing
    out["knuckle"] = Pos(0, 0, za) * Rot(abd_deg, 0, 0) * Pos(0, 0, -za) * parts["knuckle"]
    if al is None:
        return out, None
    for side, a in zip((1, -1), al):
        z = g.z1 if side > 0 else g.z2
        lever = parts["horn"] if side > 0 else Rot(0, 0, 180) * parts["horn"]
        horn = Pos(g.xs(side), side * g.y_horn, z) * Rot(0, -g.hdir(side) * math.degrees(a), 0) * lever
        out[f"horn{'+' if side > 0 else '-'}"] = horn
        out[f"rod{'+' if side > 0 else '-'}"] = rod_shape(horn_tip(g, side, a), ear_world(g, side, abd, flex))
        if with_servos:
            out[f"servo{'+' if side > 0 else '-'}"] = parts[f"servo{'+' if side > 0 else '-'}"]
    return out, al


def hand_assembly(g: HandGeom, parts, fingers_deg, thumb_deg, abd_deg=(0, 0, 0)):
    """Full hand: finger row at x=0, thumb module mirrored at x=S_h. Returns name -> (shape, rgba)."""
    out = {}
    cols = {"finger": (0.25, 0.55, 0.9, 1), "knuckle": (0.85, 0.85, 0.3, 1), "horn+": (0.95, 0.55, 0.15, 1),
            "horn-": (0.95, 0.55, 0.15, 1), "rod+": (0.6, 0.6, 0.65, 1), "rod-": (0.6, 0.6, 0.65, 1),
            "servo+": (0.1, 0.1, 0.12, 1), "servo-": (0.1, 0.1, 0.12, 1)}
    for j, yj in enumerate(g.ys):
        mod, _ = module_assembly(g, parts, abd_deg[j] if j < len(abd_deg) else 0, fingers_deg)
        for k, v in mod.items():
            out[f"f{j}_{k}"] = (Pos(0, yj, 0) * v, cols[k])
    mod, _ = module_assembly(g, parts, 0, thumb_deg)
    for k, v in mod.items():
        out[f"thumb_{k}"] = (Pos(g.S_h, 0, 0) * mirror(v, Plane.YZ), cols[k])
    pf, pt, plate, _ = chassis(g)
    out["palm"] = (pf, (0.75, 0.75, 0.78, 1))
    out["palm_thumb"] = (Pos(g.S_h, 0, 0) * mirror(pt, Plane.YZ), (0.75, 0.75, 0.78, 1))
    out["chassis_plate"] = (plate, (0.75, 0.75, 0.78, 1))
    return out


# ------------------------------------------------------------------ MuJoCo (closed-loop differential)
def hand_mjcf(g: HandGeom, d: Design, meshdir: Path, obj: dict | None, torque_scale=0.5, friction=0.9, timestep=0.0005):
    mm = 0.001
    from .sizing import usable_torque
    tau = min(servo_torque(g.servo, d.servo_v)[0] * torque_scale, usable_torque(g.servo, d.servo_v))
    dens = CATALOG["materials"]["PLA"]["density_g_cm3"] * 1000 * 0.55
    Rp, Rm = rod_len(g, 1), rod_len(g, -1)

    def module(name, mir):
        sx = -1 if mir else 1
        ay = "0 -1 0" if mir else "0 1 0"
        b = f"""
        <body name="{name}_knuckle" pos="0 0 {g.Z_A*mm}">
          <joint name="{name}_abd" axis="1 0 0" range="-25 25" damping="0.02" armature="0.0003"/>
          <geom type="box" size="{4*mm} {g.tongue_w/2*mm} {abs(g.Z_A)/2*mm}" pos="0 0 {-g.Z_A/2*mm}" density="{dens:.0f}" contype="0" conaffinity="0" rgba="0.85 0.85 0.3 1"/>
          <body name="{name}_finger" pos="0 0 {-g.Z_A*mm}">
            <joint name="{name}_flex" axis="{ay}" range="-5 100" damping="0.02" armature="0.0003"/>
            <geom type="mesh" mesh="seg_prox{'_m' if mir else ''}" density="{dens:.0f}" rgba="0.25 0.55 0.9 1" friction="0.5 0.005 0.0001"/>
            <geom type="mesh" mesh="seg_dist{'_m' if mir else ''}" density="{dens:.0f}" rgba="0.25 0.55 0.9 1" friction="0.5 0.005 0.0001"/>
            <geom type="mesh" mesh="pad{'_m' if mir else ''}" density="1210" rgba="0.15 0.15 0.15 1" friction="{friction} 0.005 0.0001"/>
            <site name="{name}_ear+" pos="{sx*-g.e*mm} {g.s_ball*mm} 0" size="0.0015"/>
            <site name="{name}_ear-" pos="{sx*-g.e*mm} {-g.s_ball*mm} 0" size="0.0015"/>
          </body>
        </body>"""
        for side, R in ((1, Rp), (-1, Rm)):
            z = g.z1 if side > 0 else g.z2
            sg = "p" if side > 0 else "m"
            # horn hinge: +ctrl lifts the tip for both servos (axis chosen so)
            hd = g.hdir(side)
            axis = f"0 {-hd*sx} 0"
            b += f"""
        <body name="{name}_horn{sg}" pos="{sx*g.xs(side)*mm} {side*g.s_ball*mm} {z*mm}">
          <joint name="{name}_servo{sg}" axis="{axis}" range="-90 90" damping="0.01" armature="0.0005"/>
          <geom type="capsule" fromto="0 0 0 {hd*sx*g.r_h*mm} 0 0" size="0.002" density="{dens:.0f}" contype="0" conaffinity="0" rgba="0.95 0.55 0.15 1"/>
          <body name="{name}_rod{sg}" pos="{hd*sx*g.r_h*mm} 0 0">
            <joint name="{name}_ball{sg}" type="ball" damping="0.0005"/>
            <geom type="capsule" fromto="0 0 0 0 0 {R*mm}" size="0.00125" mass="0.002" contype="0" conaffinity="0" rgba="0.6 0.6 0.65 1"/>
            <site name="{name}_rodtop{sg}" pos="0 0 {R*mm}" size="0.0015"/>
          </body>
        </body>"""
        return b

    fingers = "".join(f'\n      <body name="f{j}" pos="0 {yj*mm} 0">{module(f"f{j}", False)}\n      </body>' for j, yj in enumerate(g.ys))
    fingers += f'\n      <body name="th" pos="{g.S_h*mm} 0 0">{module("th", True)}\n      </body>'
    names = [f"f{j}" for j in range(len(g.ys))] + ["th"]
    eq = "".join(f'\n    <connect site1="{n}_rodtop{s}" site2="{n}_ear{"+" if s == "p" else "-"}" solref="0.004 1"/>' for n in names for s in "pm")
    acts = "".join(f'\n    <position name="{n}_servo{s}" joint="{n}_servo{s}" kp="{max(1.5, 30*tau):.2f}" forcelimited="true" forcerange="{-tau:.4f} {tau:.4f}" ctrlrange="-1.4 1.4"/>' for n in names for s in "pm")
    excl = "".join(f'\n    <exclude body1="palm" body2="{n}_finger"/><exclude body1="palm" body2="{n}_knuckle"/><exclude body1="{n}_knuckle" body2="{n}_finger"/>' for n in names)
    pb_top = g.Z_A - 4
    span_y = (max(g.ys) - min(g.ys) + g.pitch) / 2
    objxml = ""
    lift_z = 0.25
    if obj:
        om = obj["mass_g"] / 1000
        if obj["type"] == "cylinder":
            og = f'<geom type="cylinder" size="{obj["d"]/2*mm} {obj["h"]/2*mm}" mass="{om}" rgba="0.9 0.3 0.3 1" friction="{friction} 0.005 0.0001"/>'
            oh = obj["h"]
        else:
            og = f'<geom type="sphere" size="{obj["d"]/2*mm}" mass="{om}" rgba="0.9 0.3 0.3 1" friction="{friction} 0.005 0.0001"/>'
            oh = obj["d"]
        objxml = f'\n    <body name="object" pos="{g.S_h/2*mm} 0 {oh/2*mm+0.0005:.4f}"><freejoint/>{og}</body>'
        lift_z = (max(4.0, oh * 0.3) + g.L1 + g.L2 * 0.8 + 2) * mm + 0.08
    xml = f"""<mujoco model="p2h_hand">
  <compiler angle="degree" meshdir="{meshdir}"/>
  <option timestep="{timestep}" cone="elliptic" impratio="5"/>
  <asset>
    <mesh name="seg_prox" file="seg_prox.stl" scale="{mm} {mm} {mm}"/><mesh name="seg_dist" file="seg_dist.stl" scale="{mm} {mm} {mm}"/><mesh name="pad" file="pad.stl" scale="{mm} {mm} {mm}"/>
    <mesh name="seg_prox_m" file="seg_prox_m.stl" scale="{mm} {mm} {mm}"/><mesh name="seg_dist_m" file="seg_dist_m.stl" scale="{mm} {mm} {mm}"/><mesh name="pad_m" file="pad_m.stl" scale="{mm} {mm} {mm}"/>
    <texture name="grid" type="2d" builtin="checker" rgb1=".85 .85 .85" rgb2=".7 .7 .7" width="256" height="256"/>
    <material name="grid" texture="grid" texrepeat="8 8"/>
  </asset>
  <worldbody>
    <light pos="0.05 -0.3 0.6" dir="0 0.4 -1"/>
    <geom type="plane" size="0.5 0.5 0.01" material="grid" friction="{friction} 0.005 0.0001"/>
    <body name="lift" pos="0 0 {lift_z:.4f}">
      <joint name="lift_z" type="slide" axis="0 0 1" range="-0.3 0.3" damping="30"/>
      <joint name="shake_x" type="slide" axis="1 0 0" range="-0.05 0.05" damping="30"/>
      <geom type="box" size="0.01 0.01 0.01" mass="0.3" contype="0" conaffinity="0"/>
      <body name="palm" euler="0 180 0" pos="{g.S_h*mm} 0 0">
        <geom type="box" pos="{-0.004} 0 {(pb_top-6)*mm}" size="{0.012} {span_y*mm} {0.006}" density="{dens:.0f}" rgba="0.75 0.75 0.78 1"/>
        <geom type="box" pos="{(g.S_h+0.004)*mm} 0 {(pb_top-6)*mm}" size="{0.012} {0.016} {0.006}" density="{dens:.0f}" rgba="0.75 0.75 0.78 1"/>
        <geom type="box" pos="{g.S_h/2*mm} 0 {(pb_top-14)*mm}" size="{g.S_h/2*mm} {0.012} {0.0025}" density="{dens:.0f}" rgba="0.75 0.75 0.78 1"/>{fingers}
      </body>
    </body>{objxml}
  </worldbody>
  <contact>{excl}
  </contact>
  <equality>{eq}
  </equality>
  <actuator>
    <position name="lift" joint="lift_z" kp="6000" ctrlrange="-0.3 0.3"/>{acts}
    <position name="shake" joint="shake_x" kp="6000" ctrlrange="-0.05 0.05"/>
  </actuator>
</mujoco>"""
    return xml


def export_segments(g: HandGeom, outdir: Path):
    """Collision meshes: the rigid finger split into two convex-ish segments + pad (and mirrored)."""
    outdir.mkdir(parents=True, exist_ok=True)
    T, W = g.T, g.W
    seg_p = bx(-T / 2, T / 2, -W / 2, W / 2, 0, g.L1) + cyl_y(0, 0, T / 2, -W / 2, W / 2)
    seg_d = Pos(0, 0, g.L1) * Rot(0, g.bend_deg, 0) * distal_segment(T, W, g.L2, 0)
    pads = finger_pad(g)
    for n, s in (("seg_prox", seg_p), ("seg_dist", seg_d), ("pad", pads)):
        export_stl(s, str(outdir / f"{n}.stl"))
        export_stl(mirror(s, Plane.YZ), str(outdir / f"{n}_m.stl"))
