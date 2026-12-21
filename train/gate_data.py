"""Collect (spec -> gate outcomes, per-gate cost) on the distribution an RL policy would produce.

Specs are sampled briefs with random perturbations (wrong voltage, no pads, odd finger sizes,
weak or strong servos), graded ONCE with no repair loop, exactly as train/rewards.py grades a
policy sample. The output feeds train/surrogate.py (cheap physics stand-in) and the cost model
of the reward cascade.

    python -m train.gate_data --n 40 --seed 0 --out data/gates_0.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
import random
import tempfile
import time
from pathlib import Path

os.environ.setdefault("MUJOCO_GL", "egl")

from p2h import cad, checks, sim
from p2h.agent import closing_limit, finger_parts
from p2h.datagen import sample_prompt
from p2h.sizing import size_design
from p2h.spec import parse_prompt


def perturb(spec, rng):
    spec.supply_v = rng.choice([4.8, 5.0, 6.0])
    spec.tpu_pads = rng.random() < 0.5
    spec.friction = 0.9 if spec.tpu_pads else 0.5
    spec.actuator_pref = rng.choice(["auto", "MG90S", "SCS0009", "STS3215"])
    over = {}
    if rng.random() < 0.5:
        over["L1"] = rng.uniform(28, 62)
        over["L2"] = over["L1"] * rng.uniform(0.6, 0.95)
    if rng.random() < 0.3:
        over["T"] = rng.choice([10.0, 12.0, 14.0])
    return spec, over


def grade(spec, over, tmp: Path):
    rec, t = {}, time.time()
    d = size_design(spec, over)
    rec["t_size"] = time.time() - t
    rec.update({"L1": d.L1, "L2": d.L2, "T": d.T, "S": d.S, "servo": d.servo, "servo_v": d.servo_v,
                "tau_req": d.tau_req_nm, "tau_avail": d.tau_avail_nm, "margin": d.torque_margin,
                "grip_force": d.grip_force_req_n, "fourbar_ok": d.fourbar is not None,
                "ratio": d.fourbar.ratio_mean if d.fourbar else None})
    rec["g_torque"] = d.torque_margin >= 1.0
    if not rec["g_torque"] or d.fourbar is None:
        return rec
    t = time.time()
    files = cad.export_parts(d, tmp)
    dfm = {n: checks.dfm_part(n, s) for n, s in files.items()}
    rec["t_cad_dfm"] = time.time() - t
    rec["g_dfm"] = all(v["pass"] for v in dfm.values())
    rec["wall_min"] = min(v["wall_p1_mm"] for v in dfm.values())
    if not rec["g_dfm"]:
        return rec
    t = time.time()
    parts = finger_parts(d)
    lim = closing_limit(d, parts)
    inter = checks.interference(lambda dd, a: cad.gripper_assembly(dd, a, parts), d, [0, lim / 2, lim])
    rec["t_interf"] = time.time() - t
    rec["limit"] = lim
    rec["g_interf"] = not inter
    if inter:
        return rec
    t = time.time()
    suite = sim.grasp_suite(d, tmp / "stl", lim)
    rec["t_physics"] = time.time() - t
    rec["objects"] = [{"o": r["object"], "held": r["pass_all"], "frac": r["approach_frac"],
                       "lift": r["nominal"]["lifted_hold_mm"], "pen": r["nominal"]["max_penetration_mm"]} for r in suite]
    rec["g_physics"] = all(r["pass_all"] for r in suite)
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20); ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", type=Path, default=Path("data/gates.jsonl"))
    a = ap.parse_args()
    rng = random.Random(a.seed)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    for i in range(a.n):
        brief = sample_prompt(rng)
        spec, over = perturb(parse_prompt(brief), rng)
        with tempfile.TemporaryDirectory() as tmp:
            try:
                rec = grade(spec, over, Path(tmp))
            except Exception as e:
                rec = {"error": repr(e)[:300]}
        rec.update({"brief": brief, "spec": json.loads(spec.to_json()), "over": over})
        with open(a.out, "a") as f:
            f.write(json.dumps(rec, default=float) + "\n")
        print(i, {k: rec.get(k) for k in ("g_torque", "g_dfm", "g_interf", "g_physics", "t_physics")}, flush=True)


if __name__ == "__main__":
    main()
