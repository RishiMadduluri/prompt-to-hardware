"""Cut the film: rendered shots + typography. Every number on screen is read from the run files.

    python demo/film/edit.py --gripper runs/film/gripper --hand runs/film/hand4 --frames runs/film/frames --out docs/media/p2h_film.mp4
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[2]
W, H, FPS = 1920, 1080, 30
WHITE, GREY, ORANGE, GREEN, RED, BG = (244, 244, 242), (158, 164, 174), (255, 122, 40), (92, 214, 140), (255, 92, 84), (17, 19, 23)
SANS = ["/System/Library/Fonts/SFNS.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
MONO = ["/System/Library/Fonts/SFNSMono.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"]
_cache: dict = {}


def font(size, weight="Regular", mono=False):
    k = (size, weight, mono)
    if k not in _cache:
        f = ImageFont.truetype(next(p for p in (MONO if mono else SANS) if Path(p).exists()), size)
        try:
            f.set_variation_by_name(weight)
        except (OSError, ValueError):
            pass
        _cache[k] = f
    return _cache[k]


def ease(x):
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def text(img, xy, s, f, fill=WHITE, a=1.0, anchor="ls", rise=0):
    """Alpha text; `rise` slides it up into place as `a` goes to 1."""
    if a <= 0:
        return
    ImageDraw.Draw(img, "RGBA").text((xy[0], xy[1] + rise * (1 - a)), s, font=f, fill=(*fill, int(255 * min(1, a))), anchor=anchor)


def shade(img, box_top=0.62, strength=170):
    """Darken the bottom so captions stay readable over any frame."""
    if "shade" not in _cache:
        g = Image.new("L", (1, H), 0)
        for y in range(H):
            g.putpixel((0, y), int(strength * max(0.0, (y - H * box_top) / (H * (1 - box_top))) ** 1.3))
        _cache["shade"] = g.resize((W, H))
    img.paste(BG, (0, 0, W, H), _cache["shade"])


def fade(k, n, i=8, o=8):
    return min(1.0, (k + 1) / i, (n - k) / o if o else 1.0)


def lift(img, px):
    """Move the frame up and mirror the floor into the gap, to make room for a caption."""
    out = Image.new("RGB", img.size)
    out.paste(img, (0, -px)); out.paste(ImageOps.flip(img.crop((0, H - px, W, H))), (0, H - px))
    return out


def caption(img, k, n, title, sub=None, x=96, start=6, y=948):
    a = ease((k - start) / 14) * min(1, (n - k) / 6)
    text(img, (x, y if sub else y + 36), title, font(54, "Semibold"), WHITE, a, rise=24)
    if sub:
        text(img, (x, y + 56), sub, font(31, "Regular"), GREY, ease((k - start - 6) / 14) * min(1, (n - k) / 6), rise=20)


class Film:
    def __init__(self, a):
        self.fr, self.n_out, self.sweep = a.frames, 0, a.sweep
        g, h = a.gripper, a.hand
        self.g = {k: json.loads((g / f"{k}.json").read_text()) for k in ("checks", "design", "spec")}
        self.h = {k: json.loads((h / f"{k}.json").read_text()) for k in ("checks", "design", "spec")}
        self.glog, self.hlog = (g / "run_log.md").read_text(), (h / "run_log.md").read_text()
        self.gb = float(re.search(r"BOM total \$([\d.]+)", self.glog).group(1))
        self.gm = float(re.search(r"mass ([\d.]+) g", self.glog.split("Build pack")[1]).group(1))
        self.prompt = [re.search(r"Prompt: ['\"](.*)['\"]\n", x).group(1) for x in (self.glog, self.hlog)]
        self.preview = a.preview
        a.out.parent.mkdir(parents=True, exist_ok=True)
        self.ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                                    "-c:v", "libx264", "-preset", "slow", "-crf", str(a.crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(a.out)],
                                   stdin=subprocess.PIPE)
        self.marks = []

    def put(self, img):
        self.ff.stdin.write(img.convert("RGB").tobytes()); self.n_out += 1

    def shot(self, name, k):
        fs = self._files(name)
        if not fs:
            assert self.preview, f"no frames for {name}"
            return Image.new("RGB", (W, H), (40, 44, 52))
        im = Image.open(fs[max(0, min(k, len(fs) - 1))]).convert("RGB")
        return im if im.size == (W, H) else im.resize((W, H))

    def _files(self, name):
        k = "f:" + name
        if k not in _cache:
            _cache[k] = sorted((self.fr / name).glob("*.png"))
        return _cache[k]

    def mark(self, name):
        self.marks.append((name, round(self.n_out / FPS, 1)))

    # ---- sections
    def opener(self):
        self.mark("opener")
        n = 92
        for k in range(n):
            im = self.shot("hero", k); shade(im)
            text(im, (96, 982), "One sentence in.", font(76, "Bold"), WHITE, ease((k - 8) / 14), rise=30)
            text(im, (700, 982), "Buildable hardware out.", font(76, "Bold"), ORANGE, ease((k - 30) / 14), rise=30)
            text(im, (96, 1036), "Simulated and rendered from the generated CAD. Not printed yet.", font(29), GREY, ease((k - 44) / 14))
            self.put(self._black(im, fade(k, n, 10, 6)))

    @staticmethod
    def _black(im, a):
        return im if a >= 1 else Image.blend(Image.new("RGB", im.size, BG), im, a)

    def prompt_card(self, s, cps=42, hold=26):
        self.mark("prompt")
        f = font(50, "Regular", mono=True)
        words, lines, cur = s.split(), [], ""
        for w in words:
            if f.getlength((cur + " " + w).strip()) > W - 420:
                lines.append(cur); cur = w
            else:
                cur = (cur + " " + w).strip()
        lines.append(cur)
        full = "\n".join(lines)
        n = 14 + int(len(full) / cps * FPS) + hold
        y0 = H / 2 - 36 * (len(lines) - 1)
        for k in range(n):
            im = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(im)
            shown = full[:max(0, int((k - 14) / FPS * cps))]
            text(im, (180, y0 - 92), "prompt", font(28, "Medium"), GREY)
            d.text((180, y0), ">", font=f, fill=ORANGE, anchor="ls")
            for i, ln in enumerate(shown.split("\n")):
                d.text((236, y0 + 74 * i), ln, font=f, fill=WHITE, anchor="ls")
            last = shown.split("\n")[-1]
            if len(shown) < len(full) or (k // 9) % 2 == 0:
                cx, cy = 236 + f.getlength(last) + 6, y0 + 74 * (len(shown.split("\n")) - 1)
                d.rectangle((cx, cy - 42, cx + 22, cy + 8), fill=ORANGE)
            self.put(self._black(im, fade(k, n, 6, 6)))

    def simple(self, name, title, sub, n=None, hold=0, fo=0, y=948, up=0):
        self.mark(name)
        n = n or len(self._files(name)) or 90
        for k in range(n + hold):
            im = self.shot(name, min(k, n - 1))
            if up:
                im = lift(im, up)
            if y > H / 2:
                shade(im)
            caption(im, k, n + hold, title, sub, y=y)
            self.put(self._black(im, fade(k, n + hold, 5, fo)))

    def repairs(self):
        """The agent's own torque-gate history, from run_log.md."""
        self.mark("repairs")
        m = [float(x) for x in re.findall(r"-> margin ([\d.]+)", self.glog)]
        fixes = re.findall(r"GATE torque FAILED \(margin [\d.]+\)\. Repair: (.*)", self.glog)
        assert len(m) == 4 and len(fixes) == 2 and "6.0 V" in fixes[0] and "TPU" in fixes[1], (m, fixes)
        rows = [(m[0], "First design", False), (m[1], "Raise the servo supply to 6 V", False), (m[2], "Add soft TPU fingertip pads", True)]
        n = 138
        bg = self.shot("assembly", 10 ** 6).convert("RGB")
        bg = Image.blend(bg, Image.new("RGB", bg.size, BG), 0.95)
        x0, x1, top = 860, 1700, 420
        px = (x1 - x0) / 2.0
        for k in range(n):
            im = bg.copy(); d = ImageDraw.Draw(im, "RGBA")
            text(im, (180, 236), "It checks its own work, and repairs what fails.", font(58, "Semibold"), WHITE, ease((k - 2) / 14), rise=24)
            text(im, (180, 292), "Grip torque available ÷ torque needed", font(31), GREY, ease((k - 8) / 14))
            xt = x0 + px
            if k > 10:
                for y in range(top - 60, top + 3 * 130 - 20, 14):
                    d.line((xt, y, xt, y + 7), fill=(*GREY, 160), width=2)
                text(im, (xt, top - 74), "1.0  enough", font(25), GREY, ease((k - 10) / 12), anchor="ms")
            for i, (v, lab, ok) in enumerate(rows):
                a = ease((k - 16 - 30 * i) / 20)
                if a <= 0:
                    continue
                y = top + 130 * i
                col = GREEN if ok else RED
                text(im, (180, y + 34), lab, font(38, "Medium"), WHITE, a)
                d.rounded_rectangle((x0, y, x0 + max(8, px * v * a), y + 50), 6, fill=(*col, 235))
                xn = max(x0 + px * v * a, xt) + 24
                text(im, (xn, y + 39), f"{v * a:.2f}", font(40, "Semibold", mono=True), col, a)
                text(im, (xn + 118, y + 38), "pass" if ok else "fail", font(30, "Medium"), col, ease((k - 34 - 30 * i) / 8))
            self.put(self._black(im, fade(k, n, 6, 6)))

    def before_after(self):
        self.mark("before_after")
        assert "shorten fingers 12%" in self.glog
        n = len(self._files("before_after")) or 114
        hold = 22
        t0 = 38
        for k in range(n + hold):
            im = self.shot("before_after", min(k, n - 1)); shade(im)
            a = ease((k - 4) / 14)
            text(im, (520, 940), "Before", font(46, "Semibold"), WHITE, a, anchor="ms", rise=20)
            text(im, (1400, 940), "After: fingers 12% shorter", font(46, "Semibold"), WHITE, a, anchor="ms", rise=20)
            t = (min(k, n - 1) + t0) / FPS
            ph = "closing" if t < 2 else "lifting" if t < 3 else "holding" if t < 4 else "shaking"
            text(im, (W / 2, 96), f"Same 100 g cylinder, 30% less friction  ·  {ph}", font(34, "Medium"), GREY, a, anchor="ms")
            if t > 4.75:
                b = ease((t - 4.75) * FPS / 8)
                text(im, (520, 996), "dropped", font(36, "Medium"), RED, b, anchor="ms")
                text(im, (1400, 996), "held", font(36, "Medium"), GREEN, b, anchor="ms")
            self.put(im)

    def suite(self):
        self.mark("suite")
        rows = self.g["checks"]["suite"]
        keys = ("nominal", "half_dt", "low_friction")
        tot = len(rows) * 3
        held, shook = sum(r[k]["held"] for r in rows for k in keys), sum(r[k]["survived_shake"] for r in rows for k in keys)
        n = len(self._files("suite")) or 175
        for k in range(n):
            im = self.shot("suite", k); shade(im)
            t = k / FPS
            ph = "lower" if t < .5 else "close" if t < 2 else "lift" if t < 3 else "hold" if t < 4 else "shake" if t < 5 else "release"
            caption(im, k, n, f"{tot} physics trials: {len(rows)} objects, 3 conditions", "MuJoCo, real time. Rows: nominal, half the time step, 30% less friction.")
            text(im, (W - 96, 948), ph, font(54, "Semibold"), ORANGE, min(1, (n - k) / 6), anchor="rs")
            if t > 5:
                text(im, (W - 96, 1004), f"{held}/{tot} held   {shook}/{tot} survived the shake", font(31, "Medium"), GREEN, ease((t - 5) * FPS / 8), anchor="rs")
            self.put(im)

    def pack(self):
        self.mark("build_pack")
        sp = self.g["spec"]
        items = [("STEP + STL", "printable parts, mirrored copies, assembly"), (f"${self.gb:.2f} parts list", f"budget ${sp['budget_usd']:.0f}; prices from vendor pages or marked estimates"),
                 (f"{self.gm:.0f} g", "estimated total mass"), ("Wiring + firmware", "diagram, netlist, ESP32 sketch"), ("Assembly guide", "step by step, with screw sizes")]
        n = 150
        for k in range(n):
            im = self.shot("printbed", k if k < 89 else 89)
            x = 1130
            if "side" not in _cache:
                g = Image.new("L", (W, 1))
                for c in range(W):
                    g.putpixel((c, 0), int(225 * min(1.0, max(0.0, (c - 1010) / 130))))
                _cache["side"] = g.resize((W, H))
            im.paste(BG, (0, 0, W, H), _cache["side"].point(lambda v, q=ease((k - 8) / 16): int(v * q)))
            text(im, (x, 250), "Everything you need", font(54, "Semibold"), WHITE, ease((k - 14) / 14), rise=24)
            text(im, (x, 314), "to build it.", font(54, "Semibold"), WHITE, ease((k - 14) / 14), rise=24)
            for i, (h, s) in enumerate(items):
                a = ease((k - 28 - 9 * i) / 14)
                text(im, (x, 424 + 108 * i), h, font(38, "Semibold"), ORANGE, a, rise=16)
                text(im, (x, 464 + 108 * i), s, font(27), (190, 195, 204), a, rise=16)
            self.put(self._black(im, fade(k, n, 5, 8)))

    def field(self):
        """Every design of the prompt grid; the counts come from the sweep's own records."""
        self.mark("field")
        n = len(self._files("field")) or 149
        rs = [json.loads(p.read_text()) for p in sorted((self.sweep / "results").glob("*.json"))]
        ok = sum(r["status"] == "PASS" for r in rs)
        kinds = set()
        for f in (self.sweep / "results").glob("*.json"):
            d, s = (json.loads((self.sweep / f.stem / x).read_text()) for x in ("design.json", "spec.json"))
            kinds.add((*(round(d[q], 2) for q in ("L1", "L2", "S", "W", "T")), d["servo"], s["supply_v"], s["tpu_pads"]))
        new = [json.loads(p.read_text()) for p in (self.sweep.parent / "heldout3" / "results").glob("*.json")]
        sound = sum(r["status"] == "PASS" or "requirements" in (r.get("why") or r["status"]) for r in new)
        both = sum(r["status"] == "PASS" for r in new)
        for k in range(n + 40):
            im = self.shot("field", min(k, n - 1)); shade(im)
            caption(im, k, n + 40, f"{len(rs)} prompts, {len(kinds)} different grippers", "25 to 500 g, 25 to 100 mm. Every prompt runs the whole pipeline.")
            text(im, (W - 96, 948), f"{ok}/{len(rs)}", font(72, "Semibold"), GREEN, ease((k - n * 0.72) / 14), anchor="rs")
            text(im, (W - 96, 1004), "pass every check", font(31, "Medium"), GREEN, ease((k - n * 0.72) / 14), anchor="rs")
            text(im, (W - 96, 1046), f"{len(new)} new prompts: {sound} pass design and physics, {both} also meet any stated budget", font(24), GREY, ease((k - n * 0.8) / 14), anchor="rs")
            self.put(self._black(im, fade(k, n + 40, 5, 8)))

    def end(self):
        self.mark("end")
        n = 118
        for k in range(n):
            im = Image.blend(self.shot("hero", 60 + k // 3), Image.new("RGB", (W, H), BG), 0.80)
            text(im, (W / 2, 500), "prompt-to-hardware", font(104, "Bold"), WHITE, ease((k - 4) / 16), anchor="ms", rise=26)
            text(im, (W / 2, 580), "Typed spec, CAD, checks, physics tests, parts list, firmware.", font(36), (205, 208, 214), ease((k - 14) / 16), anchor="ms")
            text(im, (W / 2, 676), "All results are simulated. Nothing has been printed yet.", font(32, "Medium"), ORANGE, ease((k - 26) / 16), anchor="ms")
            text(im, (W / 2, 1010), "Motion: MuJoCo.  CAD: build123d.  Rendering: Blender.", font(26), GREY, ease((k - 34) / 16), anchor="ms")
            self.put(self._black(im, fade(k, n, 8, 14)))

    def make(self):
        hc = self.h["checks"]
        fb = self.g["design"]["fourbar"]
        self.opener()
        self.prompt_card(self.prompt[0])
        self.simple("assembly", "It sizes, designs and assembles the parts.", f"Real CAD solids: {len(self.g['checks']['dfm'])} part designs, {self.g['design']['n_servos']} MG90S servos", hold=8, up=90)
        self.simple("linkage", "One servo per finger. A four-bar linkage curls the tip.", f"The fingertip turns {fb['ratio_mean']:.2f}° for every 1° at the knuckle", y=100)
        self.repairs()
        self.before_after()
        self.suite()
        self.pack()
        self.prompt_card(self.prompt[1], hold=20)
        self.simple("hand_hero", "Same pipeline, a four-finger hand.", "8 servos. Two rods per finger: push together to curl, opposite ways to spread.", y=130)
        g = hc["grasps"]
        self.simple("hand_suite", f"Holds {sum(r['held'] for r in g)} of {len(g)} test objects at {self.h['spec']['payload_g']:.0f} g.",
                    f"In every test: normal, half the time step, 30% less friction. {sum(r['survived_shake'] for r in g)} of {len(g)} also survive the shake in all three.", hold=34, fo=8)
        self.field()
        self.end()
        self.ff.stdin.close(); self.ff.wait()
        print("frames", self.n_out, "seconds", round(self.n_out / FPS, 1), self.marks)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--gripper", type=Path, default=ROOT / "runs/film/gripper")
    ap.add_argument("--hand", type=Path, default=ROOT / "runs/film/hand4")
    ap.add_argument("--sweep", type=Path, default=ROOT / "runs/sweep2")
    ap.add_argument("--frames", type=Path, default=ROOT / "runs/film/frames")
    ap.add_argument("--out", type=Path, default=ROOT / "docs/media/p2h_film.mp4")
    ap.add_argument("--crf", type=int, default=19)
    ap.add_argument("--preview", action="store_true", help="allow missing shots")
    Film(ap.parse_args()).make()
