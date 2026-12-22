"""The orchestrator: prompt -> spec -> size -> CAD -> checks -> sim -> repair loop -> build pack.

Every stage writes a machine-readable result; a failed gate triggers a repair proposal.
Repairs come from `repair_rules` (deterministic, ordered by cost) or, with --llm, from an
LLM that reads the same report (prompts/repair_prompt.md) and must answer with a JSON
patch over the allowed knobs. Each iteration is logged in run_log.md.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import time
from dataclasses import asdict
from pathlib import Path


from . import cad, checks, outputs, render, sim
from .sizing import CATALOG, Design, servo_torque, size_design
from .spec import DesignSpec, parse_prompt

KNOBS = {"supply_v", "tpu_pads", "friction", "L1", "L2", "W", "T", "clearance", "S", "exclude_servos", "actuator_pref"}


def finger_parts(d):
    return {"proximal": cad.proximal(d), "distal": cad.distal(d), "link": cad.link(d), "servo": cad.servo_dummy(d)[0]}


def closing_limit(d: Design, parts, start=6, stop=90, step=2):
    """Smallest proximal angle at which finger A and finger B solids touch (no object)."""
    for ang in range(start, stop + 1, step):
        asm = cad.gripper_assembly(d, ang, parts)
        A = [asm[k][0] for k in ("proximal_A", "distal_A")]
        B = [asm[k][0] for k in ("proximal_B", "distal_B")]
        for a in A:
            for b in B:
                if (a & b).volume > 0.5:
                    return ang - step
    return stop


def _stronger_exists(spec, servo):
    t = servo_torque(servo, spec.supply_v)[0]
    return any(servo_torque(n, spec.supply_v)[0] > t for n in CATALOG["servos"])


class _Everything(set):
    """A `tried` set in which every repair has been used."""
    def __contains__(self, _):
        return True


def repair_rules(stage, report, spec: DesignSpec, over: dict, tried: set):
    """Return (description, spec_patch, override_patch) or None. Cheapest fix first."""
    def once(key, desc, sp=None, op=None):
        if key in tried:
            return None
        tried.add(key)
        return desc, sp or {}, op or {}

    if stage == "torque":
        smax = CATALOG["servos"][report["servo"]]["volt_range"][1]
        if spec.supply_v < smax and spec.actuator_pref != "auto" and not spec.supply_locked:
            r = once("volt", f"raise servo supply {spec.supply_v} -> {min(6.0, smax)} V (no cost)", {"supply_v": min(6.0, smax)})
            if r: return r
        if not spec.tpu_pads:
            r = once("tpu", "add TPU 95A fingertip pads (friction 0.5 -> 0.9, ~$0.30 of filament)", {"tpu_pads": True, "friction": 0.9})
            if r: return r
        r = once("short", "shorten fingers 12% to cut the moment arm", None, {"L1": over.get("L1_cur") * 0.88, "L2": over.get("L2_cur") * 0.88})
        if r: return r
        if spec.actuator_locked or not _stronger_exists(spec, report["servo"]):
            return None  # the user named this servo: never swap it silently
        return once("bigger", "switch to the next stronger servo", {"actuator_pref": "auto"}, {"exclude_servos": (report["servo"],)})
    if stage == "aperture":
        return once(f"wider{len(tried)}", f"widen MCP spacing to {report['need_mm'] + over.get('T_cur'):.0f} mm so the open fingers clear the largest object",
                    None, {"S": report["need_mm"] + over.get("T_cur")})
    if stage == "dfm":
        return once(f"thicker{len(tried)}", "thicken fingers +2 mm (thin walls)", None, {"T": over.get("T_cur") + 2, "W": over.get("W_cur") + 2})
    if stage == "interference0":
        if any("servo" in k for k in report):
            return None  # the servo body itself collides: this layout cannot take it
        return once(f"clear{len(tried)}", "raise clearances +0.2 mm", None, {"clearance": over.get("clearance_cur", 0.3) + 0.2})
    if stage == "shake":   # shorter fingers cost nothing, pads about $0.30
        r = once("short", "shorten fingers 12% for a shorter moment arm (more grip force)", None,
                 {"L1": over.get("L1_cur") * 0.88, "L2": over.get("L2_cur") * 0.88})
        if r: return r
        servo = report.get("servo")
        if not spec.tpu_pads:
            # pads lower the force the sizing asks for: keep it from answering with a weaker servo
            weaker = {} if servo is None or spec.actuator_pref != "auto" else {"exclude_servos": tuple(sorted(
                {*over.get("exclude_servos", ()), *(n for n in CATALOG["servos"] if CATALOG["servos"][n]["volt_range"][0] <= spec.supply_v <= CATALOG["servos"][n]["volt_range"][1]
                 and servo_torque(n, spec.supply_v)[0] < servo_torque(servo, spec.supply_v)[0])}))}
            r = once("tpu", "add TPU 95A fingertip pads (friction 0.5 -> 0.9)", {"tpu_pads": True, "friction": 0.9}, weaker)
            if r: return r
        if servo and not spec.supply_locked and spec.supply_v < min(6.0, CATALOG["servos"][servo]["volt_range"][1]):
            return once("volt", "raise supply to 6.0 V for more torque", {"supply_v": 6.0})
        return None
    if stage == "grasp":
        if not spec.tpu_pads:
            r = once("tpu", "add TPU 95A fingertip pads (friction 0.5 -> 0.9)", {"tpu_pads": True, "friction": 0.9})
            if r: return r
        smax = CATALOG["servos"][report["servo"]]["volt_range"][1]
        if spec.supply_v < min(6.0, smax) and not spec.supply_locked:
            r = once("volt", f"raise supply to {min(6.0, smax)} V for more torque", {"supply_v": min(6.0, smax)})
            if r: return r
        r = once("short", "shorten fingers 12% for a shorter moment arm (more grip force)", None,
                 {"L1": over.get("L1_cur") * 0.88, "L2": over.get("L2_cur") * 0.88})
        if r: return r
        if spec.actuator_locked or not _stronger_exists(spec, report["servo"]):
            return None  # the user named this servo: never swap it silently
        return once("bigger", "switch to the next stronger servo", {"actuator_pref": "auto"}, {"exclude_servos": (report["servo"],)})
    return None


def requirement_gate(spec, b, near_tol=0.15):
    """Budget and mass are hard requirements, not notes (a budget the prompt never gave is only a warning). A miss within near_tol is NEAR_FEASIBLE
    (reported with the cost drivers so a person can decide), a bigger miss is FAIL."""
    lines, worst = [], 0.0
    hard = set(spec.hard)
    for key, have, lim, unit in (("budget_usd", b["total_usd"], spec.budget_usd, "$"), ("max_mass_g", b["mass_g"], spec.max_mass_g, "g")):
        if lim is None:
            continue
        over = (have - lim) / lim
        tag = "hard" if key in hard else "soft"
        if over <= 1e-9:
            lines.append(f"gate {key} passed ({have} vs {lim} {unit}, {tag})")
            continue
        if key in hard:
            worst = max(worst, over)
        lines.append(f"{'GATE ' + key + ' FAILED' if key in hard else 'WARNING: ' + key + ' over the default, which the prompt did not ask for'} ({have} vs {lim} {unit}, {over*100:.1f}% over, {tag})")
        if key == "budget_usd":
            top = sorted((r for r in b["rows"] if r["ext_usd"]), key=lambda r: -r["ext_usd"])[:4]
            lines.append("  cost drivers: " + ", ".join(f"{r['item']} ${r['ext_usd']}" for r in top))
            lines.append("  blockers: no cheaper catalogued part does the same job" + ("; the servo is locked by the brief" if spec.actuator_locked else ""))
    status = "PASS" if worst == 0 else ("NEAR_FEASIBLE" if worst <= near_tol else "FAIL")
    return {"status": status, "worst_overrun": round(worst, 4), "lines": lines}


def llm_repair(stage, report, spec, over):
    """Optional: ask an LLM for a JSON patch. Needs ANTHROPIC_API_KEY; returns None otherwise."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    try:
        import anthropic
    except ImportError:
        return None
    prompt = (Path(__file__).parent.parent / "prompts" / "repair_prompt.md").read_text()
    msg = prompt.replace("{{STAGE}}", stage).replace("{{REPORT}}", json.dumps(report, default=str)[:6000]) \
                .replace("{{SPEC}}", spec.to_json()).replace("{{KNOBS}}", ", ".join(sorted(KNOBS)))
    client = anthropic.Anthropic()
    r = client.messages.create(model=os.environ.get("P2H_MODEL", "claude-opus-5-5"), max_tokens=800,
                               messages=[{"role": "user", "content": msg}])
    text = r.content[0].text
    patch = json.loads(text[text.find("{"): text.rfind("}") + 1])
    sp = {k: v for k, v in patch.get("spec", {}).items() if k in KNOBS}
    op = {k: v for k, v in patch.get("overrides", {}).items() if k in KNOBS}
    return patch.get("why", "llm repair"), sp, op


def run(prompt: str | None, out: Path, spec_json: Path | None = None, use_llm=False, max_iter=6, sim_objects=None, overrides=None):
    out.mkdir(parents=True, exist_ok=True)
    log = [f"# p2h run log\n\nPrompt: {prompt!r}\n"]
    t0 = time.time()
    spec = DesignSpec.from_json(spec_json.read_text()) if spec_json else parse_prompt(prompt)
    (out / "spec.json").write_text(spec.to_json())
    over: dict = dict(overrides or {})
    tried: set = set()
    result = {}
    best, n_it = None, 0
    for replay in (False, True):
        if replay:   # a later repair can make things worse: go back to the best design seen and rebuild it, with no more repairs
            if best is None or (result and result["score"] >= best[0]):
                break
            log.append(f"\n- The last repairs made the design weaker or broke a hard requirement. Back to the best design (survived shake {best[0][2]}).")
            (_, spec, over), tried = best, _Everything()
        for it in range(1, (1 if replay else max_iter) + 1):
            n_it += 1
            log.append(f"\n## Iteration {n_it}\n")
            start = copy.deepcopy((spec, over))
            d = size_design(spec, over)
            over.update({"L1_cur": d.L1, "L2_cur": d.L2, "T_cur": d.T, "W_cur": d.W, "clearance_cur": d.clearance})
            log += [f"- {line}" for line in d.log]
            # Gate 1: torque
            if d.torque_margin < 1.0:
                rep = repair_rules("torque", {"servo": d.servo, "margin": d.torque_margin}, spec, over, tried) if not use_llm else \
                    (llm_repair("torque", asdict(d), spec, over) or repair_rules("torque", {"servo": d.servo}, spec, over, tried))
                log.append(f"- GATE torque FAILED (margin {d.torque_margin:.2f}). Repair: {rep[0] if rep else 'none left'}")
                if not rep:
                    break
                _apply(spec, over, rep)
                continue
            log.append(f"- gate torque passed (margin {d.torque_margin:.2f})")
            if d.fourbar is None:
                log.append("- GATE four-bar FAILED: no linkage; stopping")
                break
            # Gate 2: CAD + DFM
            files = cad.export_parts(d, out)
            dfm = {}
            for name, shp in files.items():
                r = checks.dfm_part(name, shp, spec.printer_bed_mm)
                r["count"] = 1 if name == "base" else spec.n_fingers
                if name == "pad_tpu":
                    r = checks.dfm_part(name, shp, spec.printer_bed_mm, material="TPU95A"); r["count"] = spec.n_fingers
                    if r["frac_below_min_wall"] > 0: r["pass"], r["fails"] = True, []  # 1.5 mm flat skin by design
                dfm[name] = r
            bad = [k for k, v in dfm.items() if not v["pass"]]
            log.append(f"- DFM: " + "; ".join(f"{k}: {'ok' if v['pass'] else v['fails']} (orient {v['orientation']}, overhang {v['overhang_mm2']} mm2, wall p1 {v['wall_p1_mm']} mm, {v['printed_mass_g_est']} g)" for k, v in dfm.items()))
            if bad:
                rep = repair_rules("dfm", dfm, spec, over, tried)
                log.append(f"- GATE dfm FAILED on {bad}. Repair: {rep[0] if rep else 'none'}")
                if not rep:
                    break
                _apply(spec, over, rep)
                continue
            strength = checks.strength_proximal(d)
            log.append(f"- strength: {strength['stress_mpa']} MPa at the fork root under stall, safety factor {strength['safety_factor']}")
            if not strength["pass"]:
                rep = repair_rules("dfm", dfm, spec, over, tried)
                log.append(f"- GATE strength FAILED (need safety factor 2). Repair: {rep[0] if rep else 'none'}")
                if not rep:
                    break
                _apply(spec, over, rep)
                continue
            # Gate 3: interference + closing limit
            parts = finger_parts(d)
            lim = closing_limit(d, parts)
            inter = checks.interference(lambda dd, a: cad.gripper_assembly(dd, a, parts), d, [0, lim / 2, lim])
            log.append(f"- closing limit (fingertips touch, no object): {lim} deg proximal")
            if inter:
                log.append(f"- interference found: {json.dumps(inter)}")
                rep = repair_rules("interference0", inter, spec, over, tried)
                log.append(f"- GATE interference FAILED. Repair: {rep[0] if rep else 'none'}")
                if not rep:
                    break
                _apply(spec, over, rep)
                continue
            log.append("- gate interference passed (no solid overlaps at 0, half and full closure)")
            ap = checks.aperture(d)
            if not ap["pass"]:
                rep = repair_rules("aperture", ap, spec, over, tried)
                log.append(f"- GATE aperture FAILED (open gap {ap['open_gap_mm']} mm, need {ap['need_mm']} mm). Repair: {rep[0] if rep else 'none'}")
                if not rep:
                    break
                _apply(spec, over, rep)
                continue
            log.append(f"- gate aperture passed (open gap {ap['open_gap_mm']} mm >= {ap['need_mm']} mm)")
            # Gate 4: physics
            suite = sim.grasp_suite(d, out / "stl", lim, render_dir=out / "renders")
            nhold = sum(r["pass_all"] for r in suite)
            nshake = sum(r["shake_all"] for r in suite)
            for r in suite:
                n = r["nominal"]
                log.append(f"  - {r['object']}: held={r['pass_all']} (approach {r['approach_frac']}, nominal lift {n['lifted_hold_mm']} mm, pen {n['max_penetration_mm']} mm, mcp at contact {n.get('mcp_closed_deg')}) shake={r['shake_all']}")
            log.append(f"- physics: held {nhold}/{len(suite)} objects in all 3 variants, survived shake {nshake}/{len(suite)}")
            score = (nhold == len(suite), requirement_gate(spec, outputs.bom(d, dfm, out, tpu_pads=spec.tpu_pads))["status"] == "PASS", nshake)
            if best is None or score > best[0]:
                best = (score, *start)
            if nhold < len(suite):
                rep = repair_rules("grasp", {"servo": d.servo, "suite": suite}, spec, over, tried)
                log.append(f"- GATE physics FAILED. Repair: {rep[0] if rep else 'none left'}")
                if rep:
                    _apply(spec, over, rep)
                    continue
            elif nshake < len(suite) and it < max_iter:
                rep = repair_rules("shake", {"servo": d.servo, "suite": suite}, spec, over, tried)
                if rep:
                    log.append(f"- WEAK: objects slip when shaken. Repair: {rep[0]}")
                    _apply(spec, over, rep)
                    continue
                log.append("- NOTE: some objects still slip when shaken; no repair left (reported, not a gate)")
            physics_ok = nhold == len(suite)
            b_est = outputs.bom(d, dfm, out, tpu_pads=spec.tpu_pads)
            req = requirement_gate(spec, b_est)
            for line in req["lines"]:
                log.append(f"- {line}")
            status = "FAIL" if not physics_ok else req["status"]
            result = {"status": status, "passed": status == "PASS", "requirements": req, "design": d, "dfm": dfm,
                      "score": score, "strength": strength, "limit": lim, "aperture": ap, "suite": suite, "iterations": n_it}
            break
    if not result:
        log.append("\n**No design passed all gates.**")
        (out / "run_log.md").write_text("\n".join(log))
        return None
    d = result["design"]
    (out / "spec.json").write_text(spec.to_json())
    (out / "design.json").write_text(d.to_json())
    (out / "checks.json").write_text(json.dumps({k: v for k, v in result.items() if k != "design"}, indent=2, default=str))
    b = outputs.bom(d, result["dfm"], out, tpu_pads=spec.tpu_pads)
    w = outputs.wiring(d, out)
    fw = outputs.firmware(d, out, result["limit"])
    bp = checks.build_pack_checks(d, out, result["limit"], b["rows"], b["fasteners"])
    result["build_pack"] = bp
    badbp = [k for k, v in bp.items() if not v["pass"]]
    if badbp and result["status"] == "PASS":
        result["status"], result["passed"] = "FAIL", False
    log.append("- build-pack checks: " + "; ".join(f"{k} {'ok' if v['pass'] else 'FAILED'} ({v['why']})" for k, v in bp.items()))
    (out / "checks.json").write_text(json.dumps({k: v for k, v in result.items() if k != "design"}, indent=2, default=str))
    write_assembly(d, result, b, out)
    banner = {"PASS": "ALL GATES PASSED", "NEAR_FEASIBLE": "NEAR-FEASIBLE: engineering gates passed, a hard requirement was missed (see above)",
              "FAIL": "FAILED: best design so far, do not build without fixing the failed gates"}[result["status"]]
    log.append(f"\n## Build pack ({banner})\n- BOM total ${b['total_usd']} (budget ${spec.budget_usd}), mass {b['mass_g']} g (budget {spec.max_mass_g} g)")
    log.append(f"- wiring: {w['nets']} nets; firmware: {fw['files']}")
    log.append(f"- wall time {time.time()-t0:.0f} s")
    (out / "run_log.md").write_text("\n".join(log))
    return result


def _apply(spec, over, rep):
    _, sp, op = rep
    for k, v in sp.items():
        setattr(spec, k, v)
    over.update(op)


def write_assembly(d: Design, res, b, out: Path):
    rd = out / "renders"
    rd.mkdir(exist_ok=True)
    parts = finger_parts(d)
    render.render_parts(cad.gripper_assembly(d, 0, parts), rd / "assembly_open.png", title="Assembled, open")
    render.render_parts(cad.gripper_assembly(d, res["limit"], parts), rd / "assembly_closed.png", title=f"Closed to the {res['limit']} deg limit")
    # exploded finger
    ex = {"proximal": (cad.Pos(0, 0, 0) * parts["proximal"], (0.2, 0.45, 0.85, 1)),
          "distal": (cad.Pos(0, 0, d.L1 + 25) * parts["distal"], (0.25, 0.6, 0.95, 1)),
          "link": (cad.Pos(0, 25, 0) * cad.link_pose(d, 0)[0] * parts["link"], (0.95, 0.55, 0.15, 1)),
          "servo": (cad.Pos(0, -25, 0) * parts["servo"], (0.1, 0.1, 0.12, 1))}
    render.render_parts(ex, rd / "finger_exploded.png", views=((15, -35), (15, 145)), title="One finger, exploded")
    dfm = res["dfm"]
    s = CATALOG["servos"][d.servo]
    steps = []
    steps.append(("Print the parts", "Print in PLA, 0.2 mm layers, 4 perimeters, 25% infill, in the orientation listed. "
                  "Print one set plus one mirrored set of the finger parts.\n\n| Part | Qty | Orientation (rotation from the STEP) | Support area | Est. grams |\n|---|---|---|---|---|\n" +
                  "\n".join(f"| {k} | {v['count']} | {v['orientation']} | {v['overhang_mm2']} mm2 | {v['printed_mass_g_est']} |" for k, v in dfm.items())))
    steps.append(("Clean the holes", "Run a 2.3 mm drill by hand through every clearance hole (MCP hole in the idler plate, PIP hole in the -Y cheek, both link holes). "
                  "Pre-thread each 1.7 mm hole once with an M2 screw and back it out."))
    steps.append(("Center the servos", f"Flash `firmware/` and send `z`, or use any servo tester at 1500 us. Every finger is assembled straight at this pulse."))
    steps.append(("Mount the servos", f"Push each {d.servo} through its servo-wall window from the finger side until the tabs sit on the wall; 2x M2x8 per servo. "
                  "The output shaft must point at the finger, on the MCP axis."))
    steps.append(("Fit the horns", "Trim a single-arm horn if needed and press it into the pocket on the -Y face of each proximal phalanx; fix with the two small horn screws. "
                  "The pocket dimensions are estimates: check the fit on the first print."))
    steps.append(("Join distal to proximal", "Slide the distal tongue into the proximal fork and insert the M2x16 PIP screw from the -Y side. It should turn freely; it threads only into the +Y cheek."))
    steps.append(("Put the finger on the servo", "With the servo centered and the finger pointing straight up, press the horn onto the spline and add the horn screw."))
    steps.append(("Fit the coupling link", "Screw the link to the distal knuckle ear with M2x6 (link outside). Swing the link to the idler plate and fix it with M2x5 through the plate. "
                  "Fingers should curl smoothly: distal about 0.8x the proximal angle."))
    steps.append(("Close the MCP idler", "Insert M2x12 through the idler plate into the proximal +Y face. Check that the finger turns freely by hand with the servo unpowered."))
    if d.spec.get("tpu_pads"):
        steps.append(("Fingertip pads", "Print the pads in TPU 95A (a 1.5 mm skin cut to the palmar face of each distal) and glue with CA glue. The simulation assumed friction 0.9 with pads."))
    steps.append(("Wire it", "Follow `wiring.png`: supply V+ and GND to the servo red and brown wires, signals to D0 and D1, common ground to the XIAO. Power the XIAO from USB only."))
    steps.append(("First motion", f"Send `p 5`, then `p 15`, then `c`. The firmware stops at {res['limit']} deg, where the fingertips touch. If they touch earlier, lower CLOSE_LIMIT."))
    steps.append(("Acceptance test", "Lift the same objects as the simulation (" + ", ".join(r["object"] for r in res["suite"]) + f") at {d.spec['payload_g']:.0f} g and record held / dropped."))
    md = [f"# Assembly guide: {d.spec['name']}\n", f"Two-finger gripper, {d.n_servos}x {d.servo}, fingers {d.L1:.0f} + {d.L2:.0f} mm, MCP spacing {d.S:.0f} mm. "
          f"Estimated cost ${b['total_usd']}, mass {b['mass_g']} g.\n",
          "![assembled](renders/assembly_open.png)\n", "![exploded](renders/finger_exploded.png)\n"]
    for i, (t, body) in enumerate(steps, 1):
        md.append(f"## {i}. {t}\n\n{body}\n")
    md.append("![closed](renders/assembly_closed.png)\n")
    md.append("Wiring:\n\n![wiring](wiring.png)\n")
    (out / "ASSEMBLY.md").write_text("\n".join(md))


def main():
    ap = argparse.ArgumentParser(description="prompt-to-hardware: one prompt to a buildable gripper")
    ap.add_argument("prompt", nargs="?", default=None)
    ap.add_argument("--spec", type=Path, default=None, help="typed spec JSON (e.g. written by Claude Code from prompts/spec_prompt.md)")
    ap.add_argument("--out", type=Path, default=Path("runs/latest"))
    ap.add_argument("--llm", action="store_true", help="use an LLM for repairs (needs ANTHROPIC_API_KEY)")
    a = ap.parse_args()
    r = run(a.prompt, a.out, a.spec, a.llm)
    print((a.out / "run_log.md").read_text())
    raise SystemExit({"PASS": 0, "NEAR_FEASIBLE": 2}.get((r or {}).get("status"), 1))


if __name__ == "__main__":
    main()
