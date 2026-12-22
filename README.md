# prompt-to-hardware (p2h)

This project attempts to take a prompt and convert it into buildable hardware.

![The agent repairs a gripper that drops its object, builds a four-finger hand, and designs grippers for 64 prompts](docs/media/preview.gif)

**[Watch the full film](docs/media/p2h_film.mp4)** (62 seconds, no sound)

## Main takeaways

- **One prompt gives a full build pack:** CAD (STEP and STL), parts list with prices, wiring, firmware and an assembly guide.
- **It finds and fixes its own mistakes.** Its first gripper with enough torque kept only 2 of 5 objects when shaken. After its own repair, all 5 stay put.
- **It works on prompts it had not seen.** Of 40 new random prompts, 37 pass every design and physics check, and 34 also meet the budget when the prompt gives one.
- **The checker is hard to fool.** It rejects all 23 deliberately broken designs and accepts all 3 good ones.
- **Everything here is simulation.** Nothing has been printed or built yet.

## Results

### Two designs from one sentence each

| | Two-finger gripper | Four-finger hand |
|---|---|---|
| Prompt | 100 g, up to 60 mm, MG90S, under $50 | "Amazing Hand style", 150 g bottle |
| Verdict | PASS | PASS |
| Objects held in every test* | 5/5 | 4/4 |
| Survives shaking in every test* | 5/5 | 3/4 |
| Parts cost | $45.12 | $176.32 |
| Estimated mass | 76 g | 238 g |

\* Normal, half the time step, and 30% less friction.

### It found its own weak grip and fixed it

![Left: the earlier design drops a cylinder when shaken. Right: the repaired design holds it.](docs/media/before_after.gif)

Same 100 g cylinder, same shake, 30% less friction. The first version that passed the torque check (left) drops it.
The agent shortened the fingers by 12%, which adds grip force at no cost, and the new version (right) holds.

| Design | Torque margin | Survives shaking |
|---|---|---|
| First sizing, 5 V | 0.75 (too low) | not run |
| 6 V supply | 0.89 (too low) | not run |
| Soft fingertip pads | 1.60 | 2 of 5 |
| Fingers 12% shorter | 1.82 | 5 of 5 |

### The same pipeline builds a hand

![The generated four-finger hand curling, spreading and closing in simulation](docs/media/hand.gif)

Three fingers and a thumb, eight servos. Each finger hangs on two rods: push both to curl it, push them in opposite directions
to swing it sideways. The idea comes from Pollen Robotics' AmazingHand. A planner searches for grasps that survive a rougher test and writes them into the firmware.

### 64 prompts, 35 different grippers

![The camera pulls back over 64 generated grippers, each lifting and shaking its own test object](docs/media/field.gif)

Each prompt went through the whole pipeline on its own; similar requests can end in the same design. The first full run passed 54.
The failures showed what to fix, and now all 64 pass (`python -m train.prompt_sweep`).

| Prompts | Pass every design and physics check | Also meet the budget, if the prompt gives one |
|---|---|---|
| 64 on a grid: 25-500 g, 25-100 mm, under $80 (used to develop the repairs) | 64 | 64 |
| 40 random ones, new wording, servos and budgets (`--heldout`, not used to develop the repairs) | 37 | 34 |

Of the 6 misses, 3 cost about $75 against a stated $70, and 3 are locked to an MG90S servo that is too weak for the job.
The first run of these 40 scored 9 in the last column, because the parser's own $60 default was enforced even when the prompt
gave no budget. That default now only warns (25 designs go over it), which is a rule change, not a better design: 37 passed the design and physics checks both times.

### Explore the parts in 3D

GitHub can't run the viewer, so clone the repo and open `docs/viewer.html` in a browser. You can turn each design, pull it apart, click
a part for its name and weight, replay its grasp tests, and open any of the 64 grippers.

## How it works

1. **Write a typed spec:** payload, object sizes, servo, budget. If you name a servo or a voltage, the agent may not swap it.
2. **Size and synthesize:** grip force sets the torque, and a grid search picks the four-bar linkage that curls the fingertip.
3. **Draw the parts** as parametric solids.
4. **Check them:** printability, wall thickness, strength, overlaps through the whole motion, and whether the parts list matches the design.
5. **Test in physics:** MuJoCo closes, lifts, holds, shakes and releases each object, then repeats at half the time step and with 30% less friction.
6. **Repair and repeat:** a failed check triggers the cheapest fix first, then the whole loop runs again.

## Try it

```bash
pip install build123d mujoco trimesh manifold3d rtree matplotlib imageio pytest   # + graphviz for the wiring PNG
python -m p2h "a simple two-finger gripper that can lift 100 g objects up to 60 mm wide, MG90S, under \$40" --out runs/gripper
python -c "from pathlib import Path; from p2h.hand_agent import run_hand; run_hand('design an Amazing Hand style robot hand that can pick up a 150 g bottle', Path('runs/hand4'))"
pytest -q                        # 19 fast tests
pytest -q -m slow                # both end-to-end runs, ~3 min
python -m p2h.datagen --n 20 --out data/test.jsonl      # synthetic training data (add --physics for MuJoCo)
python -m train.rewards          # demo of the tiered RL reward on four specs
```
Rebuild the film (Blender 5 and ffmpeg; about an hour on an M3 Pro): see `demo/film/README.md`.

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

## Run details

**gripper2** ("two-finger gripper, 100 g, objects to 60 mm, MG90S, under $40"), 39 s, 4 iterations.
Result: **NEAR-FEASIBLE** (exit code 2), because the budget is a hard requirement and the pack costs $45.12.
The same brief with "under $50" is a PASS.
1. Torque gate failed at 5 V (margin 0.75) -> repair: run the MG90S at 6 V -> margin 0.89.
2. Torque gate failed again -> repair: TPU fingertip pads (needed friction drops) -> margin 1.60.
3. All 5 objects held, but only 2/5 survived shaking -> repair: fingers 12% shorter -> margin 1.82, **5/5 survive**.
4. Engineering gates pass: four-bar couples the distal at 0.81x the proximal angle; all parts printable; no
   solid overlaps at open, half and closed; open gap 72 mm clears the 60 mm object; fingertips meet at 26 deg
   (firmware clamps there); MuJoCo holds 5/5 objects (cylinders 20/40/60 mm, 40 mm sphere, 32 mm box, 100 g) at
   nominal, half timestep and -30% friction, and each falls when released. Build-pack checks all pass.
   Budget gate: $45.12 vs $40 (12.8% over; the 6 V supply $19.75 and screw kit $10 drive it). 76 g.
   The brief named the MG90S, so the agent may not swap it for a stronger servo.

**hand4** ("Amazing Hand style hand, 150 g"), about 4 min: 3 fingers + opposed thumb, 8 x Feetech
SCS0009 simulated at their rated 0.75 kgf·cm (not 50% of stall), two pushrods with ball links per
finger (both push = flex, opposite = abduct). Result: **PASS**.
- Layout synthesis ranks collision-free layouts first. At full finger length the best collision-free
  layout had torque margin 0.83, so the repair loop shortened the fingers to 90% (0.92), then 80%
  (32 + 25 mm, margin 1.16, 0 overlaps).
- Workspace: flexion 0-90 deg, abduction +/-20 deg; neighbours stay clear at +/-20 deg.
- Closed-loop MuJoCo with real rods, ball joints and connect constraints validates the firmware IK.
- Grasps (150 g): cylinders 30, 50 and 70 mm and a 50 mm sphere, all held at nominal, half time step and -30% friction. A planner tries up to six
  presets (palm height, outer fingers swung inward) and writes the ones that worked into the firmware. The 30 mm cylinder slips when shaken at -30% friction.
- A chassis plate joins the two palm blocks: 8 screws, each placed only where the palm is solid, and checked against every rod, horn and servo.
- BOM $176.32 (SCS0009 sold out / pre-order on the page read), 238 g.

**Grader test bench** (`python -m train.grader_bench`, ~1 min): 23 deliberately broken designs and 3
known-good controls. The first run had 20 and caught 16; the 4 misses were specs that quietly loosened the brief
(narrower object range, higher mass limit, bigger printer bed, budget made soft) and they scored a full
pass. With no-loosening checks in `train/rewards.py`: all caught. Later cases exposed three missing checks: a 5 V supply
in the parts list of a 6 V design, a finger too weak for its servo, and an overlap calculation that crashed. All are now caught: 23/23, 3/3 controls pass.

**Data engine**: 16 random gripper briefs in fast mode (no physics) all passed the CAD gates after
repairs, 8-15 s each; 6 more with physics all passed, holding 30/30 test objects (25-60 s each).
The first batch had passed only 3 of 12: it exposed a real template bug (big STS3215 servos collided
with the base) and a crash in the servo-upgrade repair, both now fixed.

## Honest limits
- With no budget in the prompt, the parser assumes $60 and only warns when a design costs more. Most designs that need the bigger servo do, at about $75.
- If you lock the gripper to a 5 V supply it still holds 5/5 objects, but 0/5 survive shaking. That is reported in the log, not gated.
- The hand's 4 A supply covers a typical grasp (2.0 A estimated), not all eight servos stalled at once (5.6 A estimated).
- Servo outlines, tab positions and the horn pocket are estimates until measured (`est_fields`).
- Sim is rigid-body MuJoCo; TPU friction 0.9 is assumed. Penetration > 1.5 mm counts as a failure.
- Wide, heavy grips are the weak spot: at 500 g and 100 mm the gripper holds all 5 objects but only 1 survives shaking. The 6 V supply that fixes most of it breaks the $80 budget.
- In hand4 the 70 mm cylinder tilts about 5 degrees in the grasp, 14 at -30% friction.
- hand4 v1 fingers are rigid curved pieces (no distal joint); its palm cover plate is not generated yet.
- A servo or voltage named in the brief is locked; if it can't carry the load the run fails or reports near-feasible instead of swapping it.
- Run status: PASS (exit 0), NEAR_FEASIBLE (exit 2, engineering gates pass but budget or mass is over by at most 15%), FAIL (exit 1).
- The data-engine numbers above and the surrogate numbers in docs/TRAINING_PLAN.md were measured before the Dec 21 torque, release-check, shake-repair and part-shape changes.
- Live sourcing (`p2h/sourcing.py`) could not be tested from the build sandbox (its proxy blocked
  jlcsearch; no API keys). Prices are from vendor pages read on 2026-12-21.
- Only two mechanism templates exist; free-form CAD by a model is milestone M5.
- Nothing is ever ordered. Lookups only.

## Related work and inspirations

- [AmazingHand](https://github.com/pollen-robotics/AmazingHand) (Pollen Robotics): the idea of driving each finger with two rods comes from this open-source hand.
- [RoboBuilder](https://arxiv.org/abs/2611.23855): agentic robot co-design with real-world video feedback.
- [AGCCD](https://arxiv.org/abs/2612.23116): agents that design a gripper and its controller together.
- [DeciCAD](https://arxiv.org/abs/2610.21755): CAD agents that choose typed actions instead of writing free-form code.
- [PhyCAD](https://arxiv.org/abs/2611.09401): text-to-CAD trained with physics-aware, hierarchical rewards.

Built with [build123d](https://github.com/gumyr/build123d), [MuJoCo](https://mujoco.org), [Blender](https://www.blender.org) and [three.js](https://threejs.org).

All visuals and parts of the code were made with the help of Claude.
