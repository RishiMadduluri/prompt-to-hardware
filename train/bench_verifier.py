"""Benchmark: the interference gate with OpenCascade B-rep booleans (what p2h uses) vs mesh booleans
with manifold3d on cached meshes (parts tessellated once, then only transformed per pose)."""
import math, time
import numpy as np
import manifold3d as mf
from p2h.spec import parse_prompt
from p2h.sizing import size_design
from p2h import cad
from p2h.agent import finger_parts
from p2h.render import to_mesh

s = parse_prompt("gripper 100 g up to 60 mm MG90S"); s.supply_v = 6.0
d = size_design(s)
parts = finger_parts(d)
angles = list(range(0, 31, 2))

def pairs(asm):
    names = list(asm)
    return [(a, b) for i, a in enumerate(names) for b in names[i + 1:]]

# --- OCC
t = time.time(); occ = {}
for ang in angles:
    asm = cad.gripper_assembly(d, ang, parts)
    for a, b in pairs(asm):
        occ[(ang, a, b)] = (asm[a][0] & asm[b][0]).volume
t_occ = time.time() - t

# --- mesh: tessellate each part once in its own frame, then apply the same transforms per pose
def to_manifold(m):
    return mf.Manifold(mf.Mesh(vert_properties=np.asarray(m.vertices, np.float32), tri_verts=np.asarray(m.faces, np.uint32)))
t = time.time()
base = to_manifold(to_mesh(cad.base_gripper(d), 0.1))
local = {k: to_manifold(to_mesh(v, 0.1)) for k, v in parts.items()}
t_tess = time.time() - t
t = time.time(); msh = {}
from p2h.cad import finger_theta2, link_pose
def Ry(deg):
    a = math.radians(deg); c, s_ = math.cos(a), math.sin(a)
    return np.array([[c, 0, s_, 0], [0, 1, 0, 0], [-s_, 0, c, 0], [0, 0, 0, 1.0]])
def Tr(x, y, z):
    M = np.eye(4); M[:3, 3] = [x, y, z]; return M
MIR = np.diag([-1.0, 1, 1, 1])
def place(m, M):
    return m.transform(M[:3, :].tolist())
mir_local = {k: place(v, MIR) for k, v in local.items()}   # mirrored copies made once
for ang in angles:
    th = math.radians(ang); t2 = finger_theta2(d, th)
    P = (d.L1 * math.sin(th), d.L1 * math.cos(th))
    lk_loc, _ = link_pose(d, th)
    lk_M = np.array(lk_loc.to_tuple()[0]) if False else None
    placed = {"base": base}
    for name, xm, mirr in cad.finger_frames(d):
        S = MIR if mirr else np.eye(4)
        L = mir_local if mirr else local
        # mirror(Pos(...)*Rot(...)*part) == S @ M @ part == (S M S) @ (S part)
        conj = lambda M: S @ M @ S
        placed[f"proximal_{name}"] = place(L["proximal"], Tr(xm, 0, 0) @ conj(Ry(ang)))
        placed[f"distal_{name}"] = place(L["distal"], Tr(xm, 0, 0) @ conj(Tr(P[0], 0, P[1]) @ Ry(math.degrees(th + t2))))
        gx, gz = d.fourbar.G
        Dw = _ = None
        _, Dw = link_pose(d, th)
        a_deg = math.degrees(math.atan2(Dw[0] - gx, Dw[1] - gz))
        placed[f"link_{name}"] = place(L["link"], Tr(xm, 0, 0) @ conj(Tr(gx, cad.y_link(d), gz) @ Ry(a_deg)))
        placed[f"servo_{name}"] = place(L["servo"], Tr(xm, 0, 0))
    names = list(placed)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            msh[(ang, a, b)] = (placed[a] ^ placed[b]).volume()
t_mesh = time.time() - t
keys = [k for k in msh if k in occ]
agree = sum((occ[k] > 1.0) == (msh[k] > 1.0) for k in keys) / max(1, len(keys))
vol_err = np.median([abs(occ[k] - msh[k]) for k in keys if occ[k] > 1.0] or [0])
print(f"poses {len(angles)}, pairs per pose {len(pairs(asm))}")
print(f"OCC booleans: {t_occ:.1f} s ({t_occ/len(angles):.2f} s/pose)")
print(f"mesh booleans (manifold3d): {t_mesh:.2f} s ({t_mesh/len(angles):.3f} s/pose) + {t_tess:.1f} s one-time tessellation")
print(f"speedup per pose {t_occ/max(t_mesh,1e-9):.1f}x; collide/no-collide agreement {agree:.1%} on {len(keys)} pairs; median overlap-volume error {vol_err:.2f} mm3")
