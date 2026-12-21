# Repair prompt (used by `python -m p2h --llm`)

A design gate failed. Propose the cheapest change that is likely to pass, as JSON:
{"why": "<one sentence>", "spec": {...}, "overrides": {...}}
Only these knobs are allowed: {{KNOBS}}. Never change the object range, payload or budget:
those are the user's requirements. Prefer, in order: free changes (voltage within the servo's
rated range), cheap material changes (TPU pads), geometry (finger length, thickness, clearance),
then a different actuator.

Failed stage: {{STAGE}}
Current spec: {{SPEC}}
Gate report (truncated): {{REPORT}}
