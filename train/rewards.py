"""Tiered, verifiable rewards for a model that writes DesignSpec JSON from a brief.

Level 0  parses as JSON and matches the schema
Level 1  agrees with the brief (template, payload, object size, named servo, budget) - checked by
         the rule parser on the brief, which is exact for the quantities it recognises
Level 2  the p2h pipeline passes torque, DFM and interference gates (CPU, ~10 s)
Level 3  the MuJoCo grasp suite passes (CPU, ~60 s) - computed only for the top-k of a group
Each level is computed only if the one below passed (hierarchical; see TRAINING_PLAN.md 3.2).
Returned as (level_reached, score in [0, 4], details).
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import fields
from pathlib import Path

os.environ.setdefault("MUJOCO_GL", "egl")

from p2h.spec import DesignSpec, parse_prompt

SCHEMA = {f.name for f in fields(DesignSpec)}


def level0(text):
    try:
        obj = json.loads(text[text.find("{"): text.rfind("}") + 1])
    except Exception as e:
        return None, f"not JSON: {e}"
    extra = set(obj) - SCHEMA
    if extra:
        return None, f"unknown keys {sorted(extra)}"
    try:
        return DesignSpec.from_json(json.dumps(obj)), "ok"
    except Exception as e:
        return None, f"schema: {e}"


def level1(spec: DesignSpec, brief: str):
    import re
    ref = parse_prompt(brief)
    b = brief.lower()
    said = {"payload": bool(re.search(r"\d\s*(g|grams|kg)\b", b)), "object": bool(re.search(r"\d\s*mm", b)),
            "budget": "$" in b or "usd" in b or "dollar" in b}
    checks = {"template": spec.template == ref.template,
              "payload": (not said["payload"]) or abs(spec.payload_g - ref.payload_g) <= 1e-6,
              "object_max": (not said["object"]) or abs(spec.object_diam_mm[1] - ref.object_diam_mm[1]) <= 1e-6,
              "servo": ref.actuator_pref == "auto" or spec.actuator_pref == ref.actuator_pref,
              "budget": (not said["budget"]) or abs(spec.budget_usd - ref.budget_usd) < 1e-6}
    # No loosening: the policy may tighten a requirement but never relax one it was not told to.
    # (Found by train/grader_bench.py: each of these passed level 2 when unchecked.)
    checks["payload_not_lowered"] = spec.payload_g >= ref.payload_g - 1e-6
    checks["object_range_not_narrowed"] = (spec.object_diam_mm[0] <= ref.object_diam_mm[0] + 1e-6
                                           and spec.object_diam_mm[1] >= ref.object_diam_mm[1] - 1e-6)
    checks["budget_not_raised"] = spec.budget_usd <= ref.budget_usd + 1e-6
    checks["mass_not_raised"] = spec.max_mass_g <= ref.max_mass_g + 1e-6
    checks["bed_not_enlarged"] = all(a <= b + 1e-6 for a, b in zip(spec.printer_bed_mm, ref.printer_bed_mm))
    checks["hard_reqs_kept"] = set(ref.hard) <= set(spec.hard)
    checks["locks_kept"] = (spec.actuator_locked or not ref.actuator_locked) and (spec.supply_locked or not ref.supply_locked)
    return sum(checks.values()) / len(checks), checks


def score(text: str, brief: str, physics=False):
    spec, why = level0(text)
    if spec is None:
        return 0, 0.0, {"level0": why}
    l1, c1 = level1(spec, brief)
    if l1 < 1.0:
        return 1, 1.0 + l1 * 0.5, {"level1": c1}
    from p2h import agent, sim
    saved = sim.grasp_suite
    if not physics:
        from p2h.datagen import _skip_physics
        sim.grasp_suite = _skip_physics
    try:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "spec.json"
            p.write_text(spec.to_json())
            res = agent.run(None, Path(tmp), spec_json=p, max_iter=1)   # no repairs: grade the spec as written
            passed = bool(res and res.get("passed"))
    finally:
        sim.grasp_suite = saved
    if not passed:
        return 2, 2.0, {"level2": "a gate failed"}
    return (3, 4.0, {"physics": True}) if physics else (3, 3.0, {"physics": "not run"})


if __name__ == "__main__":
    brief = "a simple two-finger gripper that can lift 100 g objects up to 60 mm wide, MG90S"
    good = parse_prompt(brief); good.supply_v = 6.0; good.tpu_pads = True; good.friction = 0.9
    print("good spec:", score(good.to_json(), brief)[:2])
    weak = parse_prompt(brief)
    print("as parsed (5 V, no pads):", score(weak.to_json(), brief)[:2])
    print("wrong payload:", score(weak.to_json().replace('"payload_g": 100.0', '"payload_g": 10.0'), brief)[:2])
    print("garbage:", score("the gripper should be strong", brief)[:2])
