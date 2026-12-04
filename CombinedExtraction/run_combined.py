#!/usr/bin/env python3
"""
run_combined.py — batch runner for combined gPTP + FRER simulations.

Runs all Combined_* configs defined in combined.ini. Each simulation produces
both .vec files (for gPTP feature extraction) and .frer.csv files (for FRER
feature extraction) from the same run.

Lives in the flat fyp/ folder alongside gPTP files. Simulations are executed
inside the FRER/topology5 directory (needs compiled FrerProbeMerger / RobustGptp
NED modules), but configs and results stay in the fyp/ folder.

Usage (from the fyp/ folder):
  python3 run_combined.py                      # all configs, 4 jobs
  python3 run_combined.py --jobs 2             # limit parallelism
  python3 run_combined.py --configs Combined_Benign Combined_Drift_2000
  python3 run_combined.py --dry-run            # print commands only
  python3 run_combined.py --frer-dir /other/path/to/FRER/topology5
"""
import argparse, json, os, shutil, subprocess, sys, time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

# ---- paths ----
HERE = Path(__file__).resolve().parent

# FRER NED modules live in the frer/ subfolder alongside this script.
DEFAULT_FRER_DIR = HERE / "frer"

# INET root — auto-detect from sibling folders, or set INET_ROOT env var.
_INET_CANDIDATES = [
    HERE / "../inet-4.7.0",
    HERE / "../inet4.7",
]
INET_ROOT = os.environ.get("INET_ROOT",
    str(next((p.resolve() for p in _INET_CANDIDATES if p.exists()),
             _INET_CANDIDATES[0].resolve())))

# ---- combined configs and their seeds ----
# Config name -> number of repetitions (seeds 0..n-1)
# Seeds 0..4 correspond to different BER levels via FrerOff_Traffic.

GPTP_ATTACK_CONFIGS = {
    # Benign
    "Combined_Benign":        5,
    # Drift (5 strengths × 5 seeds)
    "Combined_Drift_100":     5,
    "Combined_Drift_200":     5,
    "Combined_Drift_500":     5,
    "Combined_Drift_1000":    5,
    "Combined_Drift_2000":    5,
    # Delay (5 strengths × 5 seeds)
    "Combined_Delay_200ns":   5,
    "Combined_Delay_500ns":   5,
    "Combined_Delay_1000ns":  5,
    "Combined_Delay_5000ns":  5,
    "Combined_Delay_20000ns": 5,
    # Starvation (5 strengths × 5 seeds)
    "Combined_Starve_250ms":  5,
    "Combined_Starve_500ms":  5,
    "Combined_Starve_1000ms": 5,
    "Combined_Starve_2000ms": 5,
    "Combined_Starve_4000ms": 5,
}

# FRER attacks use OMNeT++ iteration variables, so "seeds" are repetitions
# within each (member, strength) combo. Total runs:
#   Combined_FrerSuppress: 10 members × 3 p-values × 5 seeds = 150
#   Combined_FrerDelay:     5 members × 4 delays   × 5 seeds = 100
FRER_ATTACK_CONFIGS = {
    "Combined_FrerSuppress": None,  # seeds managed by iteration vars
    "Combined_FrerDelay":    None,
}

ALL_CONFIGS = {**GPTP_ATTACK_CONFIGS, **FRER_ATTACK_CONFIGS}

# ---- local executable ----
def _find_local_exe(run_dir):
    """Find the compiled executable under out/ (built by opp_makemake + make)."""
    out = Path(run_dir) / "out"
    # Try common OMNeT++ build subdirectories
    for subdir in ("clang-release", "gcc-release", "clang-debug", "gcc-debug"):
        # Executable name matches the folder name (fyp)
        candidate = out / subdir / run_dir.name
        if candidate.exists():
            return candidate
    # Fallback: use opp_run_release and hope modules are linked
    return shutil.which("opp_run_release") or "opp_run_release"

# ---- status tracking ----
STATUS_DIR = "combined_status"


def run_one(config, seed, frer_dir, ini_path, result_dir, dry_run=False):
    """Run a single simulation. Returns (config, seed, ok, msg)."""
    tag = f"{config}-{seed}"
    status_file = Path(result_dir) / STATUS_DIR / f"{tag}.json"

    # skip if already done
    if status_file.exists():
        info = json.loads(status_file.read_text())
        if info.get("status") == "done":
            return (config, seed, True, "skipped (done)")

    inet = Path(INET_ROOT).expanduser()
    # Run from the ini file's directory (fyp/).
    # NED modules (FrerProbeMerger, RobustGptp, ZonalRingTopology) are in fyp/ root.
    # Use the locally compiled executable (includes FRER C++ modules) instead of
    # opp_run_release, which doesn't know about FrerProbeMerger / RobustGptp.
    run_dir = ini_path.parent
    local_exe = _find_local_exe(run_dir)
    cmd = [
        str(local_exe), "-u", "Cmdenv",
        "-c", config, "-r", str(seed),
        "-n", f".:{inet}/src",
        "-l", f"{inet}/src/INET",
        f"--result-dir={result_dir}",
        str(ini_path),
    ]

    if dry_run:
        return (config, seed, True, " ".join(cmd))

    status_file.parent.mkdir(parents=True, exist_ok=True)
    status_file.write_text(json.dumps({"status": "running", "t0": time.time()}))

    try:
        r = subprocess.run(cmd, cwd=str(run_dir), capture_output=True,
                           text=True, timeout=600)
        if r.returncode != 0:
            status_file.write_text(json.dumps({
                "status": "fail", "rc": r.returncode,
                "stderr": r.stderr[-2000:] if r.stderr else ""}))
            return (config, seed, False, f"exit {r.returncode}")
    except subprocess.TimeoutExpired:
        status_file.write_text(json.dumps({"status": "timeout"}))
        return (config, seed, False, "timeout")

    status_file.write_text(json.dumps({"status": "done", "t": time.time()}))
    return (config, seed, True, "ok")


def count_runs_for_config(config, frer_dir, ini_path):
    """Use opp_run to count how many runs a config has (for FRER iteration vars)."""
    inet = Path(INET_ROOT).expanduser()
    run_dir = ini_path.parent
    try:
        local_exe = _find_local_exe(ini_path.parent)
        r = subprocess.run(
            [str(local_exe), "-x", config, "-q", "numruns",
             "-n", f".:{inet}/src", str(ini_path)],
            cwd=str(run_dir), capture_output=True, text=True, timeout=30)
        return int(r.stdout.strip()) if r.returncode == 0 else 0
    except Exception:
        return 0


def main():
    ap = argparse.ArgumentParser(description="Batch runner for combined sims")
    ap.add_argument("--frer-dir", type=Path, default=DEFAULT_FRER_DIR,
                    help=f"FRER/topology5 directory (default: {DEFAULT_FRER_DIR})")
    ap.add_argument("--result-dir", default=str(HERE / "results"),
                    help="where to write results (default: fyp/results)")
    ap.add_argument("--jobs", "-j", type=int, default=4)
    ap.add_argument("--configs", nargs="+", default=None,
                    help="run only these configs (default: all)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print commands without running them")
    ap.add_argument("--disk-guard-gb", type=float, default=5.0,
                    help="stop if free disk drops below this (GB)")
    a = ap.parse_args()

    ini_path = HERE / "combined.ini"
    if not ini_path.exists():
        sys.exit(f"combined.ini not found at {ini_path}")
    if not a.frer_dir.exists():
        sys.exit(f"FRER dir not found: {a.frer_dir}")

    result_dir = Path(a.result_dir).resolve()
    result_dir.mkdir(parents=True, exist_ok=True)

    # Build the list of (config, seed) jobs
    selected = set(a.configs) if a.configs else set(ALL_CONFIGS.keys())
    jobs = []

    for cfg in sorted(selected):
        if cfg not in ALL_CONFIGS:
            print(f"WARNING: unknown config '{cfg}', skipping")
            continue
        n = ALL_CONFIGS[cfg]
        if n is not None:
            # fixed number of seeds
            for seed in range(n):
                jobs.append((cfg, seed))
        else:
            # FRER iteration-variable configs: query opp_run for the count
            n_runs = count_runs_for_config(cfg, a.frer_dir, ini_path)
            if n_runs == 0:
                print(f"WARNING: 0 runs for '{cfg}' (build NED modules first?)")
            for seed in range(n_runs):
                jobs.append((cfg, seed))

    print(f"combined campaign: {len(jobs)} runs across "
          f"{len(selected & set(ALL_CONFIGS))} configs")
    print(f"  FRER dir:    {a.frer_dir}")
    print(f"  INI:         {ini_path}")
    print(f"  Results:     {result_dir}")
    print(f"  Parallelism: {a.jobs}")
    print()

    done, fail = 0, 0
    with ProcessPoolExecutor(max_workers=a.jobs) as pool:
        futs = {pool.submit(run_one, cfg, seed, a.frer_dir, ini_path,
                            str(result_dir), a.dry_run): (cfg, seed)
                for cfg, seed in jobs}
        for fut in as_completed(futs):
            cfg, seed, ok, msg = fut.result()
            tag = f"{cfg}-{seed}"
            if a.dry_run:
                print(f"  {msg}")
            elif ok:
                done += 1
                if msg != "skipped (done)":
                    print(f"  OK  {tag}")
            else:
                fail += 1
                print(f"  FAIL {tag}: {msg}")

            # disk guard
            if not a.dry_run:
                st = os.statvfs(str(result_dir))
                free_gb = st.f_bavail * st.f_frsize / 1e9
                if free_gb < a.disk_guard_gb:
                    print(f"\n*** disk guard: {free_gb:.1f} GB free "
                          f"< {a.disk_guard_gb} GB — stopping ***")
                    pool.shutdown(wait=False, cancel_futures=True)
                    break

    if not a.dry_run:
        print(f"\ndone: {done}  failed: {fail}  "
              f"total: {done+fail}/{len(jobs)}")
        if fail:
            print("re-run to retry failed jobs (status is tracked)")


if __name__ == "__main__":
    main()
