"""Synthetic data engine: the pipeline as a teacher.

Samples random design briefs, runs the gated pipeline, and writes one JSONL record per brief:
the natural-language prompt, the typed spec (target for spec SFT), the full agent trajectory
(every gate, failure, repair and number: target for reasoning/repair SFT and for a critic),
the final design parameters and build-pack summary, and the gate outcomes (verifiable rewards
for RL). Failed designs are kept: they are the negatives a critic and a repair policy need.

    python -m p2h.datagen --n 200 --out data/gripper.jsonl [--physics]
"""
from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import tempfile
import time
from pathlib import Path

PHRASES = [
    "design a {style} that can lift {g} g objects up to {d} mm wide{servo}{budget}",
    "I need a {style} for picking up things around {d} mm across and about {g} g{servo}{budget}",
    "make me a cheap {style}: max object {d} mm, payload {g} g{servo}{budget}",
    "build a 3D-printable {style}, objects up to {d} mm, {g} g{servo}{budget}",
]


def sample_prompt(rng):
    style = rng.choice(["two-finger gripper", "simple gripper", "small claw gripper", "pincer gripper"])
    d = rng.choice([30, 40, 50, 60, 70, 80])
    g = rng.choice([30, 50, 80, 100, 150, 200, 300])
    servo = rng.choice(["", "", ", MG90S", ", using SCS0009 bus servos", ", STS3215"])
    budget = rng.choice(["", f", under ${rng.choice([30, 40, 60, 100])}"])
    tpl = rng.choice(PHRASES)
    return tpl.format(style=style, d=d, g=g, servo=servo, budget=budget)


def trajectory_from_log(text):
    """Split run_log.md into iteration steps (reasoning/repair targets)."""
    its = re.split(r"\n## Iteration \d+\n", text)
    return [blk.strip() for blk in its[1:]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--out", type=Path, default=Path("data/gripper.jsonl"))
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--physics", action="store_true", help="include the MuJoCo gate (~60 s per design)")
    ap.add_argument("--keep-cad", action="store_true")
    a = ap.parse_args()
    from . import agent, sim
    if not a.physics:
        sim.grasp_suite = _skip_physics  # fast mode: physics gate recorded as not run
    rng = random.Random(a.seed)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "a") as f:
        for i in range(a.n):
            prompt = sample_prompt(rng)
            tmp = Path(tempfile.mkdtemp(prefix="p2h_"))
            t0 = time.time()
            try:
                res = agent.run(prompt, tmp)
                log = (tmp / "run_log.md").read_text()
                rec = {"id": f"{a.seed}-{i}", "prompt": prompt,
                       "spec": json.loads((tmp / "spec.json").read_text()),
                       "trajectory": trajectory_from_log(log), "passed": bool(res and res.get("passed")),
                       "physics_run": a.physics, "seconds": round(time.time() - t0, 1)}
                if res:
                    d = json.loads((tmp / "design.json").read_text())
                    rec["design"] = {k: d[k] for k in ("L1", "L2", "W", "T", "S", "servo", "servo_v", "tau_req_nm", "tau_avail_nm", "fourbar")}
                    rec["limit_deg"] = res["limit"]
                    rec["dfm"] = {k: {kk: v[kk] for kk in ("orientation", "overhang_mm2", "wall_p1_mm", "printed_mass_g_est", "pass")} for k, v in res["dfm"].items()}
                    rec["bom_md"] = (tmp / "bom.md").read_text()
                    if a.physics:
                        rec["grasps"] = [{"object": r["object"], "held": r["pass_all"], "shake": r["shake_all"]} for r in res["suite"]]
            except Exception as e:  # failures are data too
                rec = {"id": f"{a.seed}-{i}", "prompt": prompt, "error": repr(e)[:500], "passed": False}
            f.write(json.dumps(rec, default=float) + "\n")
            f.flush()
            print(f"[{i+1}/{a.n}] passed={rec.get('passed')} {rec.get('seconds')}s  {prompt}")
            if a.keep_cad:
                shutil.copytree(tmp, a.out.parent / "cad" / rec["id"], dirs_exist_ok=True)
            shutil.rmtree(tmp, ignore_errors=True)


def _skip_physics(d, stl_dir, lim, render_dir=None):
    return [{"object": "not_run", "approach_frac": None, "pass_all": True, "shake_all": True,
             "nominal": {"lifted_hold_mm": None, "max_penetration_mm": None, "mcp_closed_deg": None}}]


if __name__ == "__main__":
    main()
