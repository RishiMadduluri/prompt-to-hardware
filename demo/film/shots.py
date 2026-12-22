"""Render the film's shots in Blender from the scene files.

    Blender -b -P demo/film/shots.py -- --shot suite --scenes runs/film/scenes --out runs/film/frames [--scale 50] [--step 1] [--samples 32]
"""
import argparse
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Quaternion, Vector

sys.path.insert(0, str(Path(__file__).parent))
import look as L  # noqa: E402

S = L.S


def ease(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def out_expo(x):
    x = min(1.0, max(0.0, x))
    return 1.0 if x >= 1 else 1 - 2 ** (-9 * x)


def mix(a, b, x):
    return a + (b - a) * x


def cam_path(n, f, lens, fstop=None):
    """f(u) -> (target, dist, azimuth, elevation) for u in [0, 1]."""
    t, d, az, el = f(0)
    cam = L.camera(L.orbit(t, d, az, el), t, lens, fstop)
    last = None
    for k in range(n):
        t, d, az, el = f(k / max(1, n - 1))
        L.aim(cam, L.orbit(t, d, az, el), t)
        q = cam.rotation_quaternion.copy()
        if last and q.dot(last) < 0:
            cam.rotation_quaternion = q = -q
        last = q
        cam.keyframe_insert("location", frame=k); cam.keyframe_insert("rotation_quaternion", frame=k)
        if fstop:
            cam.data.dof.focus_distance = d
            cam.data.dof.keyframe_insert("focus_distance", frame=k)
    return cam


def play(D, bodies, frames, start=0):
    last = {}
    for k, fr in enumerate(frames):
        for b, q in zip(D["bodies"], fr):
            e = bodies[b]
            r = Quaternion(q[3:7])
            if b in last and r.dot(last[b]) < 0:
                r = -r
            last[b] = r
            e.location, e.rotation_quaternion = q[:3], r
            e.keyframe_insert("location", frame=start + k); e.keyframe_insert("rotation_quaternion", frame=start + k)


def add_object(o, frames, root, name):
    s = S
    if o["type"] == "sphere":
        bpy.ops.mesh.primitive_uv_sphere_add(segments=96, ring_count=48, radius=o["d"] / 2000)
    elif o["type"] == "cylinder":
        bpy.ops.mesh.primitive_cylinder_add(vertices=128, radius=o["d"] / 2000, depth=o["h"] / 1000)
    else:
        bpy.ops.mesh.primitive_cube_add(size=1)
        bpy.context.object.scale = (o["d"] / 1000, o["d"] / 1000, o["h"] / 1000)
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    ob = bpy.context.object
    ob.name = name
    if o["type"] != "sphere":
        b = ob.modifiers.new("b", "BEVEL"); b.width, b.segments, b.limit_method, b.angle_limit = 0.0012, 4, "ANGLE", math.radians(40)
    ob.data.shade_smooth()
    if o["type"] != "sphere":
        ob.data.set_sharp_from_angle(angle=math.radians(35))
    ob.data.materials.append(L.materials()["object"])
    ob.parent = root
    ob.rotation_mode = "QUATERNION"
    play({"bodies": ["o"]}, {"o": ob}, [[q] for q in frames])
    return ob


def lerp_pose(frames, a):
    i = min(int(a), len(frames) - 2); x = a - i
    out = []
    for p, q in zip(frames[i], frames[i + 1]):
        r = Quaternion(p[3:7]).slerp(Quaternion(q[3:7]), x)
        out.append([mix(p[k], q[k], x) for k in range(3)] + list(r))
    return out


# ------------------------------------------------------------------ shots: each returns the frame count
def assembly(sd):
    n = 156
    c = Vector((0, 0, 0.42))
    L.studio(c, 0.95)
    D, B, I, root = L.load(sd / "grip")
    root.location.z = -D["meta"]["base_z_mm"] / 100
    L.set_pose(D, B, D["frames"][0])
    # (name prefix, start offset in mm, first frame, frames)
    moves = [("base", (0, 0, 0), 0, 1), ("servo", (0, -75, 0), 4, 34), ("shaft", (0, -75, 0), 4, 34), ("screw_tab", (0, 60, 0), 30, 26),
             ("horn", (0, -45, 95), 34, 34), ("proximal", (0, 0, 110), 34, 34), ("screw_mcp", (0, 60, 0), 66, 24),
             ("distal", (0, 0, 120), 56, 34), ("pad", (30, 0, 120), 56, 46), ("screw_pip", (0, -60, 0), 86, 24),
             ("link", (0, 60, 20), 84, 32), ("screw_g", (0, -28, 0), 104, 20), ("screw_d", (0, 55, 0), 108, 22)]
    for name, o in I.items():
        if name == "base@palm":
            continue
        pre, off, f0, nf = next(m for m in moves if name.startswith(m[0]))
        if name.split("@")[0].endswith("B"):
            f0 += 5; off = (-off[0], off[1], off[2])
        for k in range(n):
            u = 1 - out_expo((k - f0) / nf)
            o.location = [v * u * 0.001 for v in off]
            o.keyframe_insert("location", frame=k)
        o.hide_render = True; o.keyframe_insert("hide_render", frame=0)
        o.hide_render = False; o.keyframe_insert("hide_render", frame=max(1, f0))
    cam_path(n, lambda u: (c + Vector((0, 0, 0.10 * (1 - ease(u)))), mix(8.2, 6.0, ease(u)), mix(-38, 32, ease(u)), mix(24, 13, ease(u))), 85)
    return n


def linkage(sd):
    n = 96
    D0 = json.loads((sd / "grip/scene.json").read_text())
    c = Vector((-0.30, 0, 0.42))
    L.studio(c, 0.7)
    D, B, I, root = L.load(sd / "grip")
    root.location.z = -D["meta"]["base_z_mm"] / 100
    lim = D["meta"]["limit"]
    play(D, B, [lerp_pose(D["frames"], lim * 0.5 * (1 - math.cos(2 * math.pi * k / (n - 1)))) for k in range(n)])
    cam_path(n, lambda u: (c, mix(4.6, 4.0, ease(u)), mix(206, 186, u), mix(14, 9, u)), 85, 1.8)
    return n


def before_after(sd):
    a, b = 38, 152
    n = b - a
    c = Vector((0, 0, 0.74))
    L.studio(c, 1.55)
    for x, folder, js in ((-1.12, "grip_before", "suite_before.json"), (1.12, "grip", "suite.json")):
        r = next(r for r in json.loads((sd / js).read_text()) if r["variant"] == "low_friction" and r["object"]["name"] == "cylinder_d20")
        D, B, I, root = L.load(sd / folder, prefix=folder + "/")
        root.location.x = x
        play(D, B, r["frames"][a:b])
        add_object(r["object"], r["obj_frames"][a:b], root, folder + "/obj")
    cam_path(n, lambda u: (c, mix(11.2, 10.6, ease(u)), mix(-5, 5, u), 8), 85)
    return n


def suite(sd):
    rows = json.loads((sd / "suite.json").read_text())
    n = len(rows[0]["frames"])
    c = Vector((0, 1.8, 0.55))
    L.studio(c, 3.0, key=0.9)
    for i, r in enumerate(rows):
        D, B, I, root = L.load(sd / "grip", prefix=f"r{i}/")
        root.location = ((i % 5 - 2) * 1.75, (i // 5) * 2.2, 0)
        play(D, B, r["frames"])
        add_object(r["object"], r["obj_frames"], root, f"r{i}/obj")
    cam_path(n, lambda u: (Vector((mix(-0.8, 0.0, ease(u)), mix(0.4, 1.9, ease(u)), 0.60)), mix(8.5, 20.5, ease(u)), mix(-22, 10, ease(u)), mix(14, 25, ease(u))), 70)
    return n


def field(sd):
    """Every design of the 8 x 8 prompt grid at once, each replaying its own trial."""
    PAYLOADS, SIZES = (sorted({int(k[a:b]) for k in json.loads((sd / "field/field.json").read_text())}) for a, b in ((1, 4), (6, 9)))
    keys = json.loads((sd / "field/field.json").read_text())
    rows = {k: json.loads((sd / f"field/{k}.json").read_text()) for k in keys}
    n = 149                                  # up to the end of the shake, before the objects are released
    c = Vector((0, 6.0, 0.6))
    L.studio(c, 9.0, key=0.9)
    for j, p in enumerate(PAYLOADS):
        for i, d in enumerate(SIZES):
            k = f"g{p:03d}_d{d:03d}"
            if k not in rows:
                continue
            D, B, I, root = L.load(sd / "field" / k, prefix=k + "/")
            root.location = ((i - 3.5) * 2.45, j * 2.5 - 1.0, 0)
            play(D, B, rows[k]["frames"][:n])
            add_object(rows[k]["object"], rows[k]["obj_frames"][:n], root, k + "/obj")
    cam_path(n, lambda u: (Vector((mix(1.2, 0.0, ease(u)), mix(-1.0, 6.0, ease(u)), mix(0.8, 0.0, ease(u)))), mix(9.0, 52.0, ease(u)), mix(-24, 6, ease(u)), mix(12, 30, ease(u))), 70)
    return n


def printbed(sd):
    n = 90
    D = json.loads((sd / "grip/scene.json").read_text())
    c = Vector((0, 0, 0))
    L.studio(c, 1.6, key=0.8)
    mats = L.materials()
    # 220 x 220 mm bed from the spec, 10 mm grid
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 0.03)); bed = bpy.context.object
    bed.scale = (2.2, 2.2, 0.06); bpy.ops.object.transform_apply(scale=True)
    m = L.mat("bed", (0.02, 0.022, 0.026), 0.55); nt = m.node_tree
    br = nt.nodes.new("ShaderNodeTexBrick"); br.offset = 0; br.squash = 1
    br.inputs["Scale"].default_value = 1; br.inputs["Brick Width"].default_value = 0.1; br.inputs["Row Height"].default_value = 0.1
    br.inputs["Mortar Size"].default_value = 0.0009; br.inputs["Color1"].default_value = br.inputs["Color2"].default_value = (0.02, 0.022, 0.026, 1)
    br.inputs["Mortar"].default_value = (0.16, 0.17, 0.2, 1)
    tc = nt.nodes.new("ShaderNodeTexCoord"); nt.links.new(tc.outputs["Object"], br.inputs["Vector"])
    nt.links.new(br.outputs["Color"], nt.nodes["Principled BSDF"].inputs["Base Color"])
    bed.data.materials.append(m)
    side = Matrix.Rotation(math.radians(90), 4, "X")
    padr = Matrix.Rotation(math.radians(-90), 4, "Y")
    lay = [("base", Matrix(), 0, -62), ("proximal_A", side, -80, 30), ("proximal_B", side, -48, 30), ("distal_A", side, -12, 24), ("distal_B", side, 24, 24),
           ("link_A", side, 56, 30), ("link_B", side, 72, 30), ("pad_A", padr, -20, 78), ("pad_B", padr.inverted(), 20, 78)]
    _, B, I, root = L.load(sd / "grip")
    keep = {}
    for nme, o in list(I.items()):
        k = nme.split("@")[0]
        if k in [q[0] for q in lay]:
            keep[k] = o
        else:
            bpy.data.objects.remove(o)
    for i, (k, R, x, y) in enumerate(lay):
        o = keep[k]; o.parent = None
        M = Matrix.Scale(S * 0.001, 4) @ R
        pts = [M @ v.co for v in o.data.vertices]
        lo = [min(p[j] for p in pts) for j in range(3)]; hi = [max(p[j] for p in pts) for j in range(3)]
        end = Vector((x / 100 - (lo[0] + hi[0]) / 2, y / 100 - (lo[1] + hi[1]) / 2, 0.06 - lo[2]))
        o.rotation_mode = "QUATERNION"
        for f in range(0, 40):
            u = 1 - out_expo((f - 2 * i) / 20)
            o.matrix_world = Matrix.Translation(end + Vector((0, 0, 0.9 * u))) @ M
            o.keyframe_insert("location", frame=f)
        o.keyframe_insert("rotation_quaternion", frame=0); o.keyframe_insert("scale", frame=0)
    cam_path(n, lambda u: (Vector((0.62, 0, 0)), mix(8.0, 7.4, ease(u)), mix(-22, -8, ease(u)), mix(44, 52, ease(u))), 80)
    return n


def _upright(D, root, z0=0.0):
    q = D["frames"][0][D["bodies"].index("palm")]
    inv = Matrix.LocRotScale(Vector(q[:3]), Quaternion(q[3:7]), None).inverted()
    cx, cy = D["meta"]["center_mm"]
    root.matrix_world = Matrix.Translation((-cx / 100, -cy / 100, z0 - D["meta"]["plate_z_mm"] / 100)) @ Matrix.Scale(S, 4) @ inv


def hand_hero(sd):
    r = next(x for x in json.loads((sd / "hand_motion.json").read_text()))
    n = len(r["frames"])
    c = Vector((0, 0, 0.62))
    L.studio(c, 1.15)
    D, B, I, root = L.load(sd / "hand")
    _upright(D, root)
    play(D, B, r["frames"])
    cam_path(n, lambda u: (c + Vector((0, 0, 0.02)), mix(8.6, 7.6, ease(u)), mix(-64, 38, ease(u)), mix(20, 13, ease(u))), 85)
    return n


def hand_suite(sd):
    rows = json.loads((sd / "hand_suite.json").read_text())
    n = len(rows[0]["frames"])
    c = Vector((0, 0, 0.75))
    L.studio(c, 2.8, key=0.9)
    for i, r in enumerate(rows):
        D, B, I, root = L.load(sd / "hand", prefix=f"h{i}/")
        root.location = ((i - 1.5) * 2.05 - D["meta"]["S_h"] / 200, 0, 0)
        play(D, B, r["frames"])
        add_object(r["object"], r["obj_frames"], root, f"h{i}/obj")
    cam_path(n, lambda u: (Vector((mix(-0.15, 0.0, ease(u)), 0, 0.72)), mix(16.0, 17.2, ease(u)), mix(-14, 12, ease(u)), mix(6, 9, ease(u))), 70)
    return n


def hero(sd):
    n = 100
    c = Vector((0, 0, 0.55))
    L.studio(c, 1.7)
    D, B, I, root = L.load(sd / "hand", prefix="h/")
    _upright(D, root)
    root.matrix_world = Matrix.Translation((0.95, 0.35, 0)) @ Matrix.Rotation(math.radians(20), 4, "Z") @ root.matrix_world
    fr = json.loads((sd / "hand_motion.json").read_text())[0]["frames"][100]      # fingers spread, from the simulation
    L.set_pose(D, B, fr)
    D, B, I, root = L.load(sd / "grip", prefix="g/")
    root.rotation_mode = "XYZ"; root.rotation_euler.z = math.radians(-14)
    root.location = (-1.0, -0.35, -D["meta"]["base_z_mm"] / 100)
    L.set_pose(D, B, D["frames"][9])
    cam_path(n, lambda u: (c, mix(9.6, 9.0, ease(u)), mix(-10, 10, u), mix(15, 12, u)), 80)
    return n


SHOTS = {f.__name__: f for f in (field, assembly, linkage, before_after, suite, printbed, hand_hero, hand_suite, hero)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shot", required=True)
    ap.add_argument("--scenes", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--scale", type=int, default=100)
    ap.add_argument("--samples", type=int, default=32)
    ap.add_argument("--step", type=int, default=1)
    ap.add_argument("--frames", default="", help="comma list of frames; default all")
    a = ap.parse_args(sys.argv[sys.argv.index("--") + 1:])
    for shot in a.shot.split(","):
        sc = L.reset(samples=a.samples)
        sc.render.resolution_percentage = a.scale
        n = SHOTS[shot](a.scenes)
        d = a.out / shot; d.mkdir(parents=True, exist_ok=True)
        fs = [int(x) for x in a.frames.split(",")] if a.frames else range(0, n, a.step)
        for f in fs:
            f = n + f if f < 0 else f
            p = d / f"{f:04d}.png"
            if p.exists() and not a.frames:          # resumable
                continue
            sc.frame_set(f)
            L.still(p)
        print("SHOT", shot, n, flush=True)


main()
