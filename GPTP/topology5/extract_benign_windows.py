#!/usr/bin/env python3
"""
Windowed per-zone feature extraction from benign runs (input for noniid_check.py).

Usage (from samples/ring, after `source setenv`):
    python3 extract_benign_windows.py results/Baseline-#*.vec
    python3 noniid_check.py benign_features.csv

One output row = one (run, zone, window).  Columns:
    run_id, config, seed, zone, window, t_start, is_attack,
    pdelay_mean_ns, pdelay_std_ns, pdelay_p99_ns,
    nrr_dev_mean_ppm, nrr_std_ppm,
    offGM_mean_ns, offGM_std_ns, offGM_absmax_ns, offGM_slope_nsps

offGM is GM-RELATIVE:  node clock - masterClock clock, sampled at the node's own
timeChanged events (master interpolated).  It is NOT clock - simulation_time, so the
grandmaster's own random drift cancels out.

Zone samples are pooled over every gPTP module of the zone's devices + zone switch.
"""
import re, sys, os, glob, subprocess, tempfile
import numpy as np, pandas as pd

WINDOW = 0.5      # s
WARMUP = 1.0      # s, skip gPTP convergence

ZONES = {  # copy of gen_topology.py ZONES (+ zone switch); masterClock excluded
 "FL": ["lidarFL","radarFL","cameraFront","cameraMirrorL","steeringECU","brakeECU","ultrasonicFront","zcFL","swFL"],
 "FR": ["lidarFR","radarFR","cameraMirrorR","powertrainECU","ultrasonicFR","headlampECU","zcFR","swFR"],
 "RL": ["lidarRL","radarRL","ultrasonicRL","zcRL","swRL"],
 "RR": ["lidarRR","radarRR","cameraRear","v2xUnit","zcRR","swRR"],
 "C":  ["infotainmentHU","instrumentCluster","cameraDriverMonitor","audioAmp","gnssReceiver",
        "centralCompute","connectivityGateway","zcC","swC"],
}
NODE2ZONE = {n: z for z, ns in ZONES.items() for n in ns}

def load_vectors(vec):
    tmp = tempfile.mktemp(suffix=".csv")
    subprocess.run(["opp_scavetool", "export", "-F", "CSV-R",
                    "-f", 'module =~ "*gptp*" or module =~ "*clock*"',
                    "-o", tmp, vec], check=True, capture_output=True)
    df = pd.read_csv(tmp, low_memory=False); os.remove(tmp)
    return df[df["type"] == "vector"]

def arr(x):
    return np.array(str(x).split(), dtype=float)

def process(vec):
    m = re.search(r"([^/]+)-#(\d+)\.vec$", vec)
    config, seed = m.group(1), int(m.group(2))
    df = load_vectors(vec)
    clk, pd_rows, nrr_rows = {}, [], []
    for r in df.itertuples():
        node = str(r.module).split(".")[1]
        if pd.isna(r.vectime) or pd.isna(r.vecvalue):
            continue
        t, v = arr(r.vectime), arr(r.vecvalue)
        if str(r.module).endswith(".clock") and r.name == "timeChanged:vector":
            clk[node] = (t, v)
        elif str(r.module).endswith(".gptp") and node in NODE2ZONE:
            z = NODE2ZONE[node]
            if r.name == "pdelay:vector":
                pd_rows.append(pd.DataFrame({"zone": z, "t": t, "v": v * 1e9}))
            elif r.name == "neighborRateRatio:vector":
                nrr_rows.append(pd.DataFrame({"zone": z, "t": t, "v": (v - 1) * 1e6}))
    if "masterClock" not in clk:
        sys.exit(f"{vec}: no masterClock clock.timeChanged vector found - check recording names")
    tm, vm = clk["masterClock"]
    off_rows, old_rows = [], []
    for node, (t, v) in clk.items():
        if node not in NODE2ZONE:
            continue
        off = (v - np.interp(t, tm, vm)) * 1e9               # GM-relative, ns
        off_rows.append(pd.DataFrame({"zone": NODE2ZONE[node], "t": t, "v": off}))
        old_rows.append(pd.DataFrame({"zone": NODE2ZONE[node], "t": t, "v": (v - t) * 1e9}))
    P = pd.concat(pd_rows); N = pd.concat(nrr_rows); O = pd.concat(off_rows); OLD = pd.concat(old_rows)

    # sanity print: the old sim-time offset grows with time, GM-relative does not
    late = O[O.t > O.t.max() - 1]; old_late = OLD[OLD.t > OLD.t.max() - 1]
    print(f"{os.path.basename(vec)}: |clock-simtime| last 1s = {old_late.v.abs().mean()/1e3:.2f} us   "
          f"|offGM| last 1s = {late.v.abs().mean():.0f} ns")

    def win(D):
        D = D[D.t >= WARMUP].copy()
        D["window"] = ((D.t - WARMUP) // WINDOW).astype(int)
        return D
    P, N, O = win(P), win(N), win(O)
    out = []
    for (z, w), g in P.groupby(["zone", "window"]):
        row = dict(run_id=f"{config}-{seed}", config=config, seed=seed, zone=z, window=w,
                   t_start=WARMUP + w * WINDOW, is_attack=0,
                   pdelay_mean_ns=g.v.mean(), pdelay_std_ns=g.v.std(), pdelay_p99_ns=np.percentile(g.v, 99))
        gn = N[(N.zone == z) & (N.window == w)].v
        row.update(nrr_dev_mean_ppm=gn.abs().mean(), nrr_std_ppm=gn.std())
        go = O[(O.zone == z) & (O.window == w)]
        if len(go) >= 3:
            row.update(offGM_mean_ns=go.v.mean(), offGM_std_ns=go.v.std(), offGM_absmax_ns=go.v.abs().max(),
                       offGM_slope_nsps=np.polyfit(go.t - go.t.mean(), go.v, 1)[0])
        out.append(row)
    return pd.DataFrame(out)

if __name__ == "__main__":
    files = sorted(f for a in sys.argv[1:] for f in (glob.glob(a) or [a]))
    if not files:
        sys.exit(__doc__)
    res = pd.concat([process(f) for f in files], ignore_index=True)
    res.to_csv("benign_features.csv", index=False)
    print(f"\nwrote benign_features.csv: {len(res)} rows, zones={sorted(res.zone.unique())}, "
          f"seeds={sorted(res.seed.unique())}")
    print(res.groupby("zone").size().to_string())
