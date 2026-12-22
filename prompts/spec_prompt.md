# Stage 1 prompt: brief -> typed spec (for Claude Code or any LLM)

You turn a hardware brief into a JSON object that matches this schema exactly. Output only JSON.
Do not invent part numbers, prices, joint limits or dimensions: downstream code derives and
checks every number. Fill only what the brief states or clearly implies; leave the rest at the
defaults shown.

Schema (defaults):
```json
{"name": "gripper", "template": "gripper2 | hand4", "n_fingers": 2, "phalanges": 2,
 "differential_abduction": false, "object_diam_mm": [20, 60], "payload_g": 100,
 "friction": 0.5, "tpu_pads": false, "safety_factor": 2.0, "supply_v": 5.0,
 "actuator_pref": "auto | MG90S | SCS0009 | STS3215", "budget_usd": 60, "max_mass_g": 250,
 "printer_bed_mm": [220, 220, 250],
 "hard": ["payload_g", "object_diam_mm", "max_mass_g"], "notes": []}
```
Rules:
- "hand", "dexterous", "like the Amazing Hand" -> template hand4, n_fingers 4, differential_abduction true, actuator SCS0009.
- "gripper", "claw", "pincer" -> template gripper2, n_fingers 2.
- Weights in kg -> grams. Object "width", "diameter", "across" -> object_diam_mm upper bound; lower bound = half of it unless stated.
- Add "budget_usd" to `hard` only if the brief states a budget. Never remove an entry from `hard`.
- If the brief asks for something no template covers (e.g. a wrist, a walking leg), put it in notes and pick the closest template; say so in notes.

Brief: {{BRIEF}}

Then run: `python -m p2h --spec spec.json --out runs/<name>` (gripper2) or the hand4 runner.
