# Training a prompt-to-hardware model: data, pretraining, fine-tuning, reasoning and computer use

Written 2026-12-21 alongside the working `p2h` pipeline in this folder. Every cost is an
estimate from the KB's cloud price sheet (RunPod L40S $1.09/h, A100 80 GB $2.09/h, H100 PCIe
$2.89/h; Modal Starter $30/month credit; UCI HPC3 free-gpu/free-gpu32 are free but preemptible,
3-day max). Anything over about $25 is flagged **[> $25]**.

## 0. The core idea: the pipeline is the teacher and the grader

The thing that makes this trainable is already built: `p2h` turns a brief into a design and
then *checks* it with gates that cannot be talked around (OpenCascade validity, printability,
solid interference, torque margins, closed-loop MuJoCo grasps, a BOM with sourced prices).
That gives three things a model needs and that the open CAD-LLM literature mostly lacks:

1. **Unlimited verified examples** (`p2h.datagen`): random briefs -> full trajectories, including
   failures and the repair that fixed them.
2. **Verifiable rewards** at several levels, so RL can work on *function*, not just shape match.
3. **A fixed contract** (typed spec in, build pack out) so a model can be swapped in at any stage
   and graded the same way.

Today the LLM's job in `p2h` is small (write the spec; optionally propose repairs). The training
plan grows that job in four steps until the model writes the mechanism and CAD itself, reads
datasheets and supplier pages on screen, and explains its engineering with checkable reasoning.

| Stage the model takes over | Today in p2h | Trained model target |
|---|---|---|
| Brief -> spec | rules or Claude (prompt) | small model, >98% schema-valid, asks when the brief is ambiguous |
| Gate failure -> repair | ordered rules | learned repair policy, fewer iterations, novel fixes |
| Mechanism + CAD | fixed templates (gripper2, hand4) | free-form build123d for new mechanisms, graded by the same gates |
| Parts -> BOM | curated catalog + API adapters | tool use + computer use on vendor sites and datasheets |
| Explanation | run log | chain of thought whose every number is re-checked |

## 1. What the model has to know (capabilities)

- **Spec writing**: turn vague asks into requirements with units, and know which requirement
  drives the design (payload and friction drive torque; object range drives aperture).
- **Mechanism reasoning**: statics (force -> torque -> actuator), kinematics (four-bars,
  differentials, Jacobians), tolerances, print orientation vs load direction.
- **CAD as code**: build123d with design intent (named parameters, not literal coordinates),
  clearances, pin/tap holes, mirrored parts, assemblies with joint frames.
- **Reading verifier output**: an interference report, a DFM margin, a penetration depth, and
  mapping each to the right edit (the "counterexample-guided" loop from the KB's CAD notes).
- **Electronics**: servo families and protocols (PWM vs TTL bus), voltage/current budgets,
  common ground, logic levels, connector types.
- **Sourcing**: find a real part number, read its datasheet table and supplier page, notice
  traps (sold out, pre-order lead time, voltage variants, kg·cm vs N·m), never buy.
- **Assembly**: order operations so every screw is reachable, write steps a first-time builder
  can follow, and say which dimensions are estimates to measure.
- **Knowing its limits**: say "the template can't fit an STS3215" (a real failure today) instead
  of producing confident garbage.

## 2. Pretraining data (continued pretraining / mid-training corpus)

You will not pretrain from scratch. The question is whether a **continued pretraining** pass
on a hardware corpus beats going straight to SFT. My recommendation: build the corpus first
(it is needed anyway for retrieval and SFT), then run CPT only if SFT on a 7B coder plateaus.

### 2.1 Sources (license first, then quality)

| Bucket | Sources | Licence notes | What it teaches |
|---|---|---|---|
| CAD code | GitHub repos using build123d / CadQuery / OpenSCAD; CadQuery examples; build123d docs and tutorials | keep MIT/Apache/BSD/CC-BY; drop no-licence repos | API fluency, idioms |
| CAD datasets converted to code | DeepCAD, Fusion 360 Gallery, Text2CAD, CADPrompt, Text2CAD-Bench (eval only) | check each dataset's terms; DeepCAD lineage has heavy duplicates (KB note) | shape vocabulary; converted programmatically to build123d |
| Open robot hardware | AmazingHand (mechanics CC BY 4.0, code Apache-2.0), LEAP, ORCA (software MIT), SO-100/101, Aero Hand, Menagerie MJCF/URDF (Apache-2.0) | per repo | real mechanisms, BOMs, assembly docs, MJCF |
| Electronics | KiCad projects with BOMs, Arduino/ESP32 servo code, manufacturer datasheets (text + tables), application notes | datasheets: use for training text only where terms allow; otherwise keep for retrieval, not weights | part parameters, wiring, protocols |
| Assembly instructions | build guides of the open robots above; iFixit guides (CC BY-NC-SA: research use only) | non-commercial terms matter if you ever ship a product | step ordering, wording |
| Engineering text | open textbooks on mechanism design and statics; MuJoCo docs; slicer docs | open licences only | the reasoning vocabulary |
| Synthetic (largest, cleanest) | `p2h.datagen` at scale + new templates | yours | grounded trajectories with verified numbers |

### 2.2 Pipeline

```
crawl/download -> licence filter -> exact + MinHash dedup -> parse/execute filter
  (CAD code must run in a sandbox and produce a valid solid; MJCF must load in MuJoCo)
-> unit normalisation (mm, N, N*m; kg*cm kept with explicit conversion)
-> pairing (code <-> 4-view renders <-> captions; datasheet table <-> structured fields)
-> decontamination against the eval set (P2H-Bench, Text2CAD-Bench L1-L4)
-> mixture: ~40% code (CAD + firmware), 25% synthetic trajectories, 15% hardware docs,
   10% datasheet/table text, 10% general code to avoid forgetting
-> pack to 8k-16k tokens, keep each design (spec + code + checks) in one sample
```
Executing CAD in the filter matters: the KB's notes show that CAD-code models trained on
unexecuted code keep high invalid rates (Text2CAD-Bench: invalid rate climbs to 70-90% on
complex parts for most LLMs). Every code sample in the corpus should have run once.

### 2.3 Size and cost
- Corpus target: 0.5-2B tokens after filtering (synthetic can be scaled at will: `p2h` makes a
  gated gripper design in 10-20 s of CPU without physics, about 60 s with physics).
- CPT of a 7B coder on 1B tokens: about 6 x 7e9 x 1e9 = 4.2e19 FLOP, roughly 100 A100-hours at
  realistic utilisation, about $210 on RunPod **[> $25]**. A 1.5B model on the same tokens is
  about 20 A100-hours, about $45 **[> $25]**, or free on HPC3 if it checkpoints every 30 min.
- Recommendation: **skip CPT for v1**. Spend first on data and SFT; revisit CPT if the SFT model
  keeps failing on API details (wrong build123d calls) rather than on design judgement.

## 3. Post-training

### 3.1 SFT, three curricula

1. **Spec SFT** (cheap, do first): 20-50k (brief -> spec JSON) pairs. Briefs come from templates
   plus paraphrases written by a strong model (Claude), specs from the rule parser corrected by
   the pipeline outcome. Add "ambiguous brief -> clarifying question" examples so the model learns
   to ask. Model: Qwen-family 1.5-3B coder; LoRA on the 2070 Super fits (QLoRA <= 3B), or
   1-2 GPU-hours on an L40S (~$2).
2. **Agent-trajectory SFT**: the model calls p2h's stages as tools, reads each report and
   repairs. Data: (a) synthetic trajectories from `p2h.datagen` (rules as the policy), (b) teacher
   trajectories where Claude drives the same tools and is *only kept when every gate passes*
   (rejection sampling), (c) failure-then-fix pairs. 7B coder, LoRA r=16-64, 16k context:
   ~10-20 L40S-hours, $11-22.
3. **CAD-code SFT** for free-form mechanisms: the model writes build123d for a part given the
   spec and neighbouring parts' interfaces (servo pockets, pin holes, clearances). Keep only
   samples that pass levels 0-2 below. This is where new templates come from (parallel-jaw,
   rack-and-pinion, wrist, leg).

### 3.2 RL with verifiable, tiered rewards (GRPO/GSPO)

Reward levels, each computed only if the level below passes (the PhyCAD-style hierarchy the
KB recommends, with its "hierarchical balanced advantage" so a strong sub-score can't hide a
failed requirement):

| Level | Check (all already implemented in p2h) | Signal |
|---|---|---|
| 0 Executes | build123d runs in a sandbox, valid single solid, watertight | pass/fail |
| 1 Fits | no solid overlaps over the range of motion; servo fits its pocket; linkage has a solution | fraction of pairs clear |
| 2 Printable | min wall, overhang area, bed fit, strength margin | normalised margins |
| 3 Works | MuJoCo grasp suite with robustness variants (half timestep, -30% friction) and the penetration cap | objects held / total |
| 4 Buildable | every BOM line is a real part: MPN resolves in a live search or the curated catalog, in stock or with stated lead time, voltage-compatible with the supply | fraction of valid lines |
| 5 Good | cost and mass under budget, fewer parts, fewer iterations | shaped bonus |

Anti-reward-hacking, built in from day one (the KB's simulator-exploitation notes):
held-out object set and poses for evaluation only; penetration > 1.5 mm = fail; re-score
winners at half the timestep and lower friction (already in the suite); a minimum wall rule so
fingers can't be paper-thin; part numbers verified against a source, never trusted from text;
and a periodic real print of the top designs.

Compute: 1.5B model, G=8 samples per brief, level 0-2 rewards are CPU-only and fast (seconds),
level 3 adds ~60 s per design on one CPU core, so physics is the bottleneck, not the GPU.
Plan: run levels 0-2 on every sample and level 3 only on the top 2 per group. HPC3 is a good
fit (CPU-heavy, preemptible-friendly). A 300-step pilot on a 1.5B model: ~6-10 L40S-hours plus
CPU, ~$7-11; a 7B run with physics on the cloud: ~60-100 GPU-hours plus CPU, ~$70-200 **[> $25]**.

### 3.3 Training the chain of thought

Goal: reasoning a builder can audit, where every number is checked.

- **Traces from the pipeline**: `run_log.md` already contains the exact engineering chain
  (grip force -> torque at the arm -> servo choice with derating -> margin -> four-bar ratio ->
  transmission angle -> closing limit -> grasp results). Convert each into a natural-language
  reasoning trace with the same numbers. These are free, correct and plentiful.
- **Process reward**: a checker parses claims of the form "<quantity> = <value> <unit>" and
  recomputes them (unit-aware: `pint`), and checks catalog facts ("MG90S stall 2.8 kg·cm at 6 V")
  against the catalog or a live source. Step reward = fraction of verifiable claims that are
  correct; unverifiable claims are neutral, not rewarded. Combined with the outcome reward from
  3.2. This teaches "compute, then claim" and punishes made-up specs.
- **Self-consistency gate**: if the CoT says "margin 1.13" and the code computes 0.86, the sample
  fails regardless of outcome. That kills the classic failure where the reasoning and the
  artifact disagree.
- **Length discipline**: penalise reasoning tokens beyond what the verified claims need, so the
  model doesn't pad.

### 3.4 Training computer use (so the agent knows what to look for)

Most hobby-robot parts (Feetech, TowerPro, Waveshare boards) are not in the Digi-Key/Mouser
APIs, and many datasheets are images or PDFs. That is why computer use matters here. The trick
is to make "what to look for" explicit and checkable.

**A. Field schemas per part class** (the "what to look for"):

| Part class | Must read | Traps to catch |
|---|---|---|
| Servo | stall torque *and the voltage it's quoted at*, voltage range, protocol (PWM / TTL bus / RS485), body L x W x H, tab spacing, spline, weight, price breaks, stock, lead time | kg·cm vs N·m; SCS0009 vs SCS009 naming; "sold out / pre-order 10-20 days"; 7.4 V vs 12 V variants of the same model |
| Controller | logic level, UART/PWM pins, 5 V tolerance, USB | 3.3 V logic into 5 V devices |
| Power | voltage, current, plug size and polarity | "out of stock" on the very supply the guide names |
| Fasteners / balls | thread, length, head, ball size | kit contents vs listing photos |
| Filament | diameter, material, price per kg | sale vs regular price |

**B. Three training stages**

1. *Screen reading (SFT)*: screenshots of supplier pages and datasheet tables -> the field
   schema as JSON. Ground truth from pages you snapshot and label once (start with ~500 pages;
   the catalog in this repo is the seed) plus synthetic pages: render the same product facts into
   many random layouts, languages and currencies so the model learns the *fields*, not a site.
2. *Navigation in a sandbox (RL)*: an offline mirror of supplier sites (saved HTML served
   locally, WebArena-style), tasks like "find a 6 V micro servo with >= 2.5 kg·cm under $5 in
   stock". Reward = extracted fields match ground truth + chosen part satisfies the spec + the
   evidence screenshot shows it. **Checkout, login and payment pages are hard-negative states
   with a large penalty and the episode ends**: the agent looks up, it never buys.
3. *GUI CAD and slicer*: FreeCAD or Onshape and OrcaSlicer tasks (e.g. "set 4 perimeters, 25%
   infill, orient the proximal on its side, read the print time"). Reward = the exported file
   matches the target under the same geometric verifiers, or the slicer's reported time/grams.

Model: an open vision-language model in the 7B class fine-tuned for GUI grounding (check what is
current on Hugging Face when you start; the KB's agent-benchmark notes say GUI benchmarks
saturate fast, so evaluate on your own sandbox, not a public leaderboard). Data generation
for stage A is CPU work; stage A SFT is ~5-10 L40S-hours ($5-11); stage B RL with a browser in
the loop is the expensive one, ~50+ GPU-hours **[> $25]**, so start with A and evaluate.

Safety rules baked into the environment, not just the prompt: no real credentials in the
sandbox; network egress blocked except the mirror; the action space has no "type card number";
any page whose URL or DOM looks like a cart/checkout ends the episode with a penalty.

### 3.5 Evaluation (build this before training)

- **P2H-Bench**: 200 briefs across templates, 50 held-out mechanism types the model never saw,
  each graded by gate levels 0-5. Report pass rates with Wilson intervals (the KB's habit).
- **Repair efficiency**: iterations to pass vs the rule policy (today: gripper passes in 3
  iterations, 65 s).
- **Claim accuracy**: fraction of numeric claims in the CoT that the checker confirms.
- **Sourcing accuracy**: field-level F1 on held-out supplier pages; % of BOM lines that resolve.
- **Reality check**: print and build the top 5 designs per quarter; measure grasp success on 10
  objects x 10 trials; this is the only number that can't be gamed.

## 4. Order of work and cost

| Step | What | Where | Cost |
|---|---|---|---|
| 1 | Grow datagen to 20k grippers + 2k hands (fast mode), 2k with physics | HPC3 `free` CPU array | $0 |
| 2 | P2H-Bench v0 + claim checker | laptop | $0 |
| 3 | Spec SFT, 1.5-3B | 2070 Super or Modal credit | $0-3 |
| 4 | Trajectory SFT, 7B LoRA | HPC3 free-gpu (A30/L40S if exposed) or RunPod L40S | $0-22 |
| 5 | GRPO pilot, 1.5B, levels 0-3 | HPC3 | $0 (or ~$10 cloud) |
| 6 | Computer-use stage A (screen reading) | L40S | ~$5-11 |
| 7 | Bigger RL / computer-use stage B | cloud | **[> $25]**, ask first |

Scripts for steps 1, 3-5 are in `hpc3/` and `cloud/`.

---

# 5. Deep dive: making RL and pretraining much more efficient, higher quality and more accurate

Added 2026-12-21 (evening) after Rishi asked for 100x on efficiency, quality and accuracy.
Honest framing first: no single method gives 100x. What the literature and our own measurements
support is a **stack of independent multipliers**, each 1.5-60x, whose product clears 100x in
wall-clock cost per unit of improvement. Every row below is marked **measured** (run in this repo
today), **paper** (number from the cited work), or **estimate**.

## 5.1 What we measured today on p2h (new scripts in `train/`)

| Experiment | Script | Result |
|---|---|---|
| Where grading time goes, 130 policy-like specs (random briefs + perturbed voltage, pads, servo, finger sizes; graded once, no repairs) | `train/gate_data.py`, `train/surrogate.py` | sizing 1.4 s, CAD + DFM 2.6 s, **interference 4.3 s**, physics 3.5 s per sample. The CAD interference check, not MuJoCo, is the slowest gate. Cheapest-first ordering alone saves only 1.2x because 82% of specs reach the last gate. |
| Interference with cached meshes + manifold3d booleans instead of OpenCascade B-rep booleans | `train/bench_verifier.py` | **64x faster per pose** (0.58 s -> 0.009 s), identical collide/no-collide answers on 576 of 576 part pairs |
| Learned stand-in for the MuJoCo gate (random forest on spec + sizing features, 129 samples; rerun Dec 21 with folds grouped by brief) | `train/surrogate.py` | AUROC **0.999** grouped by brief (0.997 random split; 127 of the 129 briefs are distinct, so grouping changed little). Trusting it when confident (p < 0.1 or > 0.9) skips 69% of physics runs with 0/129 wrong rewards, but the **95% upper bound on the true wrong-reward rate is 2.9%**, not 0. Torque margin carries most of the signal, so this physics gate is largely re-measuring the torque gate. **Labels predate the Dec 21 torque and release-check fixes: regenerate before relying on them.** |
| Soft, uncertainty-aware reward vs hard gate | `train/soft_reward.py` | Among designs that all passed the hard torque gate, the soft torque score predicts the physics outcome with **AUROC 0.77**. (The hard gate's 0.50 there is true by construction, since every sample in that subset passed it; the result is the 0.77, not the comparison.) |
| Grader test bench: 20 deliberately broken designs + 3 known-good controls | `train/grader_bench.py` | First run caught **16/20**. All 4 misses were the policy *loosening the brief* (object range narrowed, mass limit raised, printer bed enlarged, budget made a soft requirement) and each scored a full pass. After adding no-loosening checks to `train/rewards.py`: **20/20 caught, 3/3 controls pass.** Hand grader not yet covered. |
| Token budget of the action space | file sizes | typed spec **~160 tokens**; the build123d code for one finger alone **~1,200 tokens**; a full engineering "megadoc" (run log + BOM + guide) ~2,600 tokens |

Caveats: 129-160 samples, one template; the surrogate is only valid on the distribution it was fit
on, so in RL it must be refreshed online (5.3, item 4).

### 5.1b Corrections after the Dec 21 outside review

- **Budget, mass and a named servo are hard requirements now.** The $40 gripper came in at $40.43 and
  used to pass with a note; it now reports **NEAR-FEASIBLE** (within 15%) with the cost drivers.
  A brief that names a servo or a voltage locks it: repairs may not swap either.
- **Servo torque in sizing and simulation is min(50% of stall, rated torque).** SCS0009 was simulated
  at 1.15 kgf·cm against its 0.75 rated (about 1.5x). MG90S now uses the conservative 1.8/2.2 kgf·cm
  (4.8/6 V) from the maker's sheet instead of retailer figures. Effects: the gripper still holds all
  5 objects but survives the shake test on 1/5 (was 5/5); the hand's torque margin fell to 0.83 and it
  passes only after the repair loop shortened the fingers to 80% (32 + 25 mm).
- **New anti-hacking checks:** the open fingers must clear the largest object (aperture gate);
  an object that starts inside the fingers, or does not fall when released, is not a grasp; build-pack
  checks tie the files to the design (supply within servo range, controller matches servo type, BOM
  servo count, every joint has a screw, firmware limit at or below the collision limit, friction
  believable for the contact material); the reward rejects any spec that loosens the brief.
- **Positioning.** RoboBuilder (arXiv 2611.23855) found none of its first 15 sim-passing designs crossed
  the real course; AGCCD (arXiv 2612.23116) co-designs grippers and controllers over 28 mechanisms.
  p2h's distinct parts are sourcing, electronics, firmware and assembly in one pack, and learning repair
  policies from graded outcomes. **Build one design physically before scaling training** (item 8 below).
- **Still open:** release-and-regrasp, swept-motion (continuous) collision checks between sampled poses,
  solver-setting sensitivity beyond two timesteps, and a grader bench for the hand.
- **CPPO caution.** Keeping only the top-|advantage| rollouts (E5) can starve rare successes; pair it
  with DAPO-style dropping of zero-variance groups rather than using it alone.

## 5.2 RL: efficiency (compute per useful update)

| # | Lever | Evidence | Expected gain | How in p2h |
|---|---|---|---|---|
| E1 | **Typed action space** instead of free code: the policy emits specs and typed CAD operations, code does geometry | DeciCAD (arXiv 2610.21755): typed semantic CAD actions beat a coding harness; GRPO *improved* F1 in the typed harness (0.744 -> 0.788) but *lowered* it in the coding one (0.646 -> 0.625); 45-88% fewer output tokens than Claude Code. **paper** | ~7.5x fewer generated tokens (160 vs 1,200 for one finger) **measured**, plus denser reward | Keep the spec/patch interface for RL; for new mechanisms (M5) design a typed op set (`add_pin_joint`, `pocket_for(servo)`, `fourbar(G, D)`) rather than raw build123d |
| E2 | **Fast verifiers**: mesh booleans on cached meshes; cache every graded design by a canonical parameter hash | 64x on interference **measured**; duplicate specs inside a GRPO group become common as the policy sharpens **estimate** | interference 64x; overall grading ~3-5x **estimate** | `train/bench_verifier.py` -> replace `checks.interference` (milestone M10) |
| E3 | **Multi-fidelity reward cascade + learned surrogate** with random audits | 53-69% physics skipped at 0/129 wrong (95% upper bound 2.9%) **measured**; ARRoL trains a quality head inside the RL loop for the same purpose **paper** | physics 2-3x (more only with more data) | **low priority now**: with the 64x interference verifier (E2), physics is no longer the bottleneck, so build E2 first; cheap gates first; surrogate decides; always run real physics on a random 10% to keep it honest |
| E4 | **Difficulty-targeted briefs** (keep briefs whose predicted pass rate is near 50%) | Online difficulty filtering (EACL 2026): policy improvement is lower-bounded by the variance of task success; balanced filtering +12% in under half the GRPO steps. Self-play efficiency study (arXiv 2612.10086): no per-token gain above 50% pass rate; a 4-shot probe flags all-pass prompts at AUROC 0.85-0.92. DEPO (ICLR 2026): 20% of data + 40% of rollouts reach 99% of full-GRPO accuracy, 1.6-1.85x faster. **paper** | ~2x | p2h's own surrogate predicts pass rate with **zero rollouts**, so brief selection is free |
| E5 | **Rollout economy**: generate G=16, back-propagate only the 4 with largest abs(advantage); prune hopeless rollouts mid-generation | cadrille's Dr. CPPO (keep 4 of 16); ARRoL online pruning up to 1.7x faster and +2.3-3.0 accuracy **paper** | backward pass ~4x, generation ~1.5x | for spec outputs generation is short, so CPPO matters most |
| E6 | **Asynchronous actor / grader split** | graders are CPU work (CAD, MuJoCo); policy is GPU work. **estimate** | keeps the GPU near 100% busy, ~2x | HPC3 CPU array as the grader pool, one GPU for the policy |
| E7 | **GPU-batched physics** for the samples that still need it | MuJoCo MJX / MuJoCo Warp run thousands of worlds in parallel (KB skill note) **estimate** | 10x+ on the physics share | port the grasp suite to MJX once the mesh-collision models are frozen |

Rough product for the spec-writing policy: tokens 7.5x x grading 3-5x x physics 2-3x (only on
the physics share; revised down Dec 21) x brief selection 2x x rollout economy 1.5-4x ≈ **50-500x** less wall-clock per
useful update than a naive "free code, full grader on every sample, random briefs" GRPO loop.
The low end assumes the conservative surrogate band; the high end assumes the tight one plus
GPU physics. Treat the product as an estimate until milestone M11 measures it end to end.

## 5.3 RL: quality and accuracy (what the model actually learns)

1. **Hierarchical rewards, never a flat sum.** PhyCAD (arXiv 2611.09401): a summed reward made GRPO
   fall *below* SFT (18.8% vs 39.5% with the hierarchical advantage); TritonRL: hierarchical reward
   decomposition beat every uniform reward tested. p2h's gates are already ordered (torque ->
   DFM -> interference -> physics -> BOM); compute the advantage between levels first, within
   level second.
2. **Soft, uncertainty-aware rewards.** RLVP (arXiv 2607.10474) turns tolerance thresholds into an
   expected pass probability (`exp(-L/T)` style) and beat a binary reward by 8-13 points. Our version
   (`train/soft_reward.py`) also uses *where the uncertainty really is*: catalog torques and
   dimensions are estimates, so the reward is the probability the design passes if they are off by
   about 15%. That rewards margin and robustness, not barely-passing designs (measured: recovers
   AUROC 0.77 of physics signal the hard gate discards).
3. **Harden the grader before training.** TritonRL found reward hacking inflated a published model's
   correctness from 57% to 87% once functionality checks were removed. Our anti-hacking set, each
   already partly built: penetration cap; robustness variants (half timestep, -30% friction);
   randomized object poses, masses and friction *at reward time*; a held-out object set used only
   for evaluation; a no-op detector (empty or extreme specs score below any real design);
   BOM lines verified against a source, never trusted from text; and a weekly human audit of 20
   random high-reward designs.
4. **Keep the surrogate honest.** Physics on a random 10% of samples every step, retrain the surrogate
   every N steps on the growing gate log, and stop trusting it if its online AUROC drops below 0.95.
   This is the same "always re-check" rule as the KB's cross-engine consensus evaluator.
5. **Uncorrelated checks, not more judges.** The Google self-play study measured judge errors
   correlated at phi = 0.23 within a problem, so averaging similar judges is weaker than it looks.
   Use physically different checks (B-rep vs mesh booleans; MuJoCo at two timesteps; statics vs
   simulation) whose failure modes don't overlap.
6. **Multi-turn RL on the repair loop (counterexample-guided).** Reward the final design minus a
   small cost per turn; feed back the gate report, not a scalar. This trains the skill that matters
   most in practice: reading "rod- hits servo+ at 60 deg flexion" and moving the servo.
7. **Self-play brief proposer.** A proposer model writes briefs and is rewarded when the solver's pass
   rate is near 50% *and* the rules-based p2h loop can solve the brief (proves feasibility, so the
   proposer can't win with impossible asks). Grows the curriculum without hand-written prompts.
8. **Real-world calibration of the grader.** Print the top 5 designs per round, measure 10 objects x
   10 lifts, and fit a correction to the physics score (sim-to-real of the *reward*, not the policy).
   This is the only accuracy number that can't be gamed.

## 5.4 Pretraining / mid-training: efficiency, data quality, accuracy

You still should not pretrain from scratch. The plan is **mid-training** a code model on a small,
very clean, mostly synthetic hardware corpus, then SFT and RL as above.

**Data quality (what goes in)**
- **Everything executes.** CAD code must run and produce a valid, watertight single solid; MJCF must
  load and settle; firmware must compile in a stub. Our DFM and interference checks become data
  filters, not just rewards.
- **Canonicalize, then dedupe on shape, not text.** Normalize formatting, rename parameters, convert
  units, quantize coordinates to 0.1 mm. Dedupe by a geometry hash (volume, surface area, sorted
  inertia eigenvalues, a coarse shape histogram): the KB's CAD-dataset notes flag heavy duplication
  in the DeepCAD lineage, which text dedup misses.
- **Engineering megadocs.** "Synthetic megadocs" (arXiv 2603.18534) grouped all synthetic rewrites of
  one source into one long document and inserted derivations ("latent thoughts") between its parts:
  1.64x (stitched) and 1.80x (latent thoughts) data efficiency at 32 generations, with gains still
  rising where plain rephrasing plateaued. p2h already emits the ideal megadoc per design: brief ->
  spec -> force/torque derivation -> four-bar synthesis -> each gate with numbers -> failures and
  repairs -> BOM -> assembly steps (~2,600 tokens). The derivations are true by construction.
- **Rewrite fraction can go to 100% for code.** The rewriting scaling law (arXiv 2610.31867) found
  the optimal share of synthetic rewrites rises with compute and reaches 1.0 for math and code in
  the tested range, and rewrites beat re-epoching scarce natural data at every model size. For
  hardware, natural data (open robot repos, datasheets) is scarce, so: natural data for grounding,
  synthetic megadocs and rewrites for volume, and a larger rewriter beats a smaller one.
- **Decontaminate** against P2H-Bench and Text2CAD-Bench; licence-filter (CC BY, MIT, Apache;
  research-only sources kept out of weights).

**Efficiency (tokens and FLOPs per point of accuracy)**
- Mid-train a 1.5-3B coder, not 7B, first: the RL above lifts small models furthest (RLVP's 3-14B
  post-trained models matched a frontier baseline in-distribution; PhyCAD's Qwen3-4B went from
  0.74% to 55.71% joint success).
- Corpus target 0.3-1B tokens: about 150-400k megadocs at ~2.6k tokens. Generation cost: ~10 s CPU per
  design today, ~4 s with the mesh verifier, so 400k designs ≈ 450-1,100 CPU-hours. **HPC3's one-time
  personal allocation is 1,000 core-hours (KB note), so the big run needs a lab account or cloud
  CPU [check price; likely > $25].** Start with 20k designs (~60 CPU-hours) on HPC3.
- Mid-training FLOPs: 1.5B model x 0.5B tokens ≈ 4.5e18 FLOP, about 10 A100-hours (~$21 on RunPod) or
  free on HPC3 with 30-minute checkpoints.

**Accuracy (does the model's knowledge match reality)**
- Numbers are where hardware LMs fail: keep units on every number, tokenize digits individually if
  the base model's tokenizer merges them, and include unit-conversion drills from the catalog.
- **Claim-checked SFT data**: every number in a reasoning trace is recomputed by a unit-aware checker
  before the sample enters the corpus; samples with a wrong number are fixed or dropped.
- **Ground truth from measurement**: as Rishi measures servos and prints parts, those measurements
  replace catalog estimates in the generator, so every later megadoc inherits the correction.

## 5.5 Order of work (adds milestones M10-M14; prompts in prompts/milestones.md)

| Milestone | Effect | Cost |
|---|---|---|
| M10 Mesh-boolean interference + design cache in p2h | grading ~3-5x faster for all later steps | $0, laptop |
| M11 Reward cascade + surrogate + soft rewards in `train/rewards.py`, with audits; measure the end-to-end speedup | the 5.2 product, measured | $0, HPC3 CPU |
| M12 Engineering megadoc generator + geometry-hash dedup + claim checker | the mid-training corpus | ~60 CPU-hours for 20k designs (HPC3) |
| M13 Difficulty-targeted GRPO pilot with CPPO on a 1.5B model (spec policy) | first RL result | HPC3 free GPU, or ~$10 cloud |
| M14 Self-play brief proposer + multi-turn repair RL | curriculum growth, repair skill | GPU-days; ask before any cloud run over $25 |

Sources for this section (opened today unless noted): DeciCAD arXiv 2610.21755 · PhyCAD arXiv 2611.09401
(numbers via the KB note) · RLVP arXiv 2607.10474 · TritonRL (COLM 2026, Amazon Science PDF) ·
ARRoL arXiv 2603.24840 · Online difficulty filtering, EACL 2026 (aclanthology 2026.eacl-long.30) ·
DEPO (ICLR 2026, via papernotes summary) · Sample-efficient self-training and self-play arXiv 2612.10086 ·
Synthetic megadocs arXiv 2603.18534 · Rewriting scaling laws arXiv 2610.31867 · cadrille arXiv 2505.22914
(via the KB note).
