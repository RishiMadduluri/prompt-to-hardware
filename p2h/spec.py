"""Stage 1: prompt -> typed DesignSpec.

The LLM's only job at this stage is to fill this schema (see prompts/spec_prompt.md).
Everything downstream is deterministic, tested code, so a hallucinated joint limit or
part number cannot slip through: every number is re-derived or checked later.

`parse_prompt` is a rule-based fallback so the pipeline runs with no API key.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field


@dataclass
class DesignSpec:
    name: str = "gripper"
    template: str = "gripper2"          # gripper2 | hand4
    n_fingers: int = 2
    phalanges: int = 2                  # per finger, distal coupled by a 4-bar
    differential_abduction: bool = False  # AmazingHand-style 2 servos per finger
    object_diam_mm: tuple = (20.0, 60.0)  # min, max object size to grasp
    payload_g: float = 100.0            # heaviest object to lift
    friction: float = 0.5               # PLA on household objects; TPU pads -> ~0.9
    tpu_pads: bool = False
    safety_factor: float = 2.0
    supply_v: float = 5.0
    actuator_pref: str = "auto"         # auto | MG90S | SCS0009 | STS3215
    budget_usd: float = 60.0
    max_mass_g: float = 250.0           # SO-101 wrist budget from the KB
    printer_bed_mm: tuple = (220.0, 220.0, 250.0)
    actuator_locked: bool = False       # the user named the servo: repairs may not swap it
    supply_locked: bool = False         # the user named the voltage
    hard: list = field(default_factory=lambda: ["payload_g", "object_diam_mm", "budget_usd", "max_mass_g"])
    notes: list = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    @classmethod
    def from_json(cls, text: str) -> "DesignSpec":
        d = json.loads(text)
        for k in ("object_diam_mm", "printer_bed_mm"):
            if k in d:
                d[k] = tuple(d[k])
        return cls(**d)


SCHEMA_DOC = {k: type(v).__name__ for k, v in asdict(DesignSpec()).items()}

_NUM = r"(\d+(?:\.\d+)?)"


def parse_prompt(prompt: str) -> DesignSpec:
    """Deterministic fallback parser. Recognises templates and a few quantities."""
    p = prompt.lower()
    s = DesignSpec(notes=[f"parsed by rule-based fallback from: {prompt!r}"])
    if any(w in p for w in ("amazing hand", "amazinghand", "hand", "dexterous")):
        s.template, s.name, s.n_fingers = "hand4", "hand", 4
        s.differential_abduction = True
        s.actuator_pref = "SCS0009"
        s.object_diam_mm = (30.0, 70.0)
        s.payload_g = 150.0
        s.budget_usd = 200.0
        s.max_mass_g = 400.0
        s.tpu_pads = True
        s.friction = 0.9
    if "gripper" in p or "claw" in p or "pincer" in p:
        s.template, s.name, s.n_fingers, s.differential_abduction = "gripper2", "gripper", 2, False
    m = re.search(_NUM + r"\s*(?:g|grams)\b", p)
    if m:
        s.payload_g = float(m.group(1))
    m = re.search(_NUM + r"\s*kg\b", p)
    if m:
        s.payload_g = 1000 * float(m.group(1))
    m = re.search(r"(?:up to|max(?:imum)?|objects? (?:of )?)\s*" + _NUM + r"\s*mm", p)
    if m:
        hi = float(m.group(1))
        s.object_diam_mm = (min(s.object_diam_mm[0], hi / 2), hi)
    m = re.search(r"\$\s*" + _NUM, p) or re.search(_NUM + r"\s*(?:usd|dollars)", p)
    if m:
        s.budget_usd = float(m.group(1))
    else:   # nobody asked for this limit: warn about it, don't fail the design on it
        s.hard = [k for k in s.hard if k != "budget_usd"]
        s.notes.append(f"no budget given: ${s.budget_usd:.0f} is a guide, not a limit")
    m = re.search(r"(\d)\s*fingers?", p)
    if m and s.template == "hand4":
        s.n_fingers = int(m.group(1))
    for a in ("mg90s", "scs0009", "sts3215"):
        if a in p:
            s.actuator_pref = a.upper()
            s.actuator_locked = True
    if "tpu" in p or "soft pad" in p or "grippy" in p:
        s.tpu_pads, s.friction = True, 0.9
    m = re.search(_NUM + r"\s*v\b", p)
    if m:
        s.supply_v = float(m.group(1))
        s.supply_locked = True
    return s
