"""extract_features.py: turn OMNeT++ .vec results into labeled window features.

Usage (after `source setenv`):  python3 extract_features.py results -o features.csv
"""
import argparse, glob, os, re, subprocess, sys
import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Tasks 1 + 2: the ONE place where labels are defined.
# Multiclass (not binary); delay and drift stay separate classes;
# starvation (Sync suppression) is its own class.
# ---------------------------------------------------------------------------
CLASSES = ["benign", "delay", "drift", "starvation"]

CONFIG_TO_CLASS = {
    "Baseline": "benign",
    "Gptp_Drift_Shallow": "drift",
    "Gptp_Drift_Deep": "drift",
    "Gptp_Drift_Sweep": "drift",
    "Gptp_Drift_Timed": "drift",
    "Gptp_Delay_Leaf": "delay",
    "Gptp_Delay_Uplink": "delay",
    "Gptp_Delay_Sweep": "delay",
    "Gptp_Sync_Starvation": "starvation",
}

# FRER configs belong to a different work package, so they are not in the gPTP dataset.
EXCLUDED = {"Frer_Enabled", "Frer_PathCut", "Frer_DuplicateFlood", "Frer_Plus_GptpDrift"}

SIM_END = 10.0          # sim-time-limit of every run (seconds)
INF = float("inf")

# Seconds during which the attack is active. Default: the whole run.
ATTACK_INTERVAL = {
    "Gptp_Drift_Timed": (1.0, INF),
    "Gptp_Delay_Leaf": (5.0, INF),
    "Gptp_Delay_Uplink": (5.0, INF),
    "Gptp_Delay_Sweep": (5.0, INF),
    "Gptp_Sync_Starvation": (5.0, INF),
}

# Ground truth: which nodes an attack actually affects. Nodes not listed for a
# config stay "benign" even during the attack (they are unaffected controls).
# swFL subtree = swFL + everything it feeds with sync. TODO: add swRL's child
# nodes from ZonalRingTopology.ned (swRL hangs off swFL via swFL.ethg[1]).
SWFL_SUBTREE = {
    "swFL", "swRL",
    "lidarFL", "radarFL", "cameraFront", "cameraMirrorL",
    "steeringECU", "brakeECU", "ultrasonicFront", "zcFL",
    "lidarRL", "radarRL", "ultrasonicRL", "zcRL",
}
VICTIMS = {
    "Gptp_Drift_Shallow": {"gnssReceiver"},
    "Gptp_Drift_Deep": {"lidarRR"},
    "Gptp_Drift_Sweep": {"lidarRR"},
    "Gptp_Drift_Timed": {"lidarRR"},
    "Gptp_Delay_Leaf": {"lidarRR"},
    "Gptp_Delay_Sweep": {"lidarRR"},
    "Gptp_Delay_Uplink": SWFL_SUBTREE,
    "Gptp_Sync_Starvation": SWFL_SUBTREE,
}


def class_for(config):
    if config not in CONFIG_TO_CLASS:
        raise ValueError(f"Config {config!r} has no label mapping; add it to CONFIG_TO_CLASS or EXCLUDED")
    return CONFIG_TO_CLASS[config]


def attack_interval(config):
    return ATTACK_INTERVAL.get(config, (0.0, INF))


# ---------------------------------------------------------------------------
# Loading vectors via opp_scavetool (needs `source setenv` first)
# ---------------------------------------------------------------------------
def load_vector(vec_path, module_pat="*gptp*", name_pat="gmRateRatio:vector"):
    out = vec_path[:-4] + ".csv"
    flt = f'module =~ "{module_pat}" and name =~ "{name_pat}"'
    subprocess.run(["opp_scavetool", "export", "-f", flt, "-o", out, vec_path], check=True)
    df = pd.read_csv(out)
    df = df[df["type"] == "vector"]
    frames = []
    for _, r in df.iterrows():
        t = np.array(str(r["vectime"]).split(), dtype=float)
        v = np.array(str(r["vecvalue"]).split(), dtype=float)
        parts = r["module"].split(".")
        node = parts[1] if len(parts) > 2 else r["module"]
        frames.append(pd.DataFrame({"node": node, "t": t, "v": v}))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["node", "t", "v"])


# ---------------------------------------------------------------------------
# Windowing + labeling (label comes from ground truth, never from the features)
# ---------------------------------------------------------------------------
def featurize(vec_df, config, run_idx, win=0.25, step=0.125):
    cls = class_for(config)
    a0, a1 = attack_interval(config)
    victims = VICTIMS.get(config, set())
    rows = []
    for node, g in vec_df.groupby("node"):
        start = 0.0
        # Window over the FULL run, not up to the last sample: a starved node stops
        # producing samples, and those empty windows are exactly the starvation signal.
        while start + win <= SIM_END + 1e-9:
            w = g[(g["t"] >= start) & (g["t"] < start + win)]
            ok = len(w) >= 2
            # window must lie fully inside the attack interval, and the node must be a victim
            attack_on = (cls != "benign" and node in victims
                         and start >= a0 and start < a1)
            rows.append({
                "config": config, "run_idx": run_idx, "node": node, "t_start": start,
                "rr_mean": w["v"].mean() if ok else np.nan,
                "rr_std": w["v"].std() if ok else np.nan,
                "rr_min": w["v"].min() if ok else np.nan,
                "rr_max": w["v"].max() if ok else np.nan,
                "rr_slope": np.polyfit(w["t"], w["v"], 1)[0] if ok else np.nan,
                "n_samples": len(w),          # cadence feature (0 in starved windows)
                "label": cls if attack_on else "benign",
            })
            start += step
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results_dir", nargs="?", default="results")
    ap.add_argument("-o", "--out", default="features.csv")
    args = ap.parse_args()

    rows = []
    for vec in sorted(glob.glob(os.path.join(args.results_dir, "*.vec"))):
        m = re.match(r"(.+)-#(\d+)\.vec$", os.path.basename(vec))
        if not m:
            print(f"skip (unexpected name): {vec}", file=sys.stderr)
            continue
        config, run_idx = m.group(1), int(m.group(2))
        if config in EXCLUDED:
            continue
        rows += featurize(load_vector(vec), config, run_idx)

    df = pd.DataFrame(rows)
    df["is_attack"] = df["label"] != "benign"
    assert set(df["label"]) <= set(CLASSES), "unexpected label value"
    df.to_csv(args.out, index=False)
    print(df.groupby(["config", "label"]).size())
    print("\nlabel totals:\n", df["label"].value_counts())
    print("\nearliest attack window per label:\n",
          df[df.is_attack].groupby("label")["t_start"].min())


if __name__ == "__main__":
    main()