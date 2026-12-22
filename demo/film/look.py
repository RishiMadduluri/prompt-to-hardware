"""Blender side: studio, materials, scene loading. Run inside Blender's Python only."""
import json
import math
from pathlib import Path

import bpy
from mathutils import Matrix, Quaternion, Vector

S = 10.0   # scene units per metre: 1 cm = 0.1 unit, keeps light sizes and depth of field sane


def reset(w=1920, h=1080, samples=48, fps=30, engine="CYCLES"):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = engine
    sc.render.resolution_x, sc.render.resolution_y = w, h
    sc.render.fps = fps
    if engine == "CYCLES":
        p = bpy.context.preferences.addons["cycles"].preferences
        p.compute_device_type = "METAL"
        p.get_devices()
        for d in p.devices:
            d.use = d.type == "METAL"
        c = sc.cycles
        c.device = "GPU"
        c.samples, c.use_adaptive_sampling, c.adaptive_threshold = samples, True, 0.03
        c.use_denoising, c.denoiser, c.denoising_use_gpu = True, "OPENIMAGEDENOISE", True
        c.max_bounces, c.diffuse_bounces, c.glossy_bounces, c.transmission_bounces = 6, 3, 3, 4
        c.caustics_reflective = c.caustics_refractive = False
    sc.render.use_persistent_data = True
    sc.view_settings.view_transform = "AgX"
    sc.view_settings.look = "AgX - Medium High Contrast"
    sc.view_settings.exposure = 0.35
    return sc


def mat(name, color, rough=0.5, metal=0.0, coat=0.0, layer=0.0, emis=0.0, spec=0.5):
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    b.inputs["Coat Weight"].default_value = coat
    b.inputs["Specular IOR Level"].default_value = spec
    if emis:
        b.inputs["Emission Color"].default_value = (*color, 1)
        b.inputs["Emission Strength"].default_value = emis
    if layer:   # faint 0.2 mm print-layer texture (object space is mm)
        tc = nt.nodes.new("ShaderNodeTexCoord")
        wv = nt.nodes.new("ShaderNodeTexWave")
        wv.bands_direction, wv.wave_profile = "Y", "SIN"
        wv.inputs["Scale"].default_value = 0.3142 / 0.24 * 1.0
        bp = nt.nodes.new("ShaderNodeBump")
        bp.inputs["Strength"].default_value = layer
        bp.inputs["Distance"].default_value = 0.02
        nt.links.new(tc.outputs["Object"], wv.inputs["Vector"])
        nt.links.new(wv.outputs["Color"], bp.inputs["Height"])
        nt.links.new(bp.outputs["Normal"], b.inputs["Normal"])
    return m


def materials():
    return {
        "print_main": mat("print_main", (0.86, 0.85, 0.82), 0.42, layer=0.10),
        "print_dark": mat("print_dark", (0.060, 0.064, 0.075), 0.42, layer=0.10),
        "accent": mat("accent", (1.0, 0.17, 0.02), 0.36, layer=0.06),
        "tpu": mat("tpu", (0.012, 0.012, 0.014), 0.62),
        "servo": mat("servo", (0.02, 0.022, 0.026), 0.28, coat=0.3),
        "horn": mat("horn", (0.75, 0.75, 0.76), 0.35),
        "steel": mat("steel", (0.62, 0.63, 0.66), 0.22, metal=1.0),
        "brass": mat("brass", (0.83, 0.58, 0.25), 0.25, metal=1.0),
        "object": mat("object", (0.015, 0.20, 0.75), 0.3, coat=0.5),
    }


def area(name, loc, target, size, power, color=(1, 1, 1), size_y=None):
    l = bpy.data.lights.new(name, "AREA")
    l.shape = "RECTANGLE"
    l.size, l.size_y = size, size_y or size
    l.energy, l.color = power, color
    o = bpy.data.objects.new(name, l)
    bpy.context.collection.objects.link(o)
    o.location = loc
    o.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    return o


def studio(c=(0, 0, 0.6), r=1.0, key=1.0, world=0.6):
    """Graphite studio: glossy-dark floor that melts into a soft backdrop glow, big soft key, two rim strips.
    c = subject centre, r = subject radius."""
    w = bpy.data.worlds.new("w")
    bpy.context.scene.world = w
    w.use_nodes = True
    nt = w.node_tree
    bg = nt.nodes["Background"]
    bg.inputs[0].default_value = (0.040, 0.045, 0.055, 1)
    bg.inputs[1].default_value = world
    # floor: fades to the world colour with distance, so there is no horizon line
    me = bpy.data.meshes.new("floor")
    q = 400
    me.from_pydata([(-q, -q, 0), (q, -q, 0), (q, q, 0), (-q, q, 0)], [], [(0, 1, 2, 3)])
    fl = bpy.data.objects.new("floor", me); bpy.context.collection.objects.link(fl)
    m = bpy.data.materials.new("floor"); m.use_nodes = True; nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (0.085, 0.089, 0.100, 1)
    b.inputs["Roughness"].default_value = 0.38
    b.inputs["Specular IOR Level"].default_value = 0.35
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    dist = nt.nodes.new("ShaderNodeVectorMath"); dist.operation = "DISTANCE"
    dist.inputs[1].default_value = (c[0], c[1], 0)
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.interpolation_type = "SMOOTHSTEP"
    mr.inputs["From Min"].default_value, mr.inputs["From Max"].default_value = 3.0 * r, 13.0 * r
    tr = nt.nodes.new("ShaderNodeBsdfTransparent")
    mix = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(geo.outputs["Position"], dist.inputs[0]); nt.links.new(dist.outputs["Value"], mr.inputs["Value"])
    nt.links.new(mr.outputs["Result"], mix.inputs[0]); nt.links.new(b.outputs[0], mix.inputs[1]); nt.links.new(tr.outputs[0], mix.inputs[2])
    nt.links.new(mix.outputs[0], nt.nodes["Material Output"].inputs["Surface"])
    me.materials.append(m)
    c = Vector(c)
    k = r * r * key
    area("key", c + Vector((-3.0, -2.2, 4.2)) * r, c, 3.4 * r, 360 * k, (1.0, 0.955, 0.90))
    area("fill", c + Vector((4.2, -3.4, 1.6)) * r, c, 3.6 * r, 95 * k, (0.80, 0.88, 1.0))
    area("rimL", c + Vector((-3.4, 3.2, 2.4)) * r, c, 0.8 * r, 210 * k, (0.72, 0.85, 1.0), 3.6 * r)
    area("rimR", c + Vector((3.4, 3.0, 2.8)) * r, c, 0.8 * r, 260 * k, (1.0, 0.78, 0.58), 3.6 * r)
    # rims and fill shape the subject but must not glare on the floor
    skip = bpy.data.collections.new("no_rim")
    skip.objects.link(fl)
    skip.collection_objects[0].light_linking.link_state = "EXCLUDE"
    for n in ("rimL", "rimR", "fill"):
        bpy.data.objects[n].light_linking.receiver_collection = skip
    bpy.data.objects["key"].visible_glossy = False
    return fl


def load(folder, scene="scene.json", prefix="", M=None):
    """Load a scene file. Returns (data, bodies{name: empty}, inst{name: object})."""
    folder = Path(folder)
    D = json.loads((folder / scene).read_text())
    mats = materials()
    meshes = {}
    for k, v in D["meshes"].items():
        key = f"{folder.name}/{k}"
        if key not in bpy.data.meshes:
            bpy.ops.wm.stl_import(filepath=str(folder / v["file"]))
            o = bpy.context.selected_objects[0]
            me = o.data
            bpy.data.objects.remove(o)
            me.name = key
            import bmesh
            bm = bmesh.new(); bm.from_mesh(me)
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
            bm.to_mesh(me); bm.free()
            me.shade_smooth()
            me.set_sharp_from_angle(angle=math.radians(28))
            me.materials.clear(); me.materials.append(mats[v["mat"]])
        meshes[k] = bpy.data.meshes[key]
    root = bpy.data.objects.new(prefix + "root", None)
    bpy.context.collection.objects.link(root)
    root.scale = (S, S, S)
    bodies = {}
    for b in D["bodies"]:
        e = bpy.data.objects.new(prefix + b, None)
        e.rotation_mode = "QUATERNION"; e.parent = root
        bpy.context.collection.objects.link(e)
        bodies[b] = e
    inst = {}
    for i in D["inst"]:
        o = bpy.data.objects.new(prefix + i["name"], meshes[i["mesh"]])
        bpy.context.collection.objects.link(o)
        o.parent = bodies[i["body"]]
        o.scale = (0.001,) * 3
        inst[i["name"]] = o
    return D, bodies, inst, root


def set_pose(D, bodies, fr, frame=None):
    for b, q in zip(D["bodies"], fr):
        e = bodies[b]
        e.location = q[:3]
        e.rotation_quaternion = q[3:7]
        if frame is not None:
            e.keyframe_insert("location", frame=frame)
            e.keyframe_insert("rotation_quaternion", frame=frame)


def camera(loc, target, lens=70, fstop=None, focus=None):
    c = bpy.data.cameras.new("cam")
    o = bpy.data.objects.new("cam", c)
    bpy.context.collection.objects.link(o)
    bpy.context.scene.camera = o
    c.lens = lens
    aim(o, loc, target)
    if fstop:
        c.dof.use_dof = True
        c.dof.aperture_fstop = fstop
        c.dof.focus_distance = (Vector(focus or target) - Vector(loc)).length
    return o


def aim(o, loc, target, frame=None):
    o.location = loc
    o.rotation_mode = "QUATERNION"
    q = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y")
    if frame is not None and getattr(o, "_lq", None):
        pass
    o.rotation_quaternion = q
    if frame is not None:
        o.keyframe_insert("location", frame=frame)
        o.keyframe_insert("rotation_quaternion", frame=frame)


def orbit(target, dist, az_deg, el_deg):
    a, e = math.radians(az_deg), math.radians(el_deg)
    return Vector(target) + dist * Vector((math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)))


def still(path):
    sc = bpy.context.scene
    sc.render.image_settings.file_format = "PNG"
    sc.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
