"""Run p2h.datagen as parallel CPU containers on Modal (UNTESTED here: no Modal account in the sandbox).
modal run cloud/modal_datagen.py --shards 50 --n 100
"""
import modal

image = (modal.Image.debian_slim(python_version="3.12")
         .apt_install("libegl1", "libgl1", "libgomp1", "graphviz")
         .pip_install("build123d", "mujoco", "trimesh", "manifold3d", "rtree", "matplotlib", "imageio")
         .env({"MUJOCO_GL": "egl"})
         .add_local_dir(".", remote_path="/root/p2h_repo"))
app = modal.App("p2h-datagen", image=image)
vol = modal.Volume.from_name("p2h-data", create_if_missing=True)


@app.function(cpu=1.0, memory=4096, timeout=6 * 3600, volumes={"/data": vol})
def shard(seed: int, n: int, physics: bool = False):
    import subprocess
    cmd = ["python", "-m", "p2h.datagen", "--n", str(n), "--seed", str(seed), "--out", f"/data/shard_{seed}.jsonl"]
    if physics:
        cmd.append("--physics")
    subprocess.run(cmd, cwd="/root/p2h_repo", check=True)
    vol.commit()


@app.local_entrypoint()
def main(shards: int = 10, n: int = 50, physics: bool = False):
    list(shard.starmap([(s, n, physics) for s in range(shards)]))
