#!/usr/bin/env python3
"""
extract_features_v2.py — 0.25s overlapping windows (step 0.125s)

Updated from Task 9's extract_features.py for alignment with FRER teammate's
windowing and to increase dataset density (~28k rows from 80 runs).

Changes from v1 (0.5s non-overlapping):
  - WINDOW  0.5  -> 0.25 s
  - STEP    0.5  -> 0.125 s  (50% overlap)
  - MIN_OVERLAP  0.25 -> 0.125 s  (half the window, same ratio)
  - results dir default  results/ -> results2/
  - cache dir  features/ -> features_v2/
  - sweep metadata embedded (no sweep_levels.csv dependency)

One row = one (run, zone, 250 ms window).  Columns:
  run_id, config, seed, intensity, intensity_unit, level, zone, window, t_start,
  run_attack_type, attack_type, is_attack,  + 18 features

4 Dec 2026: stale_clock_ms and stale_pdelay_ms = largest update gap inside the window,
window edges included (max over the zone's nodes), in ms. Before, they were the time since the
last sample at the window end, which depended on the message phase relative to the window grid
(D-5). Extraction-only change: no re-simulation needed. Residuals stay zone - MEAN of the other
zones (D-2: kept for comparability with Iteration 03; median is tested in the evaluation only).

Usage (from your GPTP folder, after `source setenv`):
  python3 extract_features_v2.py --jobs 4
  python3 extract_features_v2.py --force        # recompute per-run caches
"""
import argparse, glob, os, re, subprocess, sys, tempfile
import numpy as np, pandas as pd
from concurrent.futures import ProcessPoolExecutor

# ---- windowing parameters (the main change from v1) ----
WINDOW   = 0.25          # s  (was 0.5)
STEP     = 0.125         # s  (was same as WINDOW, i.e. non-overlapping)
WARMUP   = 1.0           # s  (unchanged — skip first second of sim)
RUN_END  = 10.0          # s
MIN_OVERLAP = 0.125      # s  (half the window; same ratio as v1's 0.25/0.5)
POST_ATTACK = {"starvation": 0.5}   # s of transient after outage re-enable

CLASSES = ["benign", "delay", "drift", "starvation"]
CONFIG_PREFIX_TO_CLASS = {
    "Baseline": "benign",
    "Gptp_Drift_": "drift",
    "Gptp_Delay_": "delay",
    "Gptp_Starve_": "starvation",
}
AFFECTED_ZONES = {"drift": {"RR"}, "delay": {"RR"}, "starvation": {"FL", "RL"}}

ZONES = {
    "FL": ["lidarFL","radarFL","cameraFront","cameraMirrorL","steeringECU",
           "brakeECU","ultrasonicFront","zcFL","swFL"],
    "FR": ["lidarFR","radarFR","cameraMirrorR","powertrainECU","ultrasonicFR",
           "headlampECU","zcFR","swFR"],
    "RL": ["lidarRL","radarRL","ultrasonicRL","zcRL","swRL"],
    "RR": ["lidarRR","radarRR","cameraRear","v2xUnit","zcRR","swRR"],
    "C":  ["infotainmentHU","instrumentCluster","cameraDriverMonitor","audioAmp",
           "gnssReceiver","centralCompute","connectivityGateway","zcC","swC"],
}

# ---- embedded sweep metadata (from gen_sweeps.py) ----
# Removes the dependency on sweep_levels.csv existing on disk.
DRIFT_PPM   = [2000, 1000, 500, 200, 100]
DELAY_NS    = [20000, 5000, 1000, 500, 200]
STARVE_MS   = [4000, 2000, 1000, 500, 250]
DELAY_START = 5.0
STARVE_START = 5.0625

def _build_meta():
    meta = {"Baseline": dict(attack_type="benign", intensity=0.0, unit="",
                              start=None, end=None, level=0)}
    for i, ppm in enumerate(DRIFT_PPM, 1):
        meta[f"Gptp_Drift_{ppm}"] = dict(
            attack_type="drift", intensity=float(ppm), unit="ppm",
            start=0.0, end=RUN_END, level=i)
    for i, ns in enumerate(DELAY_NS, 1):
        meta[f"Gptp_Delay_{ns}ns"] = dict(
            attack_type="delay", intensity=float(ns), unit="ns",
            start=DELAY_START, end=RUN_END, level=i)
    for i, ms in enumerate(STARVE_MS, 1):
        meta[f"Gptp_Starve_{ms}ms"] = dict(
            attack_type="starvation", intensity=float(ms), unit="ms_outage",
            start=STARVE_START, end=STARVE_START + ms / 1000, level=i)
    return meta

SWEEP_META = _build_meta()


def class_of(config):
    for prefix, cls in CONFIG_PREFIX_TO_CLASS.items():
        if config == prefix or config.startswith(prefix):
            return cls
    raise ValueError(f"no class for config {config}")


# ---- vector loading ----
def load_vectors(vec):
    tmp = tempfile.mktemp(suffix=".csv")
    subprocess.run(
        ["opp_scavetool", "export", "-F", "CSV-R",
         "-f", 'module =~ "*gptp*" or module =~ "*clock*"',
         "-o", tmp, vec],
        check=True, capture_output=True)
    df = pd.read_csv(tmp, low_memory=False)
    os.remove(tmp)
    return df[df["type"] == "vector"]


def arr(x):
    return np.array(str(x).split(), dtype=float)


def collect(df):
    clk, pdl, nrr, gmr = {}, {}, {}, {}
    for r in df.itertuples():
        if str(r.vectime) == "nan" or str(r.vecvalue) == "nan":
            continue
        mod = str(r.module)
        node = mod.split(".")[1]
        t, v = arr(r.vectime), arr(r.vecvalue)
        if mod.endswith(".clock") and r.name == "timeChanged:vector":
            clk[node] = (t, v)
        elif mod.endswith(".gptp"):
            if r.name == "pdelay:vector":
                pdl[node] = (t, v * 1e9)
            elif r.name == "neighborRateRatio:vector":
                nrr[node] = (t, np.abs(v - 1) * 1e6)
            elif r.name == "gmRateRatio:vector":
                gmr[node] = (t, np.abs(v - 1) * 1e6)
    return clk, pdl, nrr, gmr


def inwin(series, nodes, lo, hi):
    out = []
    for n in nodes:
        if n in series:
            t, v = series[n]
            m = (t >= lo) & (t < hi)
            if m.any():
                out.append(v[m])
    return np.concatenate(out) if out else np.array([])


def stale_ms(series, nodes, at):
    vals = []
    for n in nodes:
        if n in series:
            t = series[n][0]
            i = np.searchsorted(t, at, side="left") - 1
            vals.append((at - (t[i] if i >= 0 else 0.0)) * 1000)
    return max(vals) if vals else np.nan


def max_gap_ms(series, nodes, lo, hi):
    """Largest interval inside [lo, hi) without a sample, per node, max over nodes (ms).

    The window edges count as boundaries, so a node with no sample in the window gives the
    full window length. Unlike stale_ms (time since the last sample at the window end), this
    does not depend on where the Sync phase falls relative to the window grid.
    """
    vals = []
    for n in nodes:
        if n in series:
            t = series[n][0]
            tw = t[(t >= lo) & (t < hi)]
            edges = np.concatenate(([lo], tw, [hi]))
            vals.append(float(np.diff(edges).max()) * 1000)
    return max(vals) if vals else np.nan


def stats3(x, p99=False):
    if len(x) == 0:
        return (np.nan, np.nan, np.nan)
    return (x.mean(),
            x.std() if len(x) > 1 else 0.0,
            np.percentile(x, 99) if p99 else x.max())


def safe_slope(t, v):
    ok = np.isfinite(t) & np.isfinite(v)
    t, v = t[ok], v[ok]
    if len(t) < 3:
        return np.nan
    tc = t - t.mean()
    den = float((tc ** 2).sum())
    if den <= 1e-18:
        return np.nan
    return float((tc * v).sum() / den)


# ---- per-run feature extraction ----
def compute_features(df, config, seed, meta):
    clk, pdl, nrr, gmr = collect(df)
    if "masterClock" not in clk:
        raise RuntimeError("no masterClock clock.timeChanged vector")

    # GM-relative offset: node_clock - masterClock_clock (interpolated), in ns
    tm, vm = clk["masterClock"]
    off = {n: (t, (v - np.interp(t, tm, vm)) * 1e9)
           for n, (t, v) in clk.items() if n != "masterClock"}
    clkz = {n: s for n, s in clk.items() if n != "masterClock"}

    m = meta[config]
    run_cls = m["attack_type"]

    # --- overlapping windows: start at WARMUP, step by STEP, each WINDOW wide ---
    n_win = int((RUN_END - WARMUP - WINDOW) / STEP) + 1
    rows = []

    for z, nodes in ZONES.items():
        for k in range(n_win):
            lo = WARMUP + k * STEP
            hi = lo + WINDOW

            row = dict(
                run_id=f"{config}-{seed}", config=config, seed=seed,
                intensity=m["intensity"], intensity_unit=m["unit"],
                level=m["level"], zone=z, window=k, t_start=round(lo, 6),
                run_attack_type=run_cls)

            # label: attack if zone is affected AND window overlaps attack interval
            attack = False
            if run_cls != "benign" and z in AFFECTED_ZONES[run_cls]:
                a0 = m["start"]
                a1 = m["end"] + POST_ATTACK.get(run_cls, 0.0)
                attack = (min(hi, a1) - max(lo, a0)) >= MIN_OVERLAP
            row["attack_type"] = run_cls if attack else "benign"
            row["is_attack"] = int(attack)

            # ---- features ----
            o = inwin(off, nodes, lo, hi)
            row.update(
                offGM_mean_ns   = o.mean() if len(o) else np.nan,
                offGM_std_ns    = o.std()  if len(o) > 1 else np.nan,
                offGM_absmax_ns = np.abs(o).max() if len(o) else np.nan)

            slopes = []
            for n in nodes:
                if n in off:
                    t, v = off[n]
                    mk = (t >= lo) & (t < hi)
                    if mk.sum() >= 3:
                        sl = safe_slope(t[mk], v[mk])
                        if np.isfinite(sl):
                            slopes.append(sl)
            row["offGM_slope_nsps"] = float(np.mean(slopes)) if slopes else np.nan

            p = inwin(pdl, nodes, lo, hi)
            pm, ps, _ = stats3(p)
            row.update(
                pdelay_mean_ns = pm,
                pdelay_std_ns  = ps,
                pdelay_p99_ns  = np.percentile(p, 99) if len(p) else np.nan,
                pdelay_max_ns  = p.max() if len(p) else np.nan)

            for name, series in (("nrr", nrr), ("gmrr", gmr)):
                a, s, mx = stats3(inwin(series, nodes, lo, hi))
                row.update({f"{name}_mean_ppm": a,
                            f"{name}_std_ppm": s,
                            f"{name}_max_ppm": mx})

            row["n_clock"] = int(sum(
                ((clkz[n][0] >= lo) & (clkz[n][0] < hi)).sum()
                for n in nodes if n in clkz))
            row["n_pdelay"] = int(sum(
                ((pdl[n][0] >= lo) & (pdl[n][0] < hi)).sum()
                for n in nodes if n in pdl))
            # stale_*_ms: largest update gap inside the window (was: time since the last update
            # at the window end, which depended on the message phase)
            row["stale_clock_ms"]  = max_gap_ms(clkz, nodes, lo, hi)
            row["stale_pdelay_ms"] = max_gap_ms(pdl, nodes, lo, hi)   # D-5

            rows.append(row)

    out = pd.DataFrame(rows)
    # forward-fill NaN from empty windows within each zone (no label leak)
    fill = [c for c in out.columns
            if c.startswith(("offGM_", "pdelay_", "nrr_", "gmrr_"))]
    out[fill] = out.groupby("zone")[fill].ffill().fillna(0.0)
    for c in ("stale_clock_ms", "stale_pdelay_ms"):
        out[c] = out[c].fillna(out[c].max() if out[c].notna().any() else 0.0)
    return out


def process(args):
    vec, meta, force, cache_dir = args
    m = re.search(r"([^/]+)-#(\d+)\.vec$", vec)
    config, seed = m.group(1), int(m.group(2))
    cache = os.path.join(cache_dir, f"{config}-{seed}.csv")
    if os.path.exists(cache) and not force:
        return cache
    compute_features(load_vectors(vec), config, seed, meta).to_csv(cache, index=False)
    return cache


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="results2",
                    help="directory containing .vec files (default: results2)")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--force", action="store_true",
                    help="recompute per-run caches even if they exist")
    ap.add_argument("--out", default="dataset_gptp_v2.csv")
    a = ap.parse_args()

    cache_dir = "features_v2"
    os.makedirs(cache_dir, exist_ok=True)

    meta = SWEEP_META
    vecs, missing = [], []
    for c in meta:
        for s in range(a.seeds):
            f = os.path.join(a.results, f"{c}-#{s}.vec")
            (vecs if os.path.exists(f) else missing).append(f)

    if missing:
        print(f"WARNING: {len(missing)} expected .vec files missing, e.g. {missing[:3]}")
    if not vecs:
        print("ERROR: no .vec files found. Check --results path.", file=sys.stderr)
        sys.exit(1)

    print(f"extracting {len(vecs)} runs with {a.jobs} jobs ...")
    print(f"  WINDOW={WINDOW}s  STEP={STEP}s  MIN_OVERLAP={MIN_OVERLAP}s")
    n_win = int((RUN_END - WARMUP - WINDOW) / STEP) + 1
    print(f"  windows per zone per run: {n_win}")
    print(f"  expected total rows: {len(vecs)} x {len(ZONES)} x {n_win} = "
          f"{len(vecs) * len(ZONES) * n_win}")

    with ProcessPoolExecutor(max_workers=a.jobs) as ex:
        caches = list(ex.map(process,
                             [(v, meta, a.force, cache_dir) for v in vecs]))

    ds = pd.concat([pd.read_csv(c) for c in caches], ignore_index=True)
    ds.to_csv(a.out, index=False)

    # ---- validation report ----
    feats = [c for c in ds.columns if c not in
             ("run_id", "config", "seed", "intensity", "intensity_unit",
              "level", "zone", "window", "t_start", "run_attack_type",
              "attack_type", "is_attack")]

    exp = len(vecs) * len(ZONES) * n_win
    print(f"\nwrote {a.out}: {len(ds)} rows, {ds.run_id.nunique()} runs, "
          f"{len(feats)} features")
    print(f"expected rows {exp} -> {'OK' if len(ds) == exp else 'MISMATCH'}")
    print(f"NaN cells in features: {int(ds[feats].isna().sum().sum())}")
    print(f"\nrows per attack_type (window-level label):")
    print(ds.attack_type.value_counts().to_string())
    print(f"\nattack windows per zone and run_attack_type:")
    print(pd.crosstab(ds.zone, [ds.run_attack_type, ds.is_attack]).to_string())
