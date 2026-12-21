"""Stage 2: mechanism synthesis and actuator sizing (deterministic engineering math).

- finger dimensions from the object range
- coupling four-bar synthesis (grid search with kinematic constraints)
- grasp force -> joint torque -> cheapest servo that meets it (with derating)
- power budget
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .spec import DesignSpec

CATALOG = json.loads((Path(__file__).parent / "catalog.json").read_text())
G = 9.81
KGCM = 0.0980665  # N*m per kg*cm


@dataclass
class FourBar:
    G: tuple        # ground pivot (x, z) in MCP frame, mm (x = palmar)
    D: tuple        # coupler pivot (x, z) in distal local frame, mm
    Lc: float       # link length, mm
    ratio_mean: float
    min_transmission_deg: float
    min_clear_mcp_mm: float
    table: list     # [(theta1_deg, theta2_deg)]
    polycoef: list  # theta2 = sum c_i theta1^i (radians), for the MJCF equality


@dataclass
class Design:
    spec: dict
    L1: float
    L2: float
    W: float
    T: float
    S: float               # MCP spacing (gripper) or finger pitch (hand)
    flex_max_deg: float
    tongue_w: float
    clearance: float
    pin_d: float = 2.0     # M2 screws used as pins
    servo: str = ""
    servo_v: float = 5.0
    servo_stall_nm: float = 0.0
    servo_cont_nm: float = 0.0
    n_servos: int = 0
    tau_req_nm: float = 0.0
    tau_avail_nm: float = 0.0
    torque_margin: float = 0.0
    grip_force_req_n: float = 0.0
    fourbar: FourBar | None = None
    power: dict = field(default_factory=dict)
    log: list = field(default_factory=list)

    def to_json(self):
        d = asdict(self)
        return json.dumps(d, indent=2, default=float)


# ---------------------------------------------------------------- kinematics
def _rot(phi, v):
    """Rotate local (x, z) by phi about +Y (positive = toward palmar +x)."""
    c, s = math.cos(phi), math.sin(phi)
    return np.array([v[0] * c + v[1] * s, -v[0] * s + v[1] * c])


def solve_fourbar(L1, Gp, Dl, Lc, th1):
    """Return theta2 (relative distal angle, rad) for proximal angle th1, branch near 0."""
    P = _rot(th1, (0.0, L1))
    Q = P - np.asarray(Gp)
    d = np.asarray(Dl)
    A = Q[0] * d[0] + Q[1] * d[1]
    B = Q[0] * d[1] - Q[1] * d[0]
    K = (Lc ** 2 - Q @ Q - d @ d) / 2
    Rm = math.hypot(A, B)
    if Rm < 1e-9 or abs(K / Rm) > 1:
        return None
    base, delta = math.atan2(B, A), math.acos(K / Rm)
    cands = [base + delta - th1, base - delta - th1]
    cands = [(c + math.pi) % (2 * math.pi) - math.pi for c in cands]
    return min(cands, key=abs) if th1 == 0 else cands


def _seg_point_dist(p, a, b):
    ab = b - a
    t = np.clip((p - a) @ ab / (ab @ ab), 0, 1)
    return float(np.linalg.norm(p - (a + t * ab)))


def synthesize_fourbar(L1, L2, T, flex_max_deg, target_ratio=0.9, mcp_keepout=4.6):
    """Grid search for a crossed/open four-bar coupling the distal to the proximal."""
    best, best_cost = None, 1e9
    th = np.radians(np.linspace(0, flex_max_deg, 31))
    # D sits on a dorsal "knuckle ear" of the distal at PIP level (outside the
    # proximal's fork), so the output link is ~perpendicular to the coupler link.
    for dx in (-(T / 2 + 3.9), -(T / 2 + 4.9)):  # ear radius 3 + clearance outside the proximal
        for dz in (-2.0, 0.0, 2.0):
            for gx in np.linspace(-22, 22, 23):
                for gz in np.linspace(-26, 0.35 * L1, 17):
                    Gp = np.array([gx, gz])
                    if np.linalg.norm(Gp) < mcp_keepout + 2:
                        continue
                    D0 = _rot(0, (0, L1)) + _rot(0, (dx, dz))
                    Lc = float(np.linalg.norm(D0 - Gp))
                    if Lc < 10:
                        continue
                    prev, rows, ok = 0.0, [], True
                    min_mu, min_clear = 180.0, 1e9
                    for t1 in th:
                        sol = solve_fourbar(L1, Gp, (dx, dz), Lc, t1)
                        if sol is None:
                            ok = False
                            break
                        t2 = sol if not isinstance(sol, list) else min(sol, key=lambda c: abs(c - prev))
                        if abs(t2 - prev) > math.radians(25):
                            ok = False
                            break
                        prev = t2
                        P = _rot(t1, (0, L1))
                        Dw = P + _rot(t1 + t2, (dx, dz))
                        link = Dw - Gp
                        out = Dw - P
                        cosmu = abs(link @ out) / (np.linalg.norm(link) * np.linalg.norm(out))
                        mu = math.degrees(math.acos(min(1.0, cosmu)))
                        min_mu = min(min_mu, mu)
                        min_clear = min(min_clear, _seg_point_dist(np.zeros(2), Gp, Dw))
                        rows.append((math.degrees(t1), math.degrees(t2)))
                    if not ok or min_mu < 25 or min_clear < mcp_keepout:
                        continue
                    r = np.array([b / a for a, b in rows[1:]])
                    t2max = rows[-1][1]
                    if t2max < 35 or t2max > 105:
                        continue
                    t2s = np.array([b for _, b in rows])
                    backslide = float(np.max(np.maximum.accumulate(t2s) - t2s))  # deg lost after peak
                    cost = (abs(r.mean() - target_ratio) + 0.3 * r.std() + 0.01 * max(0, 45 - min_mu)
                            + 0.05 * backslide)
                    if cost < best_cost:
                        best_cost = cost
                        x = np.radians([a for a, _ in rows])
                        y = np.radians([b for _, b in rows])
                        c = np.polyfit(x, y, 3)[::-1]
                        best = FourBar(G=(float(gx), float(gz)), D=(float(dx), float(dz)), Lc=Lc,
                                       ratio_mean=float(r.mean()), min_transmission_deg=float(min_mu),
                                       min_clear_mcp_mm=float(min_clear), table=rows,
                                       polycoef=[float(v) for v in c] + [0.0])
    return best


# ---------------------------------------------------------------- actuators
def servo_torque(name, volts):
    s = CATALOG["servos"][name]
    pts = sorted((float(v), t) for v, t in s["stall_kgcm"].items())
    v = min(max(volts, s["volt_range"][0]), s["volt_range"][1])
    if len(pts) == 1:
        t = pts[0][1] * v / pts[0][0]
    else:
        t = float(np.interp(v, [p[0] for p in pts], [p[1] for p in pts], left=None, right=None))
        if v < pts[0][0]:
            t = pts[0][1] * v / pts[0][0]
    return t * KGCM, v


def usable_torque(name, volts, derate=0.5):
    """Continuous torque we let the design rely on: min(derate x stall, vendor rated torque)."""
    stall, v = servo_torque(name, volts)
    rated = CATALOG["servos"][name].get("rated_kgcm")
    return min(stall * derate, rated * KGCM) if rated else stall * derate


def pick_supply(volts, amps):
    """Cheapest catalog supply at the design voltage (+/-0.1 V) that carries `amps`. (key, entry) or None."""
    ok = [(k, p) for k, p in CATALOG["power"].items() if "v" in p and abs(p["v"] - volts) <= 0.1 and p["a"] >= amps]
    return min(ok, key=lambda kp: kp[1]["price_usd"]) if ok else None


def select_actuator(spec: DesignSpec, tau_req, servos_per_flex=1, derate=0.5, exclude=()):
    names = [spec.actuator_pref] if spec.actuator_pref != "auto" else list(CATALOG["servos"])
    names = [n for n in names if n not in exclude]
    if exclude:  # "next stronger": only servos stronger than every excluded one
        floor = max(servo_torque(e, spec.supply_v)[0] for e in exclude)
        names = [n for n in names if servo_torque(n, spec.supply_v)[0] > floor]
    opts = []
    for n in names:
        stall, v = servo_torque(n, spec.supply_v)
        avail = usable_torque(n, spec.supply_v, derate) * servos_per_flex
        opts.append((avail >= tau_req, CATALOG["servos"][n]["price_usd"], n, stall, avail, v))
    opts.sort(key=lambda o: (not o[0], o[1]))
    return opts


# ---------------------------------------------------------------- top level
def size_design(spec: DesignSpec, overrides: dict | None = None) -> Design:
    o = overrides or {}
    dmin, dmax = spec.object_diam_mm
    W, T = o.get("W", 16.0), o.get("T", 12.0)
    if spec.template == "gripper2":
        L1 = o.get("L1", float(np.clip(0.45 * dmax + 18, 30, 60)))
        L2 = o.get("L2", round(0.75 * L1, 1))
        S = o.get("S", dmax + T + 12)
    else:
        L1 = o.get("L1", float(np.clip(0.4 * dmax + 16, 30, 55)))
        L2 = o.get("L2", round(0.8 * L1, 1))
        S = o.get("S", W + 4.0)  # finger pitch in the palm
    d = Design(spec=json.loads(spec.to_json()), L1=L1, L2=L2, W=W, T=T, S=S,
               flex_max_deg=o.get("flex_max_deg", 90.0), tongue_w=o.get("tongue_w", W - 7.0),
               clearance=o.get("clearance", 0.3))

    # grasp force: opposed friction grasp lifting payload with safety factor
    m = spec.payload_g / 1000
    N = spec.safety_factor * m * G / (2 * spec.friction)
    arm = (L1 + 0.5 * L2) / 1000
    d.grip_force_req_n = N
    d.tau_req_nm = N * arm
    per_flex = 2 if spec.differential_abduction else 1
    opts = select_actuator(spec, d.tau_req_nm, per_flex, exclude=o.get("exclude_servos", ()))
    if not opts:  # nothing stronger left: keep the strongest and let the gates say so
        opts = sorted(select_actuator(spec, d.tau_req_nm, per_flex), key=lambda q: -q[3])
    ok, price, name, stall, avail, v = opts[0]
    d.servo, d.servo_v, d.servo_stall_nm = name, v, stall
    d.servo_cont_nm = usable_torque(name, spec.supply_v)
    d.tau_avail_nm = avail
    d.torque_margin = avail / d.tau_req_nm
    d.log.append(f"grip force {N:.2f} N per side at arm {arm*1000:.0f} mm -> {d.tau_req_nm:.3f} N*m; "
                 f"chose {name} @ {v:.1f} V: stall {stall:.3f} N*m, usable {avail:.3f} N*m "
                 f"(x{per_flex} servos per flexion; usable = min(50% stall, rated)) -> margin {d.torque_margin:.2f}")
    if not ok:
        d.log.append("WARNING: no catalog servo meets the torque at this voltage")

    d.n_servos = spec.n_fingers * per_flex
    d.fourbar = synthesize_fourbar(L1, L2, T, d.flex_max_deg)
    fb = d.fourbar
    if fb:
        d.log.append(f"four-bar: G={fb.G} D={fb.D} Lc={fb.Lc:.1f} mm, distal/proximal ratio {fb.ratio_mean:.2f}, "
                     f"min transmission angle {fb.min_transmission_deg:.0f} deg, link clears MCP pin by {fb.min_clear_mcp_mm:.1f} mm")
    else:
        d.log.append("four-bar synthesis found no feasible linkage")

    s = CATALOG["servos"][name]
    i_stall = s["stall_current_a_est"]
    peak = d.n_servos * i_stall
    typical = d.n_servos * i_stall * 0.35
    d.power = {"servo_v": v, "stall_current_each_a_est": i_stall, "all_stalled_a": round(peak, 2),
               "typical_grasp_a_est": round(typical, 2),
               "supply_recommended": f"{v:g} V {max(2, math.ceil(peak))} A",
               "note": "stall currents are estimates (not on the vendor pages read); measure one servo on a bench supply"}
    return d
