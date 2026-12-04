#!/usr/bin/env python3
"""
frer_extract.py -- CARAZONE 03c, task 9: FRER feature extraction for the ZonalRingTopology.

Reads the FrerProbeMerger logs (<run>.frer.csv) and writes one row per (run, zone, window)
with FRER features computed at each zone's merge switch, plus cross-zone sibling residuals.

Built to merge later with a ring version of the gPTP extractor (extract_features.py), so it
deliberately reuses that script's conventions:
  * window grid      0.25 s windows, 0.125 s stride, starts as exact multiples of the stride
  * construction     window is the OUTER loop, zone the inner one, so all zones are in scope
  * residual         sibling_residual_<f> = zone value - MEDIAN of the other zones (same window)
  * label ids        CLASS_IDS of extract_features.py, extended with "redundancy": 4
  * column prefixes  within-zone features "frer_*", residuals "sibling_residual_frer_*",
                     plus "frer_active" (1 here; a gPTP-only row gets 0 and zeros)

Only OBSERVABLE log rows (event = accepted | discarded) feed features. The ground-truth rows
(suppressed | delayed) are used for the label only -- a real switch or collector never sees them.

Features per zone and window (all computed from the zone's own merge switch):
  frer_n_short / frer_n_long        copies seen per path
  frer_seqdev_short / _long         copies seen - frames expected (window / stream period)
  frer_n_accepted                   frames delivered (first copies)
  frer_single_count / _frac         frames seen over one path only (second copy missing or
                                    later than TIMEOUT)           -> timeout / loss evidence
  frer_dup_ratio                    duplicates eliminated / frames accepted
  frer_ooo_count                    accepted sequence numbers going backwards  -> out-of-order
  frer_long_first_frac              frames whose first copy came over the long path
  frer_skew_mean / _std / _max / _min   t_long - t_short of frames seen over both paths (us)
  frer_cad_short_* / frer_cad_long_*    per-path inter-arrival mean / std / max (us); the max
                                        includes a gap still open at the window end
  frer_flag_timeout                 1 if a path was silent longer than TIMEOUT_GAP
  frer_flag_dup_ooo                 1 if any out-of-order or repeated accepted sequence number

Labels: a window is labelled "redundancy" (4) in the TARGET zone if it contains copies that the
attack suppressed or delayed; every other window is benign (0). attack_type / strength / seed
columns keep the details (suppress p=0.2, delay d=0.5us, seed = condition) for per-strength results.
frer_label (benign / suppression / delay) and target_path (short / long / none) are set on the
labelled windows only: one "redundancy" class in the main label, the FRER kind as a sub-label.

Usage:
  python3 frer_extract.py --results results_ber/ --out frer_features.csv
  python3 frer_extract.py --results results_ber/ --out frer_features.csv --window 0.25 --stride 0.125
"""
import argparse, json, re, sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent

# keep in sync with extract_features.py (the FL code reads these ids)
CLASS_IDS = {"benign": 0, "delay": 1, "drift": 2, "starvation": 3, "redundancy": 4}
ZONE_IDS = {"FL": 0, "FR": 1, "RL": 2, "RR": 3, "C": 4}

TIMEOUT = 1e-3        # s: the second copy must arrive within one stream period
TIMEOUT_GAP = 2e-3    # s: a path silent for 2 periods raises frer_flag_timeout
ATTACK_RUN_LIMIT = 7.0  # s: --sim-time-limit used for the attack sweeps (if no .sca says otherwise)

BASE = ["n_short", "n_long", "seqdev_short", "seqdev_long", "n_accepted",
        "single_count", "single_frac", "dup_ratio", "ooo_count", "long_first_frac",
        "skew_mean", "skew_std", "skew_max", "skew_min",
        "cad_short_mean", "cad_short_std", "cad_short_max",
        "cad_long_mean", "cad_long_std", "cad_long_max",
        "flag_timeout", "flag_dup_ooo"]
FEATURES = ["frer_" + f for f in BASE]
RESIDUALS = ["sibling_residual_" + f for f in FEATURES]


def window_starts(window, stride, sim_limit):
    """Same as extract_features.py: exact multiples of the stride, no float accumulation."""
    n = int(np.floor((sim_limit - window) / stride + 1e-9)) + 1
    return [round(i * stride, 9) for i in range(max(n, 0))]


def run_info(name, sca):
    """config, attack member, strength label, seed and sim-time-limit of one run."""
    config = name.split("-")[0]
    m = re.search(r"member=([A-Za-z#_]+)", name)
    p = re.search(r"p=([\d.]+)", name)
    d = re.search(r"delay=([\d.]+)", name)
    r = re.search(r"#(\d+)$", name)
    strength = f"d={float(d.group(1)):g}us" if d else (f"p={float(p.group(1)):g}" if p else "")
    limit = None
    if sca.exists():
        with open(sca) as f:
            for line in f:
                if line.startswith("config sim-time-limit "):
                    v = line.split()[-1]
                    limit = float(v.rstrip("s")) if v.endswith("s") and not v.endswith("ms") else None
                    break
                if line.startswith("scalar "):
                    break
    return dict(config=config, member=m.group(1).replace("#", "") if m else None,
                strength=strength, seed=int(r.group(1)) if r else 0, sim_limit=limit,
                attack_type="delay" if d else ("suppress" if p else ""))


def zone_series(log, members, period):
    """Per-zone arrays built once per run; windows are then cut with searchsorted."""
    role = log.member.map(members)
    obs = log[log.event.isin(["accepted", "discarded"])].assign(role=role)
    first = obs.groupby(["seq", "role"]).time.min().unstack()
    for r in ("short", "long"):
        if r not in first:
            first[r] = np.nan
    t_first = first.min(axis=1).values                     # when each frame was first seen
    both = first.dropna()
    s = {
        "frame_t": t_first,
        "single": (first["short"].isna() | first["long"].isna()
                   | ((first["long"] - first["short"]).abs() > TIMEOUT)).values,
        "long_first": (first["long"] < first["short"].fillna(np.inf)).values,
        "skew_t": both["short"].values, "skew": ((both["long"] - both["short"]) * 1e6).values,
        "acc": obs[obs.event == "accepted"].sort_values("time"),
        "dis_t": np.sort(obs[obs.event == "discarded"].time.values),
        "period": period,
    }
    order = np.argsort(s["frame_t"]);
    for k in ("frame_t", "single", "long_first"):
        s[k] = s[k][order]
    o = np.argsort(s["skew_t"]); s["skew_t"], s["skew"] = s["skew_t"][o], s["skew"][o]
    s["acc_t"] = s["acc"].time.values
    s["acc_seq"] = s["acc"].seq.values
    for r in ("short", "long"):
        t = np.sort(obs[obs.role == r].groupby("seq").time.min().values)
        s[f"{r}_t"] = t
        s[f"{r}_gap"] = np.diff(t) * 1e6 if len(t) > 1 else np.array([])
    s["truth_t"] = np.sort(log[log.event.isin(["suppressed", "delayed"])].time.values)
    return s


def cut(t, w0, w1):
    return np.searchsorted(t, w0, "left"), np.searchsorted(t, w1, "left")


def window_feats(s, w0, w1):
    f = {}
    for r in ("short", "long"):
        a, b = cut(s[f"{r}_t"], w0, w1)
        n = b - a
        f[f"n_{r}"] = n
        f[f"seqdev_{r}"] = n - (w1 - w0) / s["period"]
        g = s[f"{r}_gap"][max(a - 1, 0):max(b - 1, 0)]       # gaps ending inside the window
        last = s[f"{r}_t"][b - 1] if b > 0 and s[f"{r}_t"][b - 1] >= w0 else None
        open_gap = (w1 - last) * 1e6 if last is not None else (w1 - w0) * 1e6
        f[f"cad_{r}_mean"] = float(g.mean()) if len(g) else 0.0
        f[f"cad_{r}_std"] = float(g.std()) if len(g) else 0.0
        f[f"cad_{r}_max"] = float(max(g.max() if len(g) else 0.0, open_gap))
    a, b = cut(s["frame_t"], w0, w1)
    single = s["single"][a:b]
    f["single_count"] = int(single.sum())
    f["single_frac"] = float(single.mean()) if b > a else 0.0
    f["long_first_frac"] = float(s["long_first"][a:b].mean()) if b > a else 0.0
    a, b = cut(s["acc_t"], w0, w1)
    n_acc = b - a
    seqs = s["acc_seq"][a:b]
    f["n_accepted"] = n_acc
    da, db = cut(s["dis_t"], w0, w1)
    f["dup_ratio"] = (db - da) / n_acc if n_acc else 0.0
    f["ooo_count"] = int((np.diff(seqs) <= 0).sum()) if n_acc > 1 else 0
    a, b = cut(s["skew_t"], w0, w1)
    sk = s["skew"][a:b]
    f["skew_mean"] = float(sk.mean()) if len(sk) else 0.0
    f["skew_std"] = float(sk.std()) if len(sk) else 0.0
    f["skew_max"] = float(sk.max()) if len(sk) else 0.0
    f["skew_min"] = float(sk.min()) if len(sk) else 0.0
    f["flag_timeout"] = int(max(f["cad_short_max"], f["cad_long_max"]) > TIMEOUT_GAP * 1e6)
    f["flag_dup_ooo"] = int(f["ooo_count"] > 0)
    a, b = cut(s["truth_t"], w0, w1)
    return {"frer_" + k: v for k, v in f.items()}, b > a


def interval_s(text):
    m = re.match(r"([\d.]+)\s*(ms|us|s)", text)
    return float(m.group(1)) * {"s": 1, "ms": 1e-3, "us": 1e-6}[m.group(2)]


def build(results, window, stride, default_limit):
    meta = json.loads((HERE / "frer_streams.json").read_text())
    member_zone = {mem: z for z, m in meta.items() for mem in m["members"]}
    member_role = {mem: r for m in meta.values() for mem, r in m["members"].items()}
    rows, skipped = [], []
    logs = sorted(Path(results).glob("*.frer.csv"))
    if not logs:
        sys.exit(f"No *.frer.csv under {Path(results).resolve()}")
    for i, p in enumerate(logs, 1):
        run = p.name[:-len(".frer.csv")]
        info = run_info(run, p.with_name(run + ".sca"))
        log = pd.read_csv(p)
        log["time"] = log["time"].astype(float)
        t_last = float(log.time.max()) if len(log) else 0.0
        # a run that stopped early (crash, Ctrl+C) would otherwise look like a short benign run
        expected = info["sim_limit"] or default_limit or (ATTACK_RUN_LIMIT if info["attack_type"] else None)
        if expected and t_last < expected - 0.1:
            skipped.append(f"{run} (log ends at {t_last:.2f}s, expected {expected:g}s)")
            continue
        limit = expected or float(np.ceil(t_last))
        target = member_zone.get(info["member"]) if info["member"] else None
        if info["attack_type"] and target is None:
            sys.exit(f"Run {run}: attack run but member '{info['member']}' is not in frer_streams.json")
        series = {z: zone_series(log[log.member.isin(m["members"])], m["members"], interval_s(m["interval"]))
                  for z, m in meta.items()}
        # --- window is the OUTER loop, zone the inner one (as in extract_features.py)
        for w0 in window_starts(window, stride, limit):
            w1 = w0 + window
            per_zone, hit = {}, {}
            for z in meta:
                per_zone[z], hit[z] = window_feats(series[z], w0, w1)
            for z in meta:
                rec = {"run": run, "config": info["config"], "zone": ZONE_IDS[z], "zone_name": z,
                       "target_zone": ZONE_IDS[target] if target else -1, "window_start": w0,
                       "label": CLASS_IDS["redundancy"] if (z == target and hit[z]) else CLASS_IDS["benign"],
                       "attack_type": info["attack_type"], "strength": info["strength"],
                       "seed": info["seed"], "frer_active": 1,
                       # sub-label and attacked path (decision A2 / review point 8): only set on
                       # windows that are labelled as an attack, "benign" / "none" elsewhere
                       "frer_label": ({"suppress": "suppression", "delay": "delay"}[info["attack_type"]]
                                      if (z == target and hit[z]) else "benign"),
                       "target_path": (member_role[info["member"]] if (z == target and hit[z]) else "none")}
                rec.update(per_zone[z])
                for f in FEATURES:
                    others = [per_zone[o][f] for o in meta if o != z]
                    rec["sibling_residual_" + f] = float(per_zone[z][f] - np.median(others))
                rows.append(rec)
        if i % 20 == 0 or i == len(logs):
            print(f"  {i}/{len(logs)} runs", flush=True)
    if skipped:
        print(f"\n  SKIPPED {len(skipped)} unfinished run(s) -- re-run them for the dataset:")
        for r in skipped:
            print(f"    {r}")
    return pd.DataFrame(rows)


def sanity_checks(df):
    problems, notes = [], []
    for run, g in df.groupby("run"):
        atk = g[g.label != 0]
        if atk.zone.nunique() > 1:
            problems.append(f"run {run}: attack labels in {atk.zone.nunique()} zones (expected 1)")
        if len(atk) and set(atk.zone) != {g.target_zone.iloc[0]}:
            problems.append(f"run {run}: labelled zone != target zone")
        if g.attack_type.iloc[0] and not len(atk):
            notes.append(f"run {run}: attack run with no attacked window")
    victims = set(df.loc[df.label != 0, "zone_name"])
    if victims and victims != set(df.zone_name):
        notes.append(f"zones never attacked: {sorted(set(df.zone_name) - victims)}")
    counts = df.zone_name.value_counts()
    if counts.nunique() != 1:
        notes.append(f"uneven windows per zone: {counts.to_dict()}")
    for c in RESIDUALS:
        if float(df[c].abs().max()) == 0.0:
            notes.append(f"{c} is identically zero")
    if df[FEATURES + RESIDUALS].isna().any().any():
        problems.append("NaN in feature columns")
    return problems, notes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="results_ber", help="folder with *.frer.csv (+ .sca)")
    ap.add_argument("--out", default="frer_features.csv")
    ap.add_argument("--window", type=float, default=0.25, help="same as extract_features.py")
    ap.add_argument("--stride", type=float, default=0.125, help="same as extract_features.py")
    ap.add_argument("--sim-limit", type=float, default=None,
                    help="run length if a run has no .sca (default: 7 s for attack runs, "
                         "the log's own end for benign runs); used to detect unfinished runs")
    a = ap.parse_args()

    df = build(a.results, a.window, a.stride, a.sim_limit)
    df.to_csv(a.out, index=False)
    print(f"\nWrote {len(df)} windows x {len(FEATURES)} within-zone + {len(RESIDUALS)} residual "
          f"features -> {a.out}")
    inv = {v: k for k, v in CLASS_IDS.items()}
    print("\nClass balance:")
    for lab, n in df.label.value_counts().sort_index().items():
        print(f"  {inv[lab]:<12} {n:>7}")
    print("\nAttack windows per type / strength:")
    att = df[df.label != 0]
    for (t, st), g in att.groupby(["attack_type", "strength"]):
        print(f"  {t:<9} {st:<9} {len(g):>6}  ({g.run.nunique()} runs)")
    print("\nWindows per zone:")
    for z, g in df.groupby("zone_name"):
        print(f"  {z:<3} {len(g):>7}   ({int((g.label != 0).sum())} attack)")
    problems, notes = sanity_checks(df)
    for n in notes:
        print(f"  note: {n}")
    if problems:
        print("\nFAILED CHECKS:")
        for p in problems:
            print(f"  ! {p}")
        sys.exit(1)
    print("\nAll sanity checks passed.")


if __name__ == "__main__":
    main()
