"""Soft, uncertainty-aware rewards: replace each hard threshold with the probability that the design
passes it, given how uncertain the inputs are (RLVP-style expected pass probability; here the
uncertainty is real: servo torques and dimensions are catalog estimates).

  torque:   P(stall_true * derate >= tau_req), stall ~ N(catalog, 15%)   -> Phi((m - 1) / (0.15 m))
  walls:    P(wall >= 0.8 mm) with printer error ~ N(0, 0.1 mm)
  physics:  fraction of objects x variants held, discounted by penetration headroom

The policy then gets gradient near every threshold instead of a flat 0/1, and is pushed toward
designs that still pass if the estimates are off - robustness to unmeasured `est_fields` for free.

    python -m train.soft_reward data/gates_*.jsonl     # compares hard vs soft on recorded designs
"""
import glob, json, math, sys
import numpy as np


def phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def soft_torque(margin, rel_sigma=0.15):
    return phi((margin - 1.0) / max(1e-6, rel_sigma * margin))


def soft_wall(wall_p1_mm, min_wall=0.8, sigma=0.1):
    return phi((wall_p1_mm - min_wall) / sigma)


def soft_physics(objects, pen_cap=1.5):
    if not objects:
        return 0.0
    held = np.mean([o["held"] for o in objects])
    head = np.mean([max(0.0, min(1.0, (pen_cap - (o["pen"] or 0)) / pen_cap)) for o in objects])
    return float(held * (0.8 + 0.2 * head))


def soft_total(r):
    s = soft_torque(r["margin"])
    if "wall_min" in r:
        s *= soft_wall(r["wall_min"])
    if "g_interf" in r:
        s *= 1.0 if r["g_interf"] else 0.0
    if "objects" in r:
        s *= soft_physics(r["objects"])
    return s


if __name__ == "__main__":
    rows = [json.loads(l) for p in (sys.argv[1:] or glob.glob("data/gates_*.jsonl")) for l in open(p)]
    rows = [r for r in rows if "margin" in r]
    hard = np.array([float(r["g_torque"]) for r in rows])
    soft = np.array([soft_torque(r["margin"]) for r in rows])
    near = (np.array([r["margin"] for r in rows]) > 0.8) & (np.array([r["margin"] for r in rows]) < 1.3)
    print(f"{len(rows)} designs; {near.mean():.0%} have a torque margin within 0.8-1.3 (where a hard gate gives no gradient)")
    print(f"torque reward: hard has {len(set(hard))} distinct values, soft has {len(set(np.round(soft, 3)))}")
    ph = [r for r in rows if "g_physics" in r]
    if ph:
        from sklearn.metrics import roc_auc_score
        y = [int(r["g_physics"]) for r in ph]
        if len(set(y)) > 1:
            print(f"how well each torque reward predicts the physics outcome (AUROC): hard {roc_auc_score(y, [float(r['g_torque']) for r in ph]):.3f}, "
                  f"soft {roc_auc_score(y, [soft_torque(r['margin']) for r in ph]):.3f}")
