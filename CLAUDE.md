# CLAUDE.md: prompt-to-hardware (p2h)

## What this project is
One prompt -> a buildable device: typed spec, mechanism synthesis, parametric CAD (build123d,
STEP/STL), printability and interference checks, MuJoCo physics tests, BOM with sourced prices,
wiring diagram, firmware, assembly guide. Two working templates: `gripper2` (two coupled-finger
gripper) and `hand4` (AmazingHand-style 3 fingers + thumb, 2 servos per finger in a
differential). Owner: Rishi (UCI CS + math). Training plan: docs/TRAINING_PLAN.md.

## Ground rules for any agent working here
- **Never order, buy, check out or log in to a store.** Sourcing is price/stock lookup only.
- Every number the pipeline uses must come from code or from `p2h/catalog.json` (with a source
  URL and a read date). Don't type specs from memory into code; add them to the catalog with
  their source, and mark estimates in `est_fields`.
- A design is "done" only when every gate passes. Never weaken a gate to make a design pass;
  fix the design or report the gate failure.
- Units: CAD in mm, MuJoCo in m, torque in N*m (kg*cm only in the catalog, converted by `KGCM`).
- Keep the LLM's job typed: it writes `DesignSpec` JSON or a repair patch over `KNOBS`; code does the rest.
- Sims are MuJoCo. Headless rendering on Linux uses EGL (set in `p2h/__init__.py`); other systems use their default.

## Layout
```
p2h/spec.py        DesignSpec + rule parser (LLM prompt: prompts/spec_prompt.md)
p2h/sizing.py      grip force -> torque -> servo choice; four-bar synthesis; power budget
p2h/cad.py         gripper2 CAD (finger, link, base, pads, servo dummy, assembly)
p2h/hand.py        hand4 CAD + differential kinematics (closed-form IK) + closed-loop MJCF
p2h/checks.py      DFM (trimesh), interference (OCC booleans), beam strength
p2h/sim.py         gripper MJCF + grasp suite (robustness variants, penetration cap, approach search)
p2h/agent.py       gripper orchestrator + repair rules (+ optional LLM repair)
p2h/hand_agent.py  hand4 orchestrator (layout synthesis, gates, BOM, firmware, guide)
p2h/outputs.py     BOM, wiring (graphviz), firmware, assembly guide
p2h/sourcing.py    Digi-Key / Mouser / Nexar / jlcsearch adapters (lookup only, untested here)
p2h/datagen.py     synthetic training data (trajectories, gates, failures)
train/rewards.py   tiered reward for a spec-writing policy (tested)
train/gate_data.py gate outcomes + per-gate cost on policy-like specs
train/surrogate.py cascade cost model + learned physics stand-in (tested on 130 samples)
train/soft_reward.py uncertainty-aware soft rewards
train/prompt_sweep.py  64-prompt grid and 40 held-out prompts through the full pipeline
train/bench_verifier.py mesh vs B-rep interference benchmark (64x, same answers)
demo/film/         film: scenes.py (replays graded trials) -> shots.py (Blender) -> edit.py; web.py packs docs/ viewer data
docs/              3D viewer (open docs/viewer.html), README media, plans; results live in README.md
tests/             pytest (fast by default; `-m slow` for end-to-end)
hpc3/, cloud/      Slurm + Apptainer and Modal scripts
```

## Commands
```bash
pip install build123d mujoco trimesh manifold3d rtree matplotlib imageio pytest
python -m p2h "a simple two-finger gripper that can lift 100 g objects up to 60 mm wide, MG90S" --out runs/gripper
python -c "from pathlib import Path; from p2h.hand_agent import run_hand; run_hand('Amazing Hand style hand, 150 g', Path('runs/hand4'))"
pytest -q            # fast tests (~10 s)
pytest -q -m slow    # end-to-end (~3 min)
python -m p2h.datagen --n 200 --out data/gripper.jsonl          # fast, no physics
python -m p2h.datagen --n 50 --physics --out data/gripper_phys.jsonl
```

## Milestones (prompts for each are in docs/milestones.md)
M1 Reproduce both runs on your Mac and print one gripper finger to check the horn pocket.
M2 Measure your servos (body, tabs, shaft offset, horn) and replace every `est_fields` entry.
M3 Physical gripper: print, assemble, run the acceptance test; log sim vs real per object.
M4 Live sourcing: get a Mouser key (free) and a Digi-Key client; make `sourcing.lookup` pass a test.
M5 New template from the LLM: free-form build123d for a parallel-jaw gripper, graded by the same gates.
M6 Data engine at scale on HPC3 (20k fast + 2k physics) and P2H-Bench v0.
M7 Spec SFT + trajectory SFT (small model), then a GRPO pilot on gates 0-3.
M8 Computer-use stage A: supplier-page and datasheet field extraction.
M9 hand4 v2: coupled distal joint, stronger thumb, palm cover plate, wrist adapter for the SO-101.
M10-M14 RL and mid-training efficiency work: see docs/TRAINING_PLAN.md section 5.

## Rules the grader enforces (do not loosen these to make a run pass)
- Status is PASS / NEAR_FEASIBLE / FAIL (exit 0 / 2 / 1). Mass is a hard requirement. Budget is hard when the
  prompt states one; the $60 default for a prompt with no budget only warns.
- Servo torque everywhere = min(50% of stall, rated torque) via `sizing.usable_torque`.
- A servo or voltage named in the brief is locked (`spec.actuator_locked`, `spec.supply_locked`).
- Before using the verifier as a reward, run `python -m train.grader_bench`; it must catch 23/23.
  Add a bench case for every new loophole you find.

## Known limits (keep this list honest)
- With the shake repair (fingers 12% shorter) the 6 V gripper holds and survives shaking 5/5. Locked to 5 V it holds 5/5 but survives 0/5;
  shake survival triggers a repair but is reported, not gated.
- The hand's 5 V 4 A supply does not cover all eight servos stalled at once (5.6 A est.).
- Servo outline dims, tab positions and horn pocket are estimates (`est_fields`); measure first.
- Held-out prompts (`train.prompt_sweep --heldout`, 40): 37 pass every design and physics gate, 34 are PASS overall.
  3 miss a stated $70 (they cost about $75), 3 fail physics locked to an MG90S. 25 go over the unstated $60 default, which only warns;
  when it was enforced, 9 were PASS.
- At 500 g / 100 mm the gripper holds 5/5 but survives shaking 1/5. hand4: the 30 mm cylinder slips when shaken at -30% friction.
- hand4 v1 fingers are one rigid curved piece; no distal joint; the palm cover plate is not generated yet.
- MuJoCo contacts are rigid-body approximations of TPU pads; sim friction 0.9 is assumed, not measured.
- Live sourcing adapters were not reachable from the build sandbox; prices come from pages read on 2026-12-21.
