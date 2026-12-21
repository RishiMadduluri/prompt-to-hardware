"""Reward-cascade cost model + a learned physics surrogate, measured on real p2h gate data.

Answers two questions with numbers instead of guesses:
1. How much does ordering the gates cheapest-first save per graded sample (the cascade)?
2. Can a cheap classifier on spec/sizing features stand in for the MuJoCo gate, so physics runs
   only on samples it is unsure about? What does that save, and how many wrong rewards does it give?

    python -m train.surrogate data/gates_*.jsonl
"""
from __future__ import annotations

import glob
import json
import sys

import numpy as np

SERVOS = ["MG90S", "SCS0009", "STS3215"]


def load(paths):
    rows = []
    for p in paths:
        for line in open(p):
            r = json.loads(line)
            if "error" not in r:
                rows.append(r)
    return rows


def feats(r):
    s = r["spec"]
    return [s["payload_g"], s["friction"], float(s["tpu_pads"]), r.get("servo_v", s["supply_v"]),
            s["object_diam_mm"][0], s["object_diam_mm"][1], r["L1"], r["L2"], r["T"], r["S"],
            r["margin"], r["grip_force"], r["tau_avail"], r.get("ratio") or 0.0, r.get("limit", 0.0),
            r.get("wall_min", 0.0)] + [float(r["servo"] == k) for k in SERVOS]


def wilson_upper(k, n, z=1.96):
    """Upper end of the Wilson 95% interval: with 0 errors in 100 samples the true rate can still be ~3.7%."""
    if n == 0:
        return 1.0
    p = k / n
    return (p + z * z / (2 * n) + z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5)) / (1 + z * z / n)


def main(paths):
    rows = load(paths)
    n = len(rows)
    print(f"{n} graded samples")
    # ---- 1. cascade cost
    t = {k: np.array([r[k] for r in rows if k in r]) for k in ("t_size", "t_cad_dfm", "t_interf", "t_physics")}
    for k, v in t.items():
        print(f"  {k}: mean {v.mean():.2f} s over {len(v)} samples")
    reach = {k: np.mean([k2 in r for r in rows]) for k, k2 in (("cad", "t_cad_dfm"), ("interf", "t_interf"), ("physics", "t_physics"))}
    c = {k: t[k].mean() for k in t}
    full = sum(c.values())
    cascade = c["t_size"] + reach["cad"] * c["t_cad_dfm"] + reach["interf"] * c["t_interf"] + reach["physics"] * c["t_physics"]
    print(f"  pass to each stage: CAD {reach['cad']:.2f}, interference {reach['interf']:.2f}, physics {reach['physics']:.2f}")
    print(f"  cost per sample: every gate {full:.2f} s vs cheapest-first cascade {cascade:.2f} s ({full/cascade:.2f}x)")
    # ---- 2. surrogate for the physics gate
    P = [r for r in rows if "g_physics" in r]
    X = np.array([feats(r) for r in P])
    y = np.array([int(r["g_physics"]) for r in P])
    print(f"\nphysics-gate samples: {len(P)}, pass rate {y.mean():.2f}")
    if len(set(y)) < 2 or len(P) < 20:
        print("  not enough positive/negative samples for a surrogate yet")
        return
    from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
    from sklearn.metrics import roc_auc_score
    from sklearn.model_selection import StratifiedKFold, cross_val_predict
    k = min(5, int(min(y.sum(), len(y) - y.sum())))
    # a random forest gives smoother probabilities than boosting on a few hundred samples
    clf = RandomForestClassifier(n_estimators=400, min_samples_leaf=3, random_state=0)
    prob_rand = cross_val_predict(clf, X, y, cv=StratifiedKFold(k, shuffle=True, random_state=0), method="predict_proba")[:, 1]
    print(f"  AUROC, random {k}-fold split: {roc_auc_score(y, prob_rand):.3f}  (optimistic: near-copies of one brief land on both sides)")
    # grouped split: every variant of one brief is held out together, so the score is for briefs it has never seen
    from sklearn.model_selection import GroupKFold
    groups = np.array([r.get("brief", str(i)) for i, r in enumerate(P)])
    ng = len(set(groups))
    kg = min(5, ng)
    prob = np.zeros(len(y))
    for tr, te in GroupKFold(kg).split(X, y, groups):
        if len(set(y[tr])) < 2:
            prob[te] = y[tr].mean()
            continue
        prob[te] = clf.fit(X[tr], y[tr]).predict_proba(X[te])[:, 1]
    print(f"  AUROC, grouped by brief ({ng} briefs, {kg}-fold): {roc_auc_score(y, prob):.3f}  <- the number to quote")
    print("  policy: trust the surrogate outside [lo, hi], run MuJoCo inside (cross-validated, so these are held-out numbers)")
    best = None
    for lo in np.arange(0.0, 0.5, 0.025):
        for hi in np.arange(0.5, 1.0001, 0.025):
            trust = (prob < lo) | (prob > hi)
            wrong = (((prob > hi) & (y == 0)) | ((prob < lo) & (y == 1))).mean()
            if wrong <= 0.02 and (best is None or trust.mean() > best[2]):
                best = (lo, hi, trust.mean(), wrong)
    for lo, hi in ((0.1, 0.9), (0.05, 0.95)) + ((best[0], best[1]),) if best else ((0.1, 0.9),):
        trust = (prob < lo) | (prob > hi)
        wrong = ((prob > hi) & (y == 0)) | ((prob < lo) & (y == 1))
        nw, nt = int(wrong.sum()), int(trust.sum())
        print(f"   [{lo:.3f}, {hi:.3f}]: physics skipped on {trust.mean():.0%} of samples, wrong rewards {nw}/{len(y)} "
              f"(95% upper bound {wilson_upper(nw, len(y)):.1%}), physics cost cut {1/(1-trust.mean()+1e-9):.1f}x")
    clf.fit(X, y)
    names = ["payload", "friction", "pads", "volts", "dmin", "dmax", "L1", "L2", "T", "S", "margin", "grip_force",
             "tau_avail", "ratio", "limit", "wall_min"] + SERVOS
    top = sorted(zip(clf.feature_importances_, names), reverse=True)[:6]
    print("  most informative features:", ", ".join(f"{n} {v:.2f}" for v, n in top))


if __name__ == "__main__":
    main(sys.argv[1:] or glob.glob("data/gates_*.jsonl"))
