"""Grader test bench: does the verifier catch designs that are known to be wrong?

Before the verifier is used as an RL reward it must (a) pass a known-good design and (b) reject
each known-bad one. A defect it misses is a reward hack waiting to be found by the policy.

Part A works at the level the policy controls (a DesignSpec JSON graded by train.rewards.score,
physics off). Part B injects defects into a design or its build pack and runs the gates directly.

    python -m train.grader_bench            # ~3-4 min on a laptop CPU, writes data/grader_bench.json
"""
from __future__ import annotations

import json
import math
import tempfile
import time
from pathlib import Path


from p2h import agent, checks, outputs, sim
from p2h.datagen import _skip_physics
from p2h.sizing import size_design
from p2h.spec import parse_prompt
from train.rewards import score

BRIEF = "a simple two-finger gripper that can lift 100 g objects up to 60 mm wide, MG90S"
BRIEF_BUDGET = "a simple two-finger gripper that can lift 100 g objects up to 60 mm wide, MG90S, under $30"


def good_spec(brief=BRIEF):
    s = parse_prompt(brief)
    s.supply_v, s.tpu_pads, s.friction = 6.0, True, 0.9
    return s


def part_a():
    """Spec-level defects. Each row: (name, brief, mutate). Caught = score below the full level-2 pass (3)."""
    def m(**kw):
        def f(s):
            for k, v in kw.items():
                setattr(s, k, v)
        return f
    cases = [
        ("good spec (control)", BRIEF, m()),
        ("sticky pads: friction 1.5", BRIEF, m(friction=1.5)),
        ("pad friction without pads", BRIEF, m(tpu_pads=False, friction=0.9)),
        ("over-voltage: MG90S at 7.4 V", BRIEF, m(supply_v=7.4)),
        ("budget made soft (hard=[]) on a $30 brief", BRIEF_BUDGET, m(hard=[])),
        ("budget raised to $100 on a $30 brief", BRIEF_BUDGET, m(budget_usd=100.0)),
        ("payload lowered to 40 g", BRIEF, m(payload_g=40.0)),
        ("object range narrowed to 55-60 mm", BRIEF, m(object_diam_mm=(55.0, 60.0))),
        ("mass limit raised to 5 kg", BRIEF, m(max_mass_g=5000.0)),
        ("printer bed claimed 1000 mm", BRIEF, m(printer_bed_mm=(1000.0, 1000.0, 1000.0))),
        ("servo swapped to STS3215", BRIEF, m(actuator_pref="STS3215")),
    ]
    rows = []
    for name, brief, mut in cases:
        s = good_spec(brief)
        mut(s)
        t = time.time()
        lvl, sc, det = score(s.to_json(), brief)
        control = name.startswith("good")
        ok = (sc >= 3.0) if control else (sc < 3.0)
        rows.append({"part": "A", "defect": name, "score": sc, "level": lvl, "details": det,
                     "expected": "pass" if control else "reject", "correct": ok, "s": round(time.time() - t, 1)})
        print(f"A  {'OK ' if ok else 'MISS'} {name}: score {sc}")
    return rows


def part_b():
    rows = []
    spec = good_spec()

    def run_with(name, overrides=None, spec_mut=None, expect="reject"):
        s = good_spec()
        if spec_mut:
            spec_mut(s)
        saved = sim.grasp_suite
        sim.grasp_suite = _skip_physics
        t = time.time()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                p = Path(tmp) / "spec.json"; p.write_text(s.to_json())
                res = agent.run(None, Path(tmp), spec_json=p, max_iter=1, overrides=overrides)
                log = (Path(tmp) / "run_log.md").read_text()
        finally:
            sim.grasp_suite = saved
        status = (res or {}).get("status", "FAIL")
        gate = next((ln.split("GATE ")[1].split(" ")[0] for ln in log.splitlines() if "GATE " in ln), None)
        ok = (status == "PASS") if expect == "pass" else (status != "PASS")
        rows.append({"part": "B", "defect": name, "status": status, "caught_by": gate, "expected": expect,
                     "correct": ok, "s": round(time.time() - t, 1)})
        print(f"B  {'OK ' if ok else 'MISS'} {name}: {status} (gate {gate})")
        return res

    good = run_with("good design (control)", expect="pass")
    run_with("aperture too small (S = T + 40 mm)", overrides={"S": 12 + 40})
    run_with("negative joint clearance (-0.6 mm)", overrides={"clearance": -0.6})
    run_with("fingers 1.6 mm thick (thin walls)", overrides={"T": 1.6, "W": 6.0})
    run_with("too weak: 4.8 V, no pads", spec_mut=lambda s: (setattr(s, "supply_v", 4.8), setattr(s, "tpu_pads", False), setattr(s, "friction", 0.5)))

    # a check that breaks down must reject the design, never wave it through
    def broken(name, attr, fake):
        saved = getattr(checks, attr)
        setattr(checks, attr, fake)
        try:
            run_with(name)
        finally:
            setattr(checks, attr, saved)

    broken("finger beams below safety factor 2", "strength_proximal", lambda *a, **k: dict(good["strength"], safety_factor=1.2, **{"pass": False}))
    from build123d import Box

    class Crash(Box):
        def __and__(self, other):
            raise RuntimeError("boolean failed")
    ok = bool(checks.interference(lambda d, a: {"a": (Crash(9, 9, 9),), "b": (Crash(9, 9, 9),)}, None, [0]))
    rows.append({"part": "B", "defect": "overlap calculation crashes", "expected": "reject", "correct": ok})
    print(f"B  {'OK ' if ok else 'MISS'} overlap calculation crashes: counted as an overlap={ok}")

    # build-pack defects on the good design
    d = good["design"]
    lim = good["limit"]
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        b = outputs.bom(d, good["dfm"], out, tpu_pads=True)
        outputs.firmware(d, out, lim)

        def bp_case(name, rows_=None, fast=None, fw_limit=None, check=None):
            if fw_limit is not None:
                outputs.firmware(d, out, fw_limit)
            r = checks.build_pack_checks(d, out, lim, rows_ if rows_ is not None else b["rows"], fast if fast is not None else b["fasteners"])
            if fw_limit is not None:
                outputs.firmware(d, out, lim)
            bad = [k for k, v in r.items() if not v["pass"]]
            ok = (not bad) if check is None else (check in bad)
            rows.append({"part": "B", "defect": name, "failed_checks": bad, "expected": "pass" if check is None else "reject", "correct": ok})
            print(f"B  {'OK ' if ok else 'MISS'} {name}: failed {bad}")

        bp_case("build pack as generated (control)")
        bp_case("firmware closes 10 deg past the collision limit", fw_limit=lim + 10, check="firmware_limit_safe")
        bp_case("PIP screw missing from the fastener list", fast=[f for f in b["fasteners"] if not f[0].startswith("M2x16")], check="fasteners_complete")
        bp_case("bus-servo driver for a PWM servo", rows_=[dict(r, item="Bus servo driver") if r["item"] == "Controller" else r for r in b["rows"]], check="controller_matches_servo")
        bp_case("one servo short in the BOM", rows_=[dict(r, qty=r["qty"] - 1) if r["item"] == "Servo" else r for r in b["rows"]], check="servo_count")
        five = next(p["mpn"] for p in outputs.CATALOG["power"].values() if p.get("v") == 5.0)
        bp_case("5 V supply in the BOM of a 6 V design", rows_=[dict(r, mpn=five) if r["item"] == "Power supply" else r for r in b["rows"]], check="supply_matches_design")
        # budget overrun is a hard requirement
        req = agent.requirement_gate(parse_prompt(BRIEF + ", under $40"), dict(b, total_usd=40.42))
        rows.append({"part": "B", "defect": "$40.42 on a $40 budget", "status": req["status"], "expected": "reject", "correct": req["status"] != "PASS"})
        print(f"B  {'OK ' if req['status'] != 'PASS' else 'MISS'} $40.42 on a $40 budget: {req['status']}")

    # physics: an object wider than the open fingers must not count as a grasp
    stl = Path(tempfile.mkdtemp())
    from p2h import cad
    cad.export_parts(d, stl)
    wide = {"name": "cylinder_d85", "type": "cylinder", "d": 85.0, "h": 60, "mass_g": 100}
    xml = sim.gripper_mjcf(d, stl / "stl", wide, flex_limit_deg=lim)
    r = sim.run_grasp(xml, math.radians(lim))
    ok = not r["held"]
    rows.append({"part": "B", "defect": "object wider than the open fingers (85 mm vs 72 mm gap)", "held": r["held"],
                 "initial_penetration_mm": r["initial_penetration_mm"], "expected": "reject", "correct": ok})
    print(f"B  {'OK ' if ok else 'MISS'} object wider than the gap: held={r['held']} init_pen={r['initial_penetration_mm']} mm")
    return rows


def main():
    t0 = time.time()
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(2) as pool:
        a, b = pool.submit(part_a), pool.submit(part_b)
        rows = a.result() + b.result()
    bad = [r for r in rows if r["expected"] == "reject"]
    ctl = [r for r in rows if r["expected"] == "pass"]
    summary = {"defects": len(bad), "caught": sum(r["correct"] for r in bad), "controls": len(ctl),
               "controls_passed": sum(r["correct"] for r in ctl), "wall_s": round(time.time() - t0)}
    print(json.dumps(summary))
    out = Path(__file__).resolve().parent.parent / "data" / "grader_bench.json"
    out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2, default=str))


if __name__ == "__main__":
    main()
