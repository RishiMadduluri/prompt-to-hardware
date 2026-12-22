# Paste-ready Claude Code prompts, one per milestone

Each prompt assumes Claude Code is opened in `prompt-to-hardware/` and has read CLAUDE.md.

## M1: reproduce
```
Read CLAUDE.md. Create a venv, install the packages listed there, run `pytest -q`, then run the
gripper and hand4 commands. Compare runs/gripper/run_log.md with the checked-in
runs/gripper_mg90s/run_log.md and tell me any number that differs by more than 5%.
Then open runs/gripper/stl/proximal.stl in my slicer settings (0.2 mm, 4 walls, 25% infill)
and report print time and grams. Do not change any gate.
Done when: all fast tests pass and both runs end with every gate passed.
```

## M2: measure the servos
```
I measured my servos with calipers (numbers below). Update p2h/catalog.json for MG90S and
SCS0009: body_mm, tab_len_mm, tab_thk_mm, tab_z_from_bottom_mm, tab_hole_spacing_mm,
shaft_offset_mm, shaft_boss_h_mm, and remove each measured field from est_fields. Also update
the horn pocket constants in cad.proximal (hub_r, arm_len, depth) from my horn.
Re-run both designs and the tests; show me which gates moved.
Measurements: <paste>
Done when: est_fields lists only what I did not measure and all gates still pass.
```

## M3: physical gripper and sim-vs-real
```
Write tools/acceptance.py that drives the gripper over serial (firmware/gripper_host.py),
and a CSV template for 5 objects x 10 lifts (held / dropped / slipped mm). After I fill it, compare
with checks.json and write a short sim-vs-real table with Wilson 95% intervals.
Done when: the script runs against a mock serial port in tests, and the report template exists.
```

## M4: live sourcing
```
I set MOUSER_API_KEY (and DIGIKEY_CLIENT_ID/SECRET) in my shell. Make p2h/sourcing.py work:
call each backend for "MG90S", "XIAO ESP32C3", "5V 4A power supply", log the raw response
shape, fix the parsers, and add tests that run only when the keys are set. Lookup only:
no cart, no order endpoints, ever.
Done when: `python -m p2h.sourcing MG90S` prints offers with price, stock and a URL.
```

## M5: free-form template written by the model
```
Add a template `parallel_jaw`: one servo, rack-and-pinion jaws. Write the build123d parts as a
new module p2h/templates/parallel_jaw.py that follows the same contract as cad.py (parts dict,
assembly(d, angle), export). Reuse checks.dfm_part, checks.interference and a MuJoCo grasp suite.
Write the CAD yourself, run the gates, and repair until all pass; keep the run log.
Done when: `python -m p2h "parallel jaw gripper ..."` passes all gates and tests cover the template.
```

## M6: data engine on HPC3
```
Use hpc3/datagen_array.sbatch to generate 20k fast and 2k physics samples into /pub/$USER/p2h/data.
Merge shards, deduplicate by spec hash, and write data/stats.md (pass rate by servo, payload,
object size; most common failing gate). Build P2H-Bench v0: 200 held-out briefs.
Done when: stats.md exists and the bench file has no overlap with the training shards.
```

## M7: SFT then GRPO pilot
```
Following docs/TRAINING_PLAN.md 3.1-3.2: (a) spec SFT on a small Qwen coder with LoRA using
hpc3/sft.sbatch; (b) evaluate schema validity and spec accuracy on P2H-Bench; (c) GRPO pilot with
rewards from p2h gates 0-3 via train/rewards.py (levels computed in order, physics only for the
top 2 per group). Checkpoint every 30 min (preemptible). Report curves and pass rates.
Ask me before anything that would cost more than $25 on the cloud.
```

## M8: computer-use stage A
```
Build a screen-reading dataset: save supplier pages and datasheet tables as screenshots, label
the field schema in docs/TRAINING_PLAN.md 3.4 (servo / controller / power), and render synthetic
variants with random layouts. Fine-tune a small open VLM to output the schema JSON. Evaluate
field F1 on held-out real pages. The environment must have no login, cart or checkout actions.
```

## M9: hand4 v2
```
hand4 v2: add a coupled distal joint (reuse the gripper's four-bar synthesis with the ground
pivot on the knuckle), give the thumb a stronger servo or a lower finger torque limit so objects
stop tilting, generate the palm cover plate and the bridge as real parts, and add an SO-101 wrist
adapter. Keep all gates passing; report mass against the 250 g SO-101 budget in the KB.
```

## M10: fast verifier and design cache
```
Read docs/TRAINING_PLAN.md section 5. Replace checks.interference with a mesh path: tessellate each part
once, place with 4x4 transforms (see train/bench_verifier.py), intersect with manifold3d. Keep the
OpenCascade path as a fallback and add a test that both agree on collide/no-collide for 10 random
designs. Add an on-disk cache keyed by a canonical hash of (spec, overrides, code version).
Done when: closing_limit and interference are >= 30x faster and all tests pass.
```

## M11: reward cascade, surrogate, soft rewards
```
Extend train/rewards.py: gates cheapest-first; soft scores from train/soft_reward.py; a surrogate
(train/surrogate.py) that skips physics when confident; random 10% physics audits; online AUROC
tracking that disables the surrogate below 0.95. Measure seconds per graded sample and reward
disagreement vs the full grader on 500 specs from train/gate_data.py.
Done when: a table of speedup and disagreement is written to data/cascade_report.md.
```

## M12: engineering megadocs corpus
```
Write p2h/megadoc.py: one long document per design (brief, spec, derivations with numbers, every gate
with its numbers, failures and repairs, BOM, assembly). Add geometry-hash dedup and a unit-aware
claim checker (pint) that recomputes every number in a doc and drops docs with a wrong one.
Generate 20k docs on HPC3 with hpc3/gate_array.sbatch-style arrays and report token counts.
```

## M13: difficulty-targeted GRPO pilot
```
Train the spec policy with GRPO (train/grpo_spec.py) using: briefs selected where the surrogate's
predicted pass rate is 0.3-0.7, G=16 with CPPO keep-4, hierarchical advantage over gate levels,
soft rewards. Compare against plain GRPO at equal GPU-hours. Checkpoint every 30 minutes.
Ask me before any cloud spend over $25.
```

## M14: self-play proposer and multi-turn repair RL
```
Add a proposer that writes briefs; reward it when the solver's pass rate is near 50% and the
rules-based p2h loop can solve the brief. Then make the solver multi-turn: it sees each gate
report and edits the spec, rewarded on the final design minus 0.05 per turn.
```
