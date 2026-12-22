"""Operating envelope: run the whole pipeline (CAD, checks, physics, repairs, build pack) on a grid of prompts.

    python -m train.prompt_sweep --out runs/sweep --workers 6     # resumable; one JSON per prompt
    python -m train.prompt_sweep --out runs/sweep --report        # table only
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PAYLOADS = (25, 50, 100, 150, 200, 300, 400, 500)
SIZES = (25, 35, 45, 55, 65, 75, 85, 100)


def prompts():
    return {f"g{p:03d}_d{d:03d}": f"a two-finger gripper that can lift {p} g objects up to {d} mm wide, under $80" for p in PAYLOADS for d in SIZES}


def heldout(n=40, seed=20261221):
    """Random prompts off the grid: other wordings, servos, budgets. Not used to develop repairs."""
    import random
    r = random.Random(seed)
    forms = ("a simple two-finger gripper that can lift {p} g objects up to {d} mm wide{x}", "design a robot gripper for {p} g parts, max {d} mm{x}",
             "I need a claw to pick up {p} grams, objects up to {d} mm across{x}", "pincer gripper, payload {p} g, up to {d} mm{x}")
    out = {}
    for i in range(n):
        servo = r.choice(("", "", "", ", using MG90S servos", ", with STS3215 servos"))
        p = r.randint(20, 150) if "MG90S" in servo else r.randint(20, 500)
        x = servo + r.choice(("", "", f", under ${r.choice((50, 70, 90))}", ", with soft pads"))
        out[f"h{i:02d}"] = r.choice(forms).format(p=p, d=r.randint(22, 100), x=x)
    return out


def one(prompt, out):
    from p2h.agent import run
    t = time.time()
    rec = {"prompt": prompt}
    try:
        r = run(prompt, out)
        if r is None:
            log = (out / "run_log.md").read_text()
            gates = re.findall(r"GATE (\S+) FAILED", log)
            rec |= {"status": "FAIL", "why": gates[-1] if gates else "no design"}
        else:
            d, s = r["design"], r["suite"]
            rec |= {"status": r["status"], "servo": d.servo, "L1": d.L1, "L2": d.L2, "margin": d.torque_margin, "iterations": r["iterations"],
                    "objects": len(s), "held": sum(q["pass_all"] for q in s), "shook": sum(q["shake_all"] for q in s),
                    "usd": r["requirements"]["lines"][0], "failed_pack": [k for k, v in r["build_pack"].items() if not v["pass"]]}
            if r["status"] != "PASS":
                rec["why"] = ("physics" if rec["held"] < len(s) else ",".join(rec["failed_pack"]) or "requirements")
    except Exception as e:  # a crash is a result: count it, never hide it
        rec |= {"status": "CRASH", "why": f"{type(e).__name__}: {e}"[:200], "trace": traceback.format_exc()[-1500:]}
    rec["wall_s"] = round(time.time() - t, 1)
    return rec


def report(out, grid=True):
    recs = {p.stem: json.loads(p.read_text()) for p in sorted((out / "results").glob("*.json"))}
    if not grid:
        for k, r in recs.items():
            print(k, r["status"], f"shake {r.get('shook', '-')}/{r.get('objects', '-')}", r.get("servo", ""), r.get("why", ""), "|", r["prompt"])
    if grid:
        print("payload \\ size " + "".join(f"{d:>9}" for d in SIZES))
    for p in PAYLOADS if grid else ():
        cells = []
        for d in SIZES:
            r = recs.get(f"g{p:03d}_d{d:03d}")
            cells.append("." if r is None else f"{r['status'][:4]} {r.get('shook', '-')}/{r.get('objects', '-')}")
        print(f"{p:>9} g    " + "".join(f"{c:>9}" for c in cells))
    tally = {}
    for r in recs.values():
        k = r["status"] + (": " + r["why"][:70] if r.get("why") else "")
        tally[k] = tally.get(k, 0) + 1
    print(len(recs), "prompts", json.dumps(tally, indent=1))
    return recs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("runs/sweep"))
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--heldout", action="store_true", help="40 random off-grid prompts instead of the grid")
    ap.add_argument("--one", nargs=2, metavar=("KEY", "PROMPT"))
    a = ap.parse_args()
    res = a.out / "results"
    res.mkdir(parents=True, exist_ok=True)
    if a.one:
        k, p = a.one
        (res / f"{k}.json").write_text(json.dumps(one(p, a.out / k), indent=1, default=str))
        return
    if not a.report:
        def go(kp):
            k, p = kp
            if (res / f"{k}.json").exists():
                return
            try:   # one process per prompt: a native crash in OCC or MuJoCo cannot take the sweep down
                q = subprocess.run([sys.executable, "-m", "train.prompt_sweep", "--out", str(a.out), "--one", k, p], capture_output=True, text=True, timeout=a.timeout)
                bad = None if q.returncode == 0 else f"exit {q.returncode}: {q.stderr[-300:]}"
            except subprocess.TimeoutExpired:
                bad = f"timeout {a.timeout} s"
            if bad:
                (res / f"{k}.json").write_text(json.dumps({"prompt": p, "status": "CRASH", "why": bad}))
        with ThreadPoolExecutor(a.workers) as ex:
            list(ex.map(go, (heldout() if a.heldout else prompts()).items()))
    report(a.out, grid=not a.heldout)


if __name__ == "__main__":
    main()
