# prompt-to-hardware (p2h)

One prompt in, a buildable device out: typed spec -> mechanism synthesis -> parametric CAD
(STEP + STL) -> printability, strength and interference checks -> MuJoCo physics tests ->
BOM with sourced prices -> wiring diagram -> firmware -> assembly guide. Every stage writes
numbers; any failed gate triggers a repair and another iteration.

![45-second demo, shown at 2x: the gripper prompt, two failed torque checks and their repairs, CAD, grasp tests, parts list](demo/gripper_demo.gif)

Full-speed video: [demo/gripper_demo.mp4](demo/gripper_demo.mp4), made from a real run by `demo/make_demo.py`.
**Everything here is simulation: nothing has been printed or built yet.**

Built on 2026-12-21 in a Linux container (CPU only) and re-run the same day on an Apple silicon Mac with the same results. Read CLAUDE.md before changing
anything, TRAINING_PLAN.md for the model-training plan, prompts/milestones.md for Claude Code prompts.

## Try it

```bash
pip install build123d mujoco trimesh manifold3d rtree matplotlib imageio pytest   # + graphviz for the wiring PNG
python -m p2h "a simple two-finger gripper that can lift 100 g objects up to 60 mm wide, MG90S, under \$40" --out runs/gripper
python -c "from pathlib import Path; from p2h.hand_agent import run_hand; run_hand('design an Amazing Hand style robot hand that can pick up a 150 g bottle', Path('runs/hand4'))"
pytest -q                        # 12 fast tests, ~10 s
pytest -q -m slow                # both end-to-end runs, ~3 min
python -m p2h.datagen --n 20 --out data/test.jsonl      # synthetic training data (add --physics for MuJoCo)
python -m train.rewards          # demo of the tiered RL reward on four specs
python demo/make_demo.py         # rebuild the demo video (needs ffmpeg)
```
To have an LLM write the spec instead of the rule parser: give Claude Code `prompts/spec_prompt.md`
plus your brief, save its JSON as `spec.json`, then `python -m p2h --spec spec.json --out runs/x`.
`--llm` uses Claude for repairs when `ANTHROPIC_API_KEY` is set.

## What a run produces (runs/gripper_mg90s, runs/hand4)
```
spec.json  design.json  checks.json  run_log.md      the reasoning, every number, every gate
step/*.step  stl/*.stl                               printable parts (+ mirrored copies) and the assembly
renders/*.png  renders/grasp_*.gif                   CAD views and MuJoCo grasp rollouts
bom.md  bom.csv                                      parts, quantities, prices with source URL and read date
wiring.png  wiring.dot  netlist.csv                  wiring diagram
firmware/                                            ESP32 sketch + host script (gripper) / IK host for 8 bus servos (hand)
ASSEMBLY.md                                          step-by-step build guide with print settings
```

## Results from this build

**gripper2** ("two-finger gripper, 100 g, objects to 60 mm, MG90S, under $40"), 37 s, 3 iterations.
Result: **NEAR-FEASIBLE** (exit code 2), because the budget is a hard requirement and the pack costs $40.43.
1. Torque gate failed at 5 V (margin 0.75) -> repair: run the MG90S at 6 V (no cost) -> margin 0.89.
2. Torque gate failed again -> repair: TPU fingertip pads (needed friction drops) -> margin 1.60.
3. Engineering gates pass: four-bar couples the distal at 0.83x the proximal angle (transmission
   angle >= 37 deg); all parts printable; no solid overlaps at open, half and closed; open gap 72 mm
   clears the 60 mm object with margin; fingertips meet at 22 deg (firmware clamps there); MuJoCo holds
   5/5 objects (cylinders 20/40/60 mm, 40 mm sphere, 32 mm box, 100 g) at nominal, half timestep and
   -30% friction, and each falls when released. **Shake test: only 1/5 survive** at the conservative
   MG90S torque (it was 5/5 at the old, optimistic torque). Build-pack checks all pass.
   Budget gate: $40.43 vs $40 (1.1% over; the supply $14.95 and screw kit $10 drive it). 81 g.
   The brief named the MG90S, so the agent may not swap it for a stronger servo.

**hand4** ("Amazing Hand style hand, 150 g"), about 3 min: 3 fingers + opposed thumb, 8 x Feetech
SCS0009 simulated at their rated 0.75 kgf·cm (not 50% of stall), two pushrods with ball links per
finger (both push = flex, opposite = abduct). Result: **PASS**.
- Layout synthesis ranks collision-free layouts first. At full finger length the best collision-free
  layout had torque margin 0.83, so the repair loop shortened the fingers to 90% (0.92), then 80%
  (32 + 25 mm, margin 1.16, 0 overlaps).
- Workspace: flexion 0-90 deg, abduction +/-20 deg; neighbours stay clear at +/-20 deg.
- Closed-loop MuJoCo with real rods, ball joints and connect constraints validates the firmware IK.
- Grasps (150 g): cylinders 30, 50 and 70 mm and a 50 mm sphere all held; 3 of 4 also at -30% friction.
- BOM $175.42 (SCS0009 sold out / pre-order on the page read), 193 g.

**Grader test bench** (`python -m train.grader_bench`, ~2 min): 20 deliberately broken designs and 3
known-good controls. First run caught 16/20; the 4 misses were specs that quietly loosened the brief
(narrower object range, higher mass limit, bigger printer bed, budget made soft) and they scored a full
pass. With no-loosening checks in `train/rewards.py`: 20/20 caught, 3/3 controls pass.

**Data engine**: 16 random gripper briefs in fast mode (no physics) all passed the CAD gates after
repairs, 8-15 s each; 6 more with physics all passed, holding 30/30 test objects (25-60 s each).
The first batch had passed only 3 of 12: it exposed a real template bug (big STS3215 servos collided
with the base) and a crash in the servo-upgrade repair, both now fixed.

## Honest limits
- The gripper is sized and simulated at 6 V, but the only supply in the catalog (and so in its parts list) is 5 V. Run at 5 V, the same design holds only 1/5 objects, so it needs a 6 V supply. No gate checks this yet.
- Servo outlines, tab positions and the horn pocket are estimates until measured (`est_fields`).
- Sim is rigid-body MuJoCo; TPU friction 0.9 is assumed. Penetration > 1.5 mm counts as a failure.
- Small spheres (~22 mm) slip out of the gripper's pinch; in hand4 the three fingers overpower the thumb, so objects tilt.
- hand4 v1 fingers are rigid curved pieces (no distal joint); its palm cover plate and bridge are placeholders.
- A servo or voltage named in the brief is locked; if it can't carry the load the run fails or reports near-feasible instead of swapping it.
- Run status: PASS (exit 0), NEAR_FEASIBLE (exit 2, engineering gates pass but budget or mass is over by at most 15%), FAIL (exit 1).
- The data-engine numbers above and the surrogate numbers in TRAINING_PLAN.md were measured before the Dec 21 torque and release-check fixes.
- Live sourcing (`p2h/sourcing.py`) could not be tested from the build sandbox (its proxy blocked
  jlcsearch; no API keys). Prices are from vendor pages read on 2026-12-21.
- Only two mechanism templates exist; free-form CAD by a model is milestone M5.
- Nothing is ever ordered. Lookups only.
