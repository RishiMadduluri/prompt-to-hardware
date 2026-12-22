"""Pack the film scenes for the browser viewer: real part meshes, simulated motion and graded grasp trials.

    python demo/film/web.py            # writes docs/models.js and docs/designs/*.js

Each different mesh is stored once. The page loads the 64 prompt-grid designs on demand, so opening it stays quick.
"""
import argparse
import base64
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import trimesh

ROOT = Path(__file__).resolve().parents[2]
SC = ROOT / "runs/film/scenes"
GEO = {}


def b64(a):
    return base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()


def geometry(path):
    """(key, offset): the mesh on a 0.01 mm grid, moved to its own corner so equal parts share one copy."""
    m = trimesh.load(path)
    m.merge_vertices()
    lo = np.floor(m.vertices.min(0) * 100) / 100
    q = np.round((m.vertices - lo) * 100)
    assert q.min() >= 0 and q.max() < 65535
    q = q.astype(np.uint16)
    idx = m.faces.astype(np.uint16 if len(q) < 65536 else np.uint32)
    key = hashlib.md5(q.tobytes() + idx.tobytes()).hexdigest()[:10]
    GEO[key] = {"v": b64(q), "i": b64(idx), "w": idx.dtype.itemsize}
    return key, [round(float(x), 2) for x in lo]


def poses(frames):
    """frame x body x 7 (m, wxyz) as int16: 0.01 mm and 1/32767."""
    a = np.array(frames, np.float64)
    assert np.abs(a[..., :3]).max() < 0.327
    return b64(np.round(np.concatenate([a[..., :3] * 1e5, a[..., 3:] * 32767], -1)).astype(np.int16))


def scene(folder):
    D = json.loads((SC / folder / "scene.json").read_text())
    meshes = {}
    for k, v in D["meshes"].items():
        g, o = geometry(SC / folder / v["file"])
        meshes[k] = {"g": g, "o": o, "mat": v["mat"]}
    return {"meshes": meshes, "inst": D["inst"], "bodies": D["bodies"], "meta": D["meta"]}


def trial(r):
    fr = [[*f, o] for f, o in zip(r["frames"], r["obj_frames"])]     # the object is the last body
    return {"object": r["object"], "n": len(fr), "frames": poses(fr), "held": bool(r["held"]), "shake": bool(r["shake"])}


def masses(checks):
    return {k: v["printed_mass_g_est"] for k, v in checks["dfm"].items() if v.get("printed_mass_g_est")}


def write_geo(path, keys):
    path.write_text("Object.assign(P2H.geo," + json.dumps({k: GEO[k] for k in keys}, separators=(",", ":")) + ");")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gripper", type=Path, default=ROOT / "runs/film/gripper")
    ap.add_argument("--hand", type=Path, default=ROOT / "runs/hand4")
    ap.add_argument("--sweep", type=Path, default=ROOT / "runs/sweep2")
    a = ap.parse_args()
    docs = ROOT / "docs"
    grip, hand = scene("grip"), scene("hand")
    fr = json.loads((SC / "grip/scene.json").read_text())["frames"]
    grip |= {"n": len(fr), "frames": poses(fr), "mass": masses(json.loads((a.gripper / "checks.json").read_text())), "servo": "MG90S",
             "trials": [trial(r) for r in json.loads((SC / "suite.json").read_text()) if r["variant"] == "nominal"]}
    fr = json.loads((SC / "hand_motion.json").read_text())[0]["frames"]
    hand |= {"n": len(fr), "frames": poses(fr), "mass": masses(json.loads((a.hand / "checks.json").read_text())), "servo": "SCS0009",
             "trials": [trial(r) for r in json.loads((SC / "hand_suite.json").read_text())]}
    main_geo = set(GEO)

    out = docs / "designs"
    out.mkdir(exist_ok=True)
    for f in out.glob("*.js"):
        f.unlink()
    grid, users, designs = {}, defaultdict(set), {}
    for k in json.loads((SC / "field/field.json").read_text()):
        d = scene(f"field/{k}")
        ck, res = json.loads((a.sweep / k / "checks.json").read_text()), json.loads((a.sweep / "results" / f"{k}.json").read_text())
        spec, des = (json.loads((a.sweep / k / f"{x}.json").read_text()) for x in ("spec", "design"))
        d |= {"mass": masses(ck), "servo": des["servo"], "trials": [trial(json.loads((SC / f"field/{k}.json").read_text()))]}
        d["n"], d["frames"] = 1, poses(json.loads((SC / f"field/{k}/scene.json").read_text())["frames"][:1])
        designs[k] = d
        for m in d["meshes"].values():
            if m["g"] not in main_geo:
                users[m["g"]].add(k)
        usd = float(res["usd"].split("(")[1].split(" ")[0]) if isinstance(res["usd"], str) else res["usd"]
        grid[k] = {"g": spec["payload_g"], "mm": spec["object_diam_mm"][1], "servo": des["servo"], "v": spec["supply_v"], "pads": spec["tpu_pads"],
                   "L": round(des["L1"] + des["L2"]), "usd": usd, "shook": res["shook"], "of": res["objects"], "status": res["status"], "files": []}
    packs = defaultdict(list)                                       # meshes used by the same designs travel together
    for g, ks in users.items():
        packs[tuple(sorted(ks))].append(g)
    for i, (ks, gs) in enumerate(sorted(packs.items())):
        write_geo(out / f"parts{i:02d}.js", gs)
        for k in ks:
            grid[k]["files"].append(f"parts{i:02d}")
    for k, d in designs.items():
        (out / f"{k}.js").write_text(f"P2H.designs[{k!r}]=" + json.dumps(d, separators=(",", ":")) + ";")
    data = {"gripper": grip, "hand": hand, "grid": grid, "designs": {}, "geo": {k: GEO[k] for k in main_geo}}
    (docs / "models.js").write_text("window.P2H=" + json.dumps(data, separators=(",", ":")) + ";")
    size = lambda f: f.stat().st_size / 1e6
    load = [sum(size(out / f"{x}.js") for x in v["files"]) + size(out / f"{k}.js") for k, v in grid.items()]
    print(f"models.js {size(docs / 'models.js'):.1f} MB; designs {sum(map(size, out.glob('*.js'))):.1f} MB in {len(list(out.glob('*.js')))} files; one design loads {min(load):.2f}-{max(load):.2f} MB")


if __name__ == "__main__":
    main()
