#!/usr/bin/env python3
"""
Task 9 - extract features for the whole batch into ONE dataset (dataset_gptp.csv).

One row = one (run, zone, 500 ms window).  Columns:
  run_id, config, seed, intensity, intensity_unit, level, zone, window, t_start,
  run_attack_type, attack_type, is_attack,  + features

LABEL SCHEME (Tasks 1-2, defined ONCE here; state it in the report)
  classes: benign, delay, drift, starvation   (multiclass)
  config  -> class:  Baseline -> benign, Gptp_Drift_* -> drift, Gptp_Delay_* -> delay,
                     Gptp_Starve_* -> starvation
  run_attack_type = class of the whole run; attack_type = class of THIS zone-window:
     the run's class if the zone is affected by the attack AND the window overlaps the
     attack interval, else 'benign'.  is_attack = (attack_type != 'benign').
  Affected zones: drift/delay victim lidarRR -> {RR};  starvation swC->swFL -> {FL, RL} (swFL subtree)
  Attack interval: [attack_start_s, attack_end_s) from sweep_levels.csv; starvation also
  counts the first 0.5 s after re-enable (clock transient).  A window is attack if it
  overlaps that interval by >= MIN_OVERLAP seconds.

FEATURES (GM-relative; NOT clock - sim time)
  offGM_*    node clock - masterClock clock, ns (mean, std, absmax, slope)
  pdelay_*   peer delay, ns (mean, std, p99, max)
  nrr_*, gmrr_*   |neighborRateRatio - 1|, |gmRateRatio - 1|, ppm (mean, std, max)
  n_clock, n_pdelay            number of clock updates / pdelay samples in the window (cadence)
  stale_clock_ms, stale_pdelay_ms   longest time since a zone node's last update, at window end
                                    (a sync outage keeps growing even in windows with zero samples)
  Windows with too few samples for a statistic are forward-filled from the previous window of the
  same run/zone (then 0), so a missing value never leaks the label; cadence features carry that signal.

Usage (from samples/fyp):
  python3 extract_features.py --jobs 4          # all runs in results/  -> dataset_gptp.csv
  python3 extract_features.py --force           # recompute per-run caches in features/
"""
import argparse, csv, glob, os, re, subprocess, sys, tempfile
import numpy as np, pandas as pd
from concurrent.futures import ProcessPoolExecutor

WINDOW, WARMUP, RUN_END = 0.5, 1.0, 10.0
MIN_OVERLAP = 0.25                         # s
POST_ATTACK = {"starvation": 0.5}          # s of transient counted as attack after the outage

CLASSES = ["benign", "delay", "drift", "starvation"]
CONFIG_PREFIX_TO_CLASS = {"Baseline": "benign", "Gptp_Drift_": "drift",
                          "Gptp_Delay_": "delay", "Gptp_Starve_": "starvation"}
AFFECTED_ZONES = {"drift": {"RR"}, "delay": {"RR"}, "starvation": {"FL", "RL"}}

ZONES = {  # copy of gen_topology.py ZONES + zone switch; masterClock excluded
 "FL": ["lidarFL","radarFL","cameraFront","cameraMirrorL","steeringECU","brakeECU","ultrasonicFront","zcFL","swFL"],
 "FR": ["lidarFR","radarFR","cameraMirrorR","powertrainECU","ultrasonicFR","headlampECU","zcFR","swFR"],
 "RL": ["lidarRL","radarRL","ultrasonicRL","zcRL","swRL"],
 "RR": ["lidarRR","radarRR","cameraRear","v2xUnit","zcRR","swRR"],
 "C":  ["infotainmentHU","instrumentCluster","cameraDriverMonitor","audioAmp","gnssReceiver",
        "centralCompute","connectivityGateway","zcC","swC"],
}
FILL_COLS = None  # set below


def class_of(config):
    for prefix, cls in CONFIG_PREFIX_TO_CLASS.items():
        if config == prefix or config.startswith(prefix):
            return cls
    raise ValueError(f"no class for config {config}")


def load_meta(path="sweep_levels.csv"):
    meta = {"Baseline": dict(attack_type="benign", intensity=0.0, unit="", start=None, end=None, level=0)}
    seen = {}
    for r in csv.DictReader(open(path)):
        at = r["attack_type"]
        assert class_of(r["config"]) == at, f"label mismatch for {r['config']}"
        seen[at] = seen.get(at, 0) + 1                      # file lists strongest -> weakest
        meta[r["config"]] = dict(attack_type=at, intensity=float(r["intensity"]), unit=r["unit"],
                                 start=float(r["attack_start_s"]), end=float(r["attack_end_s"]),
                                 level=seen[at])
    return meta


def load_vectors(vec):
    tmp = tempfile.mktemp(suffix=".csv")
    subprocess.run(["opp_scavetool", "export", "-F", "CSV-R",
                    "-f", 'module =~ "*gptp*" or module =~ "*clock*"', "-o", tmp, vec],
                   check=True, capture_output=True)
    df = pd.read_csv(tmp, low_memory=False); os.remove(tmp)
    return df[df["type"] == "vector"]


def arr(x):
    return np.array(str(x).split(), dtype=float)


def collect(df):
    clk, pdl, nrr, gmr = {}, {}, {}, {}
    for r in df.itertuples():
        if str(r.vectime) == "nan" or str(r.vecvalue) == "nan":
            continue
        mod = str(r.module); node = mod.split(".")[1]
        t, v = arr(r.vectime), arr(r.vecvalue)
        if mod.endswith(".clock") and r.name == "timeChanged:vector":
            clk[node] = (t, v)
        elif mod.endswith(".gptp"):
            if r.name == "pdelay:vector": pdl[node] = (t, v * 1e9)
            elif r.name == "neighborRateRatio:vector": nrr[node] = (t, np.abs(v - 1) * 1e6)
            elif r.name == "gmRateRatio:vector": gmr[node] = (t, np.abs(v - 1) * 1e6)
    return clk, pdl, nrr, gmr


def inwin(series, nodes, lo, hi):
    out = []
    for n in nodes:
        if n in series:
            t, v = series[n]
            m = (t >= lo) & (t < hi)
            if m.any(): out.append(v[m])
    return np.concatenate(out) if out else np.array([])


def stale_ms(series, nodes, at):
    vals = []
    for n in nodes:
        if n in series:
            t = series[n][0]
            i = np.searchsorted(t, at, side="left") - 1
            vals.append((at - (t[i] if i >= 0 else 0.0)) * 1000)
    return max(vals) if vals else np.nan


def stats3(x, p99=False):
    if len(x) == 0: return (np.nan, np.nan, np.nan)
    return (x.mean(), x.std() if len(x) > 1 else 0.0, np.percentile(x, 99) if p99 else x.max())


def safe_slope(t, v):
    """Least-squares slope; returns nan when timestamps are all identical or values non-finite.
    (np.polyfit crashes with 'SVD did not converge' when every sample in a window has the same time.)"""
    ok = np.isfinite(t) & np.isfinite(v)
    t, v = t[ok], v[ok]
    if len(t) < 3: return np.nan
    tc = t - t.mean()
    den = float((tc ** 2).sum())
    if den <= 1e-18: return np.nan
    return float((tc * v).sum() / den)


def compute_features(df, config, seed, meta):
    clk, pdl, nrr, gmr = collect(df)
    if "masterClock" not in clk:
        raise RuntimeError("no masterClock clock.timeChanged vector")
    tm, vm = clk["masterClock"]
    off = {n: (t, (v - np.interp(t, tm, vm)) * 1e9) for n, (t, v) in clk.items() if n != "masterClock"}
    clkz = {n: s for n, s in clk.items() if n != "masterClock"}
    m = meta[config]; run_cls = m["attack_type"]
    n_win = int(round((RUN_END - WARMUP) / WINDOW))
    rows = []
    for z, nodes in ZONES.items():
        for k in range(n_win):
            lo, hi = WARMUP + k * WINDOW, WARMUP + (k + 1) * WINDOW
            row = dict(run_id=f"{config}-{seed}", config=config, seed=seed, intensity=m["intensity"],
                       intensity_unit=m["unit"], level=m["level"], zone=z, window=k, t_start=lo,
                       run_attack_type=run_cls)
            # label
            attack = False
            if run_cls != "benign" and z in AFFECTED_ZONES[run_cls]:
                a0, a1 = m["start"], m["end"] + POST_ATTACK.get(run_cls, 0.0)
                attack = (min(hi, a1) - max(lo, a0)) >= MIN_OVERLAP
            row["attack_type"] = run_cls if attack else "benign"
            row["is_attack"] = int(attack)
            # features
            o = inwin(off, nodes, lo, hi)
            row.update(offGM_mean_ns=o.mean() if len(o) else np.nan,
                       offGM_std_ns=o.std() if len(o) > 1 else np.nan,
                       offGM_absmax_ns=np.abs(o).max() if len(o) else np.nan)
            slopes = []
            for n in nodes:
                if n in off:
                    t, v = off[n]; mk = (t >= lo) & (t < hi)
                    if mk.sum() >= 3:
                        sl = safe_slope(t[mk], v[mk])
                        if np.isfinite(sl): slopes.append(sl)
            row["offGM_slope_nsps"] = float(np.mean(slopes)) if slopes else np.nan
            p = inwin(pdl, nodes, lo, hi)
            pm, ps, _ = stats3(p)
            row.update(pdelay_mean_ns=pm, pdelay_std_ns=ps,
                       pdelay_p99_ns=np.percentile(p, 99) if len(p) else np.nan,
                       pdelay_max_ns=p.max() if len(p) else np.nan)
            for name, series in (("nrr", nrr), ("gmrr", gmr)):
                a, s, mx = stats3(inwin(series, nodes, lo, hi))
                row.update({f"{name}_mean_ppm": a, f"{name}_std_ppm": s, f"{name}_max_ppm": mx})
            row["n_clock"] = int(sum(((clkz[n][0] >= lo) & (clkz[n][0] < hi)).sum() for n in nodes if n in clkz))
            row["n_pdelay"] = int(sum(((pdl[n][0] >= lo) & (pdl[n][0] < hi)).sum() for n in nodes if n in pdl))
            row["stale_clock_ms"] = stale_ms(clkz, nodes, hi)
            row["stale_pdelay_ms"] = stale_ms(pdl, nodes, hi)
            rows.append(row)
    out = pd.DataFrame(rows)
    fill = [c for c in out.columns if c.startswith(("offGM_", "pdelay_", "nrr_", "gmrr_"))]
    out[fill] = out.groupby("zone")[fill].ffill().fillna(0.0)          # no NaN, no label leak
    for c in ("stale_clock_ms", "stale_pdelay_ms"):
        out[c] = out[c].fillna(out[c].max() if out[c].notna().any() else 0.0)
    return out


def process(args):
    vec, meta, force = args
    m = re.search(r"([^/]+)-#(\d+)\.vec$", vec)
    config, seed = m.group(1), int(m.group(2))
    cache = f"features/{config}-{seed}.csv"
    if os.path.exists(cache) and not force:
        return cache
    compute_features(load_vectors(vec), config, seed, meta).to_csv(cache, index=False)
    return cache


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--out", default="dataset_gptp.csv")
    a = ap.parse_args()
    os.makedirs("features", exist_ok=True)
    meta = load_meta()
    vecs, missing = [], []
    for c in meta:
        for s in range(a.seeds):
            f = f"results/{c}-#{s}.vec"
            (vecs if os.path.exists(f) else missing).append(f)
    if missing:
        print(f"WARNING: {len(missing)} expected .vec files missing, e.g. {missing[:3]}")
    print(f"extracting {len(vecs)} runs with {a.jobs} jobs ...")
    with ProcessPoolExecutor(max_workers=a.jobs) as ex:
        caches = list(ex.map(process, [(v, meta, a.force) for v in vecs]))
    ds = pd.concat([pd.read_csv(c) for c in caches], ignore_index=True)
    ds.to_csv(a.out, index=False)

    # ---- report / validation
    feats = [c for c in ds.columns if c not in
             ("run_id", "config", "seed", "intensity", "intensity_unit", "level", "zone", "window",
              "t_start", "run_attack_type", "attack_type", "is_attack")]
    print(f"\nwrote {a.out}: {len(ds)} rows, {ds.run_id.nunique()} runs, {len(feats)} features")
    exp = len(vecs) * len(ZONES) * int(round((RUN_END - WARMUP) / WINDOW))
    print(f"expected rows {exp} -> {'OK' if len(ds) == exp else 'MISMATCH'};  NaN cells: {int(ds[feats].isna().sum().sum())}")
    print("\nrows per attack_type (window-level label):")
    print(ds.attack_type.value_counts().to_string())
    print("\nattack windows per zone and run type:")
    print(pd.crosstab(ds.zone, [ds.run_attack_type, ds.is_attack]).to_string())