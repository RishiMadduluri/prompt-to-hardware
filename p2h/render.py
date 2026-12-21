"""Renders (matplotlib, no GPU needed) and shape -> trimesh conversion."""
from __future__ import annotations

import numpy as np
import trimesh


def to_mesh(shape, tol=0.05):
    verts, tris = shape.tessellate(tol, 0.3)
    v = np.array([[p.X, p.Y, p.Z] for p in verts], float)
    return trimesh.Trimesh(v, np.array(tris, int), process=True)


def render_parts(named, path, views=((22, -60), (90, -90)), title=None, size=(12, 6)):
    """named: dict name -> (shape or trimesh, rgba). Writes a PNG with one panel per view."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    meshes = []
    for name, (shp, rgba) in named.items():
        m = shp if isinstance(shp, trimesh.Trimesh) else to_mesh(shp, 0.2)
        meshes.append((m, rgba))
    allv = np.vstack([m.vertices for m, _ in meshes])
    lo, hi = allv.min(0), allv.max(0)
    ctr, rad = (lo + hi) / 2, (hi - lo).max() / 2 * 1.05
    light = np.array([0.3, -0.5, 0.8])
    light /= np.linalg.norm(light)
    fig = plt.figure(figsize=size, dpi=110)
    for k, (el, az) in enumerate(views):
        ax = fig.add_subplot(1, len(views), k + 1, projection="3d")
        for m, rgba in meshes:
            n = m.face_normals
            shade = 0.45 + 0.55 * np.clip(n @ light, 0, 1)
            cols = np.clip(np.array(rgba[:3])[None, :] * shade[:, None], 0, 1)
            pc = Poly3DCollection(m.vertices[m.faces], facecolors=np.c_[cols, np.full(len(cols), rgba[3])],
                                  edgecolor="none", linewidth=0)
            ax.add_collection3d(pc)
        for i, a in enumerate("xyz"):
            getattr(ax, f"set_{a}lim")(ctr[i] - rad, ctr[i] + rad)
        ax.set_box_aspect((1, 1, 1))
        ax.view_init(elev=el, azim=az)
        ax.set_xlabel("x mm"); ax.set_ylabel("y mm"); ax.set_zlabel("z mm")
    if title:
        fig.suptitle(title)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
