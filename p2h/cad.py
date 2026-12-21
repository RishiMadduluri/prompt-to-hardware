"""Stage 3: parametric CAD (build123d / OpenCascade B-rep), all dimensions in mm.

Finger frame: MCP axis = +Y through the origin, finger along +Z when straight,
flexion is a positive rotation about +Y (fingertip moves toward +X = palmar side).
Stack on the +Y side of each finger: finger | 0.4 gap | coupling link | 0.4 gap | idler plate.
The servo sits on the -Y side with its shaft on the MCP axis; its horn is screwed into a
pocket on the proximal phalanx.
"""
from __future__ import annotations

import math

from build123d import (Axis, Box, Circle, Compound, Cylinder, Plane, Polyline, Pos, Rot, chamfer,
                       export_step, export_stl, extrude, fillet, make_hull, mirror)

from .sizing import CATALOG, Design, solve_fourbar

GAP = 0.4
TL = 2.5      # link thickness (y)
TP = 3.0      # idler plate thickness (y)
TAP = 1.7     # M2 self-tapping hole in PLA
FREE = 2.3    # M2 clearance hole
BASE_T = 4.0  # base plate thickness
BEVEL = 1.2   # chamfer on the side faces of the fingers (no sharp edges, easy to print)
TIP_R = 3.5   # fingertip radius after the dorsal taper


def bx(x0, x1, y0, y1, z0, z1):
    return Pos((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2) * Box(abs(x1 - x0), abs(y1 - y0), abs(z1 - z0))


def cyl_y(x, z, r, y0, y1):
    return Pos(x, (y0 + y1) / 2, z) * (Rot(90, 0, 0) * Cylinder(r, abs(y1 - y0)))


def bevel_y(s, c=BEVEL):
    """Chamfer the outline of both side (+/-Y) faces."""
    bb = s.bounding_box().size
    c = min(c, 0.2 * bb.X, 0.2 * bb.Y)          # thin parts still build, so the wall check can judge them
    f = s.faces().sort_by(Axis.Y)
    return chamfer(f[0].edges() + f[-1].edges(), c)


def hull_y(circles, points, y0, y1):
    """Convex hull, in the XZ plane, of circles (x, z, r) and points (x, z), extruded from y0 to y1."""
    # Plane.XZ has normal -Y and local (x, y) = world (x, z)
    edges = [e for x, z, r in circles for e in (Pos(x, z) * Circle(r)).edges()]
    if points:
        edges += list(Polyline(*points, close=True).edges())
    return Pos(0, y1, 0) * (Plane.XZ * extrude(make_hull(edges), abs(y1 - y0)))


def distal_segment(T, W, L2, z0, bevel=BEVEL):
    """Tapered fingertip from z0 to L2: flat palmar face at x = +T/2, dorsal side sloping to a TIP_R nose."""
    r = min(TIP_R, T / 2)
    zs = z0 + 0.35 * (L2 - z0)          # taper starts here
    return bevel_y(hull_y([(T / 2 - r, L2 - r, r)], [(-T / 2, z0), (T / 2, z0), (-T / 2, zs)], -W / 2, W / 2), bevel)


def y_link(d: Design):
    return d.W / 2 + GAP + TL / 2


def y_plate(d: Design):
    y0 = d.W / 2 + GAP + TL + GAP
    return y0, y0 + TP


def base_top(d: Design):
    """Top of the base plate: below the finger's swept base and below the servo body."""
    wd = CATALOG["servos"][d.servo]["body_mm"][1]
    return min(-d.T / 2 - 1.0, -wd / 2 - 1.5)


def servo_info(d: Design):
    return CATALOG["servos"][d.servo]


# ------------------------------------------------------------------ fingers
def proximal(d: Design):
    T, W, L1, c = d.T, d.W, d.L1, d.clearance
    p = bx(-T / 2, T / 2, -W / 2, W / 2, 0, L1) + cyl_y(0, 0, T / 2, -W / 2, W / 2) + cyl_y(0, L1, T / 2, -W / 2, W / 2)
    p = bevel_y(p.clean())
    # fork slot for the distal tongue
    p -= bx(-T / 2 - 1, T / 2 + 1, -(d.tongue_w / 2 + c), d.tongue_w / 2 + c, L1 - T / 2 - c - 0.5, L1 + T / 2 + 1)
    # PIP pin: free hole in -Y cheek, tap in +Y cheek (screw head on -Y side, tip flush on +Y)
    p -= cyl_y(0, L1, FREE / 2, -W / 2 - 1, 0)
    p -= cyl_y(0, L1, TAP / 2, 0, W / 2 + 1)
    # MCP idler tap (+Y face) for the screw that comes through the idler plate
    p -= cyl_y(0, 0, TAP / 2, W / 2 - 6, W / 2 + 1)
    # servo horn pocket (-Y face): hub + single arm along +Z, 1.8 mm deep (horn dims: measure yours)
    hub_r, arm_len, depth = 3.7, 16.0, 1.8
    p -= cyl_y(0, 0, hub_r, -W / 2 - 1, -W / 2 + depth)
    p -= bx(-2.9, 2.9, -W / 2 - 1, -W / 2 + depth, 0, arm_len)
    p -= cyl_y(0, arm_len, 2.9, -W / 2 - 1, -W / 2 + depth)
    p -= cyl_y(0, 0, 2.6, -W / 2 - 1, -W / 2 + depth + 2.5)          # horn screw head
    for zz in (9.0, 13.0):                                             # horn-to-finger screws
        p -= cyl_y(0, zz, 0.75, -W / 2 - 1, -W / 2 + 7)
    return p


def distal(d: Design):
    T, W, L2, c, wt = d.T, d.W, d.L2, d.clearance, d.tongue_w
    z_full = T / 2 + c + 0.5
    p = bx(-T / 2, T / 2, -wt / 2, wt / 2, 0, z_full + 1) + cyl_y(0, 0, T / 2, -wt / 2, wt / 2)
    p += distal_segment(T, W, L2, z_full)
    # PIP bore
    p -= cyl_y(0, 0, FREE / 2, -W, W)
    # dorsal knuckle ear carrying the coupler pivot D
    dx, dz = d.fourbar.D
    ear_r = 3.0
    p += bx(dx - ear_r + 0.5, -T / 2 - 1.0, -W / 2, W / 2, dz - ear_r, dz + ear_r) + cyl_y(dx, dz, ear_r, -W / 2, W / 2)
    # gusset from the ear into the back of the fingertip (above the fork, so it never meets the proximal)
    p += hull_y([], [(dx - 1.5, dz + ear_r - 0.4), (-T / 2 - 1.0, dz), (-T / 2 - 1.0, z_full), (-T / 2 + 1.0, z_full),
                     (-T / 2 + 1.0, z_full + 6)], -W / 2 + BEVEL, W / 2 - BEVEL)
    p += bx(-T / 2 - 1.2, -T / 2 + 0.5, -wt / 2, wt / 2, dz - ear_r, dz + ear_r)  # bridge inside the slot
    p -= cyl_y(dx, dz, TAP / 2, W / 2 - 6, W / 2 + 1)
    return p


PAD_T = 1.5


def pad_box(d: Design):
    """TPU fingertip pad glued to the distal's palmar face: (x0, x1, y0, y1, z0, z1) in distal frame."""
    z0 = d.T / 2 + d.clearance + 1.5
    return (d.T / 2, d.T / 2 + PAD_T, -d.W / 2 + BEVEL, d.W / 2 - BEVEL, z0, d.L2 - TIP_R)


def pad(d: Design):
    x0, x1, y0, y1, z0, z1 = pad_box(d)
    return bx(x0, x1, y0, y1, z0, z1)


def link(d: Design):
    fb = d.fourbar
    w = 5.0
    L = fb.Lc
    s = bx(-w / 2, w / 2, -TL / 2, TL / 2, 0, L) + cyl_y(0, 0, w / 2, -TL / 2, TL / 2) + cyl_y(0, L, w / 2, -TL / 2, TL / 2)
    s -= cyl_y(0, 0, FREE / 2, -TL, TL)
    s -= cyl_y(0, L, FREE / 2, -TL, TL)
    return s


def link_pose(d: Design, th1):
    """World placement (in finger frame) of the link for proximal angle th1 (rad)."""
    fb = d.fourbar
    t2 = finger_theta2(d, th1)
    P = (d.L1 * math.sin(th1), d.L1 * math.cos(th1))
    phi = th1 + t2
    dx, dz = fb.D
    Dw = (P[0] + dx * math.cos(phi) + dz * math.sin(phi), P[1] - dx * math.sin(phi) + dz * math.cos(phi))
    gx, gz = fb.G
    a = math.degrees(math.atan2(Dw[0] - gx, Dw[1] - gz))
    return Pos(gx, y_link(d), gz) * Rot(0, a, 0), Dw


def finger_theta2(d: Design, th1):
    fb = d.fourbar
    if th1 == 0:
        return 0.0
    # march from 0 to keep the right branch
    prev, n = 0.0, max(2, int(abs(math.degrees(th1)) / 2))
    for k in range(1, n + 1):
        t = th1 * k / n
        sol = solve_fourbar(d.L1, fb.G, fb.D, fb.Lc, t)
        if sol is None:
            return prev
        prev = sol if not isinstance(sol, list) else min(sol, key=lambda q: abs(q - prev))
    return prev


def servo_dummy(d: Design):
    """Simplified servo body + tabs + shaft boss, for interference checks and renders."""
    s = servo_info(d)
    L, Wd, H = s["body_mm"]
    off = s["shaft_offset_mm"]
    y_top = -d.W / 2 - 3.0
    # body long axis along -X (outward), so body centre at x = -off
    body = bx(-off - L / 2, -off + L / 2, y_top - H, y_top, -Wd / 2, Wd / 2)
    yt = y_top - H + s["tab_z_from_bottom_mm"]
    tabs = bx(-off - s["tab_len_mm"] / 2, -off + s["tab_len_mm"] / 2, yt - s["tab_thk_mm"], yt, -Wd / 2, Wd / 2)
    boss = cyl_y(0, 0, 2.5, y_top, -d.W / 2 - 0.2)
    return body + tabs + boss, yt - s["tab_thk_mm"]


# ------------------------------------------------------------------ gripper base
def finger_frames(d: Design):
    """List of (name, x_mcp, mirrored) for the gripper."""
    return [("A", -d.S / 2, False), ("B", d.S / 2, True)]


def base_gripper(d: Design):
    s = servo_info(d)
    L, Wd, H = s["body_mm"]
    off = s["shaft_offset_mm"]
    _, y_tab_bottom = servo_dummy(d)
    z_top = base_top(d)
    yp0, yp1 = y_plate(d)
    wall_t = 3.0
    y_w0, y_w1 = y_tab_bottom - wall_t, y_tab_bottom
    xs = [x for _, x, _ in finger_frames(d)]
    x_min = min(xs) - off - s["tab_len_mm"] / 2 - 4
    x_max = max(xs) + off + s["tab_len_mm"] / 2 + 4
    base = bx(x_min, x_max, y_w0 - 2, yp1 + 2, z_top - BASE_T, z_top)
    base = fillet(base.edges().filter_by(Axis.Z), 5.0)
    base = chamfer(base.faces().sort_by(Axis.Z)[-1].edges(), 0.8)
    # lightening slots between the two finger stations
    inner = (max(xs) - min(xs)) / 2 - 13.0
    n_slot = int(2 * inner // 9)
    for k in range(n_slot):
        cx = (k - (n_slot - 1) / 2) * 9.0
        slot = Pos(cx, (y_w0 + yp1) / 2, z_top - BASE_T / 2) * Box(4.5, (yp1 - y_w0) - 12, BASE_T + 2)
        base -= fillet(slot.edges().filter_by(Axis.Z), 2.2)
    gx, gz = d.fourbar.G
    for name, xm, mir in finger_frames(d):
        sg = -1 if mir else 1
        # servo wall with body cutout and tab screw taps
        cx = xm - sg * off
        wall = bx(cx - s["tab_len_mm"] / 2 - 2, cx + s["tab_len_mm"] / 2 + 2, y_w0, y_w1, z_top - 0.5, Wd / 2 + 4)
        wall = fillet(wall.edges().filter_by(Axis.Y).group_by(Axis.Z)[-1], 3.0)
        wall -= bx(cx - L / 2 - 0.3, cx + L / 2 + 0.3, y_w0 - 1, y_w1 + 1, -Wd / 2 - 0.3, Wd / 2 + 0.3)
        for hx in (cx - s["tab_hole_spacing_mm"] / 2, cx + s["tab_hole_spacing_mm"] / 2):
            wall -= cyl_y(hx, 0, TAP / 2, y_w0 - 1, y_w1 + 1)
        base += wall
        # idler plate: hull-like bar from the base up to the MCP and G pivots
        g_x = xm + sg * gx
        lo_x, hi_x = min(xm, g_x) - 7.5, max(xm, g_x) + 7.5
        plate = hull_y([(xm, 0, 4.5), (g_x, gz, 4.5)], [(lo_x, z_top - 0.5), (hi_x, z_top - 0.5), ((lo_x + hi_x) / 2, z_top)], yp0, yp1)
        plate -= cyl_y(xm, 0, FREE / 2, yp0 - 1, yp1 + 1)
        plate -= cyl_y(g_x, gz, TAP / 2, yp0 - 1, yp1 + 1)
        base += plate
    # 4x M3 mounting holes for a wrist adapter
    for hx in (x_min + 5, x_max - 5):
        for hy in (y_w0 + 2, yp1 - 2):
            base -= Pos(hx, hy, z_top - BASE_T / 2) * Cylinder(1.7, BASE_T + 2)
    return base


# ------------------------------------------------------------------ assembly
def place_finger(shape, xm, mirrored):
    if mirrored:
        shape = mirror(shape, Plane.YZ)
    return Pos(xm, 0, 0) * shape


def gripper_assembly(d: Design, th1_deg=0.0, parts=None):
    """Dict name -> (shape, rgba) of the assembled gripper at proximal angle th1."""
    parts = parts or {"proximal": proximal(d), "distal": distal(d), "link": link(d), "servo": servo_dummy(d)[0]}
    th1 = math.radians(th1_deg)
    t2 = finger_theta2(d, th1)
    out = {"base": (base_gripper(d), (0.75, 0.75, 0.78, 1))}
    for name, xm, mir in finger_frames(d):
        prox = Rot(0, math.degrees(th1), 0) * parts["proximal"]
        P = (d.L1 * math.sin(th1), d.L1 * math.cos(th1))
        dist = Pos(P[0], 0, P[1]) * Rot(0, math.degrees(th1 + t2), 0) * parts["distal"]
        loc, _ = link_pose(d, th1)
        lk = loc * parts["link"]
        out[f"proximal_{name}"] = (place_finger(prox, xm, mir), (0.2, 0.45, 0.85, 1))
        out[f"distal_{name}"] = (place_finger(dist, xm, mir), (0.25, 0.6, 0.95, 1))
        out[f"link_{name}"] = (place_finger(lk, xm, mir), (0.95, 0.55, 0.15, 1))
        out[f"servo_{name}"] = (place_finger(parts["servo"], xm, mir), (0.1, 0.1, 0.12, 1))
    return out


PRINTED = ["base", "proximal_A", "distal_A", "link_A", "proximal_B", "distal_B", "link_B"]


def export_parts(d: Design, outdir):
    """STEP + STL for every printed part (in print-ready, unassembled orientation) and the assembly."""
    from pathlib import Path
    out = Path(outdir)
    (out / "step").mkdir(parents=True, exist_ok=True)
    (out / "stl").mkdir(parents=True, exist_ok=True)
    singles = {"proximal": proximal(d), "distal": distal(d), "link": link(d), "base": base_gripper(d)}
    if d.spec.get("tpu_pads"):
        singles["pad_tpu"] = pad(d)
    files = {}
    for name, shp in singles.items():
        export_step(shp, str(out / "step" / f"{name}.step"))
        export_stl(shp, str(out / "stl" / f"{name}.stl"), tolerance=0.02, angular_tolerance=0.2)
        files[name] = shp
        if name in ("proximal", "distal", "link", "pad_tpu"):
            m = mirror(shp, Plane.YZ)
            export_step(m, str(out / "step" / f"{name}_mirrored.step"))
            export_stl(m, str(out / "stl" / f"{name}_mirrored.stl"), tolerance=0.02, angular_tolerance=0.2)
    asm = gripper_assembly(d, 0.0)
    export_step(Compound(children=[s for s, _ in asm.values()]), str(out / "step" / "assembly_open.step"))
    return files
