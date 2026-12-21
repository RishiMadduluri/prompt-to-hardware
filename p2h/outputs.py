"""Stage 6: everything a person needs to build it: BOM, wiring, firmware, assembly guide."""
from __future__ import annotations

import csv
import json
import math
import subprocess
from pathlib import Path

from .sizing import CATALOG, Design, pick_supply

# Fasteners per finger (all M2; counts derived from the CAD stack in cad.py)
FASTENERS_PER_FINGER = [
    ("M2x16 socket head", 1, "PIP pin: from -Y side through both fork cheeks, threads into +Y cheek"),
    ("M2x12 socket head", 1, "MCP idler: through idler plate, threads into proximal +Y face"),
    ("M2x5 socket head", 1, "coupler ground pin G: threads into idler plate, link turns on the shank"),
    ("M2x6 socket head", 1, "coupler pin D: through link, threads into the distal knuckle ear"),
]
FASTENERS_PER_SERVO = [("M2x8 screw (often included with the servo)", 2, "servo tabs into the servo wall")]


def bom(d: Design, dfm: dict, outdir: Path, tpu_pads=False):
    s = CATALOG["servos"][d.servo]
    rows = []

    def add(item, mpn, qty, unit, source, read, note=""):
        rows.append({"item": item, "mpn": mpn, "qty": qty, "unit_usd": unit, "ext_usd": round(qty * unit, 2) if unit is not None else None,
                     "source": source or "estimate (no page read)", "read": read or "", "note": note})

    add("Servo", s["mpn"], d.n_servos, s["price_usd"], s["source"], s["read"], s.get("stock", ""))
    if s["kind"] == "pwm":
        c = CATALOG["controllers"]["XIAO_ESP32C3"]
        add("Controller", c["mpn"], 1, c["price_usd"], c["source"], c["read"], "3.3 V PWM is accepted by most hobby servos; test yours")
    else:
        c = CATALOG["controllers"]["WAVESHARE_BUS_SERVO_A"]
        add("Bus servo driver", c["mpn"], 1, c["price_usd"], c["source"], c["read"], c["note"])
    need_a = d.power["typical_grasp_a_est"]
    ps = pick_supply(d.servo_v, need_a)
    if ps:
        p = ps[1]
        add("Power supply", p["mpn"], 1, p["price_usd"], p["source"], p["read"],
            f"{p.get('stock', '')}; any regulated {d.servo_v:g} V supply >= {need_a:.1f} A works")
    else:
        add("Power supply", f"none in the catalog at {d.servo_v:g} V", 1, None, None, None, "source one before building")
    j = CATALOG["power"]["DC_JACK_5521"]
    add("DC jack", j["mpn"], 1, j["price_usd"], None, None, "price estimate")
    hw = CATALOG["hardware"]
    add("Fasteners", hw["M2_KIT"]["mpn"], 1, hw["M2_KIT"]["price_usd"], None, None, "covers all M2 screws below; price estimate")
    add("Wires", hw["DUPONT_WIRES"]["mpn"], 1, hw["DUPONT_WIRES"]["price_usd"], None, None, "price estimate")
    pla = CATALOG["materials"]["PLA"]
    grams = sum(v["printed_mass_g_est"] * v.get("count", 1) for k, v in dfm.items() if k != "pad_tpu")
    add("PLA filament (used)", pla["mpn"], round(grams, 1), round(pla["price_usd_per_kg"] / 1000, 4), pla["source"], pla["read"], "grams used, not a spool to buy")
    if tpu_pads:
        tpu = CATALOG["materials"]["TPU95A"]
        tg = dfm.get("pad_tpu", {}).get("solid_mass_g", 1.0) * d.spec["n_fingers"]
        add("TPU filament (pads, used)", tpu["mpn"], round(tg, 1), round(tpu["price_usd_per_kg"] / 1000, 4), tpu["source"], tpu["read"], "grams used")
    fast = [(n, q * d.spec["n_fingers"], why) for n, q, why in FASTENERS_PER_FINGER] + [(n, q * d.n_servos, why) for n, q, why in FASTENERS_PER_SERVO]
    total = round(sum(r["ext_usd"] or 0 for r in rows), 2)
    servo_mass = s.get("mass_g", 12) * d.n_servos
    printed = grams + (3.0 * d.spec["n_fingers"] if tpu_pads else 0)
    mass = round(printed + servo_mass + 0.6 * len(fast) * 2 + 6, 1)
    with open(outdir / "bom.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    md = ["| Item | Part | Qty | Unit $ | Total $ | Source (read) | Note |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        src = r["source"] if r["source"].startswith("http") else r["source"]
        md.append(f"| {r['item']} | {r['mpn']} | {r['qty']} | {r['unit_usd']} | {r['ext_usd']} | {src} ({r['read']}) | {r['note']} |")
    md.append(f"| **Total** | | | | **{total}** | | budget ${d.spec['budget_usd']:.0f} |")
    md.append("")
    md.append("Screws (all from the M2 kit):")
    for n, q, why in fast:
        md.append(f"- {q} x {n}: {why}")
    md.append("")
    md.append(f"Estimated mass: {mass} g ({printed:.0f} g printed, {servo_mass:.0f} g servos, rest screws and wire). Budget {d.spec['max_mass_g']:.0f} g.")
    (outdir / "bom.md").write_text("\n".join(md) + "\n")
    return {"total_usd": total, "mass_g": mass, "within_budget": total <= d.spec["budget_usd"], "within_mass": mass <= d.spec["max_mass_g"], "rows": rows, "fasteners": fast}


def wiring(d: Design, outdir: Path):
    s = CATALOG["servos"][d.servo]
    nets = []
    if s["kind"] == "pwm":
        pins = ["D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9", "D10"]
        lines = ['graph wiring {', '  rankdir=LR; node [shape=box, style="rounded,filled", fillcolor="#eef3fb", fontname="Helvetica"];',
                 f'  psu [label="{d.servo_v:g} V >= {max(2, math.ceil(d.power["typical_grasp_a_est"]))} A supply\\n(5.5x2.1 mm jack)", fillcolor="#fde8c8"];',
                 '  mcu [label="XIAO ESP32C3\\n(powered by USB-C from your computer)"];', '  pc [label="Computer\\n(USB serial 115200)"];',
                 '  pc -- mcu [label="USB-C"];']
        for i in range(d.n_servos):
            n = f"S{i}"
            lines.append(f'  {n} [label="Servo {chr(65+i)} ({d.servo})\\nbrown/black=GND red=V+ orange=signal"];')
            lines.append(f'  psu -- {n} [label="V+ (red)", color="red"];')
            lines.append(f'  psu -- {n} [label="GND", color="black"];')
            lines.append(f'  mcu -- {n} [label="{pins[i]} -> signal", color="orange"];')
            nets += [("PSU+", f"servo_{chr(65+i)}.V+"), ("PSU-", f"servo_{chr(65+i)}.GND"), (f"XIAO.{pins[i]}", f"servo_{chr(65+i)}.signal")]
        lines.append('  psu -- mcu [label="GND only (common ground), never 5 V into the XIAO while USB is plugged in", style=dashed];')
        nets.append(("PSU-", "XIAO.GND"))
        lines.append("}")
    else:
        lines = ['graph wiring {', '  rankdir=LR; node [shape=box, style="rounded,filled", fillcolor="#eef3fb", fontname="Helvetica"];',
                 f'  psu [label="{d.power["servo_v"]:.0f} V >= {max(2, math.ceil(d.power["typical_grasp_a_est"]))} A supply\\n(match servo voltage)", fillcolor="#fde8c8"];',
                 '  drv [label="Waveshare Bus Servo Adapter (A)\\njumper: USB mode"];', '  pc [label="Computer (USB-C)"];', '  pc -- drv; psu -- drv [label="DC in"];']
        prev = "drv"
        for i in range(d.n_servos):
            n = f"S{i}"
            lines.append(f'  {n} [label="{d.servo} ID {i+1}"];')
            lines.append(f'  {prev} -- {n} [label="3-pin bus (GND, V+, data)"];')
            nets.append((prev, f"servo_id{i+1}"))
            prev = n
        lines.append("}")
    dot = "\n".join(lines)
    (outdir / "wiring.dot").write_text(dot)
    try:
        subprocess.run(["dot", "-Tpng", str(outdir / "wiring.dot"), "-o", str(outdir / "wiring.png")], check=True, timeout=60)
    except Exception:
        pass
    with open(outdir / "netlist.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(["from", "to"]); w.writerows(nets)
    return {"nets": len(nets)}


def firmware(d: Design, outdir: Path, close_limit_deg: float):
    fw = outdir / "firmware"
    fw.mkdir(exist_ok=True)
    s = CATALOG["servos"][d.servo]
    lim = round(close_limit_deg, 1)
    if s["kind"] == "pwm":
        sketch = f"""// Auto-generated by p2h for design '{d.spec['name']}'. Board: Seeed XIAO ESP32C3. Library: ESP32Servo.
// Finger angle 0 = straight (open); {lim} deg = fingertips touch (limit found by the interference check).
// Both servos face +Y, finger B is mirrored, so servo B turns the opposite way.
#include <ESP32Servo.h>
const int PIN_A = D0, PIN_B = D1;
const float CLOSE_LIMIT = {lim};      // deg, do not exceed: fingers collide beyond this
const int CENTER_US = 1500;           // servo pulse with the finger straight (set during assembly)
const float US_PER_DEG = 10.0;        // ~1000 us per 100 deg for most micro servos; calibrate
Servo sA, sB;
float target = 0;
void writeFinger(float deg) {{
  deg = constrain(deg, -5.0, CLOSE_LIMIT);
  sA.writeMicroseconds(CENTER_US + (int)(deg * US_PER_DEG));
  sB.writeMicroseconds(CENTER_US - (int)(deg * US_PER_DEG));
}}
void setup() {{
  Serial.begin(115200);
  sA.setPeriodHertz(50); sB.setPeriodHertz(50);
  sA.attach(PIN_A, 500, 2500); sB.attach(PIN_B, 500, 2500);
  writeFinger(0);
  Serial.println("p2h gripper ready: o=open, c=close, p <deg>=position, z=center for assembly");
}}
void loop() {{
  if (Serial.available()) {{
    char c = Serial.read();
    if (c == 'o') target = 0;
    else if (c == 'c') target = CLOSE_LIMIT;
    else if (c == 'z') target = 0;
    else if (c == 'p') target = Serial.parseFloat();
    // ramp to avoid slamming the fingers together
    static float cur = 0;
    while (fabs(cur - target) > 0.5) {{ cur += (target > cur ? 0.5 : -0.5); writeFinger(cur); delay(5); }}
    Serial.print("angle "); Serial.println(cur);
  }}
}}
"""
        (fw / "gripper_esp32.ino").write_text(sketch)
        host = f"""# Host-side helper (pip install pyserial). Usage: python gripper_host.py /dev/ttyACM0 close
import sys, time, serial
port, cmd = sys.argv[1], sys.argv[2]
s = serial.Serial(port, 115200, timeout=2); time.sleep(2)
s.write({{'open': b'o', 'close': b'c', 'center': b'z'}}.get(cmd, f'p {{cmd}}\\n'.encode()))
print(s.readline().decode().strip())
"""
        (fw / "gripper_host.py").write_text(host)
    else:
        mix = "differential: servo_a = flex + abd, servo_b = flex - abd" if d.spec.get("differential_abduction") else "one servo per finger"
        py = f"""# Auto-generated by p2h for design '{d.spec['name']}' ({d.n_servos}x {d.servo}).
# pip install feetech-servo-sdk   (Feetech's scservo_sdk; check the package name on PyPI before installing)
# Finger angles: flex 0 = straight, {lim} = closing limit from the interference check. {mix}.
import math, sys, time
from scservo_sdk import PortHandler, PacketHandler, scscl
PORT = sys.argv[1] if len(sys.argv) > 1 else "/dev/ttyUSB0"
N_FINGERS = {d.spec['n_fingers']}
FLEX_LIMIT, ABD_LIMIT = {lim}, 15.0
CENTER, STEPS_PER_DEG = 512, 1024 / 300.0  # SCS0009: 1024 steps over ~300 deg
port = PortHandler(PORT); port.openPort(); port.setBaudRate(1000000)
servo = scscl(port)
def ids(f): return 2 * f + 1, 2 * f + 2   # servo IDs per finger
def set_finger(f, flex, abd=0.0):
    flex = max(-5.0, min(FLEX_LIMIT, flex)); abd = max(-ABD_LIMIT, min(ABD_LIMIT, abd))
    a, b = flex + abd, flex - abd
    ia, ib = ids(f)
    # the pair faces each other in the palm, so b is mirrored
    servo.WritePos(ia, int(CENTER + a * STEPS_PER_DEG), 0, 600)
    servo.WritePos(ib, int(CENTER - b * STEPS_PER_DEG), 0, 600)
def grasp(close=1.0):
    for f in range(N_FINGERS): set_finger(f, close * FLEX_LIMIT)
if __name__ == "__main__":
    cmd = sys.argv[2] if len(sys.argv) > 2 else "center"
    if cmd == "center":
        for f in range(N_FINGERS): set_finger(f, 0)
    elif cmd == "close": grasp(1.0)
    elif cmd == "open": grasp(0.0)
    time.sleep(1); port.closePort()
"""
        (fw / "hand_host.py").write_text(py)
    return {"files": sorted(p.name for p in fw.iterdir())}
