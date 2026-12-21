"""Run the gripper prompt and turn that run's own outputs into a short video.

    python demo/make_demo.py            # writes demo/gripper_demo.mp4 and demo/gripper_demo.gif (needs ffmpeg)

Every number on screen is read from the run's files (run_log.md, checks.json, bom.csv). The log is
replayed for readability; the grasp clips are re-simulated from the finished design at real speed.
"""
import csv
import json
import math
import re
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

import numpy as np
from matplotlib import font_manager
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from p2h import agent, sim  # noqa: E402
from p2h.sizing import CATALOG  # noqa: E402

PROMPT = "a simple two-finger gripper that can lift 100 g objects up to 60 mm wide, MG90S, under $40"
W, H, FPS = 1280, 720, 20
BG, FG, DIM, OK, BAD, FIX = "#0f1318", "#e8ecf1", "#8b96a5", "#5fd38d", "#ff7b72", "#f2c14e"


def font(size, family="DejaVu Sans", weight="normal"):
    return ImageFont.truetype(font_manager.findfont(font_manager.FontProperties(family=family, weight=weight)), size)


BODY, HEAD, SMALL, MONO = font(26), font(38, weight="bold"), font(20), font(23, "DejaVu Sans Mono")


def slide(title, sub=None):
    im = Image.new("RGB", (W, H), BG)
    dr = ImageDraw.Draw(im)
    dr.text((60, 40), title, font=HEAD, fill=FG)
    if sub:
        dr.text((60, 96), sub, font=SMALL, fill=DIM)
    return im, dr


def paste(im, src, box):
    src = src if isinstance(src, Image.Image) else Image.open(src).convert("RGB")
    x, y, w, h = box
    s = min(w / src.width, h / src.height)
    src = src.resize((int(src.width * s), int(src.height * s)), Image.LANCZOS)
    im.paste(src, (x + (w - src.width) // 2, y + (h - src.height) // 2))


def hold(im, seconds):
    return [im] * int(seconds * FPS)


def reveal(title, sub, lines, per_line=1.1, end=1.6):
    """Show (text, colour) lines one after another."""
    frames = []
    for n in range(1, len(lines) + 1):
        im, dr = slide(title, sub)
        y = 150
        for text, col in lines[:n]:
            for part in textwrap.wrap(text, 82):
                dr.text((60, y), part, font=MONO, fill=col)
                y += 34
            y += 12
        frames += hold(im, per_line if n < len(lines) else per_line + end)
    return frames


def grasp_clips(run, res):
    """Real-time frames for each test object, simulated from the design this run produced."""
    clips = {}
    d, lim = res["design"], res["limit"]
    saved = sim._save_strip
    try:
        for row, obj in zip(res["suite"], sim.object_suite(d)):
            sim._save_strip = lambda frames, path, name=obj["name"]: clips.__setitem__(name, frames)
            xml = sim.gripper_mjcf(d, run / "stl", obj, flex_limit_deg=lim, approach_frac=row["approach_frac"])
            sim.run_grasp(xml, math.radians(lim), render_path=run / "unused.png")
    finally:
        sim._save_strip = saved
    return clips


def build(run, res):
    log = (run / "run_log.md").read_text()
    chk = json.loads((run / "checks.json").read_text())
    wall = re.search(r"wall time (\d+) s", log).group(1)
    frames = []

    im, dr = slide("prompt-to-hardware", "one prompt to a checked design")
    for i, part in enumerate(textwrap.wrap(f'$ python -m p2h "{PROMPT}"', 74)):
        dr.text((60, 250 + 40 * i), part, font=MONO, fill=OK)
    dr.text((60, 400), f"This run took {wall} s on a laptop. Its log is replayed below.", font=BODY, fill=DIM)
    frames += hold(im, 4)

    parts = re.split(r"## Iteration (\d+)", log.split("## Build pack")[0])
    for n, body in zip(parts[1::2], parts[2::2]):
        lines = []
        for ln in body.splitlines():
            ln = ln.strip().lstrip("- ")
            if ln.startswith("grip force"):
                m = re.search(r"grip force ([\d.]+) N.*chose (\S+) @ ([\d.]+) V.*margin ([\d.]+)", ln)
                lines.append((f"needs {m[1]} N of grip; {m[2]} at {m[3]} V gives torque margin {m[4]}", FG))
            elif ln.startswith("GATE torque FAILED"):
                bad, fix = ln.split(" Repair: ")
                lines += [(bad, BAD), ("repair: " + fix, FIX)]
            elif re.match(r"gate (torque|interference|aperture) passed", ln):
                lines.append((ln, OK))
        frames += reveal(f"Iteration {n}", "torque budget = the lower of 50% stall and rated torque", lines)

    for name, cap in (("finger_exploded", "Generated finger parts"), ("assembly_open", "Assembly, open"),
                      ("assembly_closed", f"Assembly, closed to its {res['limit']} degree limit")):
        im, _ = slide(cap, "parametric CAD, exported as STEP and STL")
        paste(im, run / "renders" / f"{name}.png", (60, 140, W - 120, H - 180))
        frames += hold(im, 2.5)

    clips = grasp_clips(run, res)
    held, shook = sum(r["pass_all"] for r in chk["suite"]), sum(r["shake_all"] for r in chk["suite"])
    total = len(chk["suite"])
    boxes = [(40 + 410 * (i % 3), 140 + 285 * (i // 3), 380, 235) for i in range(total)]
    nf = min(len(c) for c in clips.values())
    for f in range(nf):  # sim frames are 0.1 s apart
        im, dr = slide("MuJoCo grasp test: close, lift, hold, shake, release", "real speed, simulation only")
        for (name, c), box, row in zip(clips.items(), boxes, chk["suite"]):
            paste(im, Image.fromarray(c[f]), box)
            dr.text((box[0] + 34, box[1] + box[3] + 4), name.replace("_", " "), font=SMALL, fill=DIM)
        x, y = boxes[-1][0] + 410, boxes[-1][1] + 40
        dr.text((x, y), f"{held}/{total} held", font=HEAD, fill=OK)
        dr.text((x, y + 60), f"{shook}/{total} survive the shake", font=BODY, fill=BAD if shook < total else OK)
        frames += hold(im, 0.1)
    frames += hold(im, 2)

    rows = list(csv.DictReader(open(run / "bom.csv")))
    im, dr = slide("Build pack", "parts list with sources, wiring, firmware and an assembly guide")
    paste(im, run / "wiring.png", (60, 140, W - 120, 270))
    y = 430
    keys = list(rows[0])
    price = next(k for k in keys if "ext" in k.lower() or "total" in k.lower())
    for r in rows[:7]:
        dr.text((60, y), f"{r[keys[0]][:26]:<28}${float(r[price] or 0):>6.2f}", font=MONO, fill=FG)
        y += 34
    frames += hold(im, 5)

    m = re.search(r"BOM total \$([\d.]+) \(budget \$([\d.]+)\), mass ([\d.]+) g", log)
    over = float(m[1]) - float(m[2])
    need, have = res["design"].servo_v, CATALOG["power"]["PSU_5V_4A"]["v"]
    supply = [(f"Known gap: sized for {need:.0f} V, but the listed supply is {have:.0f} V", BAD)] if need > have else []
    im, dr = slide(f"Result: {res['status'].replace('_', '-')}")
    for i, (t, col) in enumerate([
        (f"${m[1]} against a ${float(m[2]):.0f} budget" + (f": ${over:.2f} over, so it does not pass" if over > 0 else ""), BAD if over > 0 else OK),
        (f"{held}/{total} objects held, {shook}/{total} survive the shake test", FG),
        (f"{m[3]} g", FG), *supply,
        ("Simulation only. Nothing has been printed or built yet.", FIX)]):
        dr.text((60, 180 + 70 * i), t, font=font(30), fill=col)
    frames += hold(im, 5)
    return frames


def encode(frames, out):
    p = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
                          "-i", "-", "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)],
                         stdin=subprocess.PIPE)
    for f in frames:
        p.stdin.write(np.asarray(f).tobytes())
    p.stdin.close()
    if p.wait():
        raise SystemExit("ffmpeg failed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as t:
        run = Path(t) / "gripper"
        res = agent.run(PROMPT, run)
        fr = build(run, res)
        out = ROOT / "demo" / "gripper_demo.mp4"
        encode(fr, out)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(out), "-vf",
                        "setpts=PTS/2,fps=8,scale=720:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=64[p];[b][p]paletteuse=dither=none",
                        str(out.with_suffix(".gif"))], check=True)
        print(f"{out}: {len(fr) / FPS:.0f} s, status {res['status']}")
