"""Pack the film scenes for the browser viewer: real part meshes (vertex-merged, 0.01 mm grid) + simulated motion.

    python demo/film/web.py            # writes docs/models.js
"""
import base64
import json
from pathlib import Path

import numpy as np
import trimesh

ROOT = Path(__file__).resolve().parents[2]
SC = ROOT / "runs/film/scenes"


def b64(a):
    return base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()


def pack(folder, frames, note):
    D = json.loads((SC / folder / "scene.json").read_text())
    meshes = {}
    for k, v in D["meshes"].items():
        m = trimesh.load(SC / folder / v["file"])
        m.merge_vertices()
        q = np.round(m.vertices * 100).astype(np.int16)              # 0.01 mm units, +/-327 mm range
        assert np.abs(m.vertices).max() < 327
        idx = m.faces.astype(np.uint16 if len(q) < 65536 else np.uint32)
        meshes[k] = {"v": b64(q), "i": b64(idx), "w": idx.dtype.itemsize, "mat": v["mat"]}
    fr = np.array(frames, np.float32)                                # frame x body x 7 (m, wxyz)
    return {"meshes": meshes, "inst": D["inst"], "bodies": D["bodies"], "n": len(fr), "frames": b64(fr), "meta": D["meta"], "note": note}


def main():
    grip = json.loads((SC / "grip/scene.json").read_text())["frames"]
    motion = json.loads((SC / "hand_motion.json").read_text())[0]["frames"]
    data = {"gripper": pack("grip", grip, "one frame per degree of knuckle angle"), "hand": pack("hand", motion, "30 fps MuJoCo recording")}
    out = ROOT / "docs/models.js"
    out.write_text("window.P2H=" + json.dumps(data, separators=(",", ":")) + ";")
    print(out, round(out.stat().st_size / 1e6, 2), "MB", {k: len(v["meshes"]) for k, v in data.items()})


if __name__ == "__main__":
    main()
