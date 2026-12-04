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
import argparse, json, os, re, shutil, subprocess, sys, time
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

# Every config's run count is asked from OMNeT++ (-q numruns), so it always matches
# combined.ini: 7 runs (= the 7 BER/load conditions) per gPTP/benign config, and the FRER
# configs' iteration variables x 7 (Combined_FrerSuppress 70, Combined_FrerDelay 140).
GPTP_ATTACK_CONFIGS = {c: None for c in [
    "Combined_Benign",
    "Combined_Drift_100", "Combined_Drift_200", "Combined_Drift_500",
    "Combined_Drift_1000", "Combined_Drift_2000",
    "Combined_Delay_200ns", "Combined_Delay_500ns", "Combined_Delay_1000ns",
    "Combined_Delay_5000ns", "Combined_Delay_20000ns",
    "Combined_Starve_250ms", "Combined_Starve_500ms", "Combined_Starve_1000ms",
    "Combined_Starve_2000ms", "Combined_Starve_4000ms",
]}
FRER_ATTACK_CONFIGS = {
    "Combined_FrerSuppress": None,
    "Combined_FrerDelay":    None,
}

ALL_CONFIGS = {**GPTP_ATTACK_CONFIGS, **FRER_ATTACK_CONFIGS}

# ---- local executable ----
def _find_local_exe(run_dir):
    """The compiled project executable: ./fyp (SETUP.md, Step 1), else out/<mode>/fyp.
    Returns (program, extra_args). Falls back to opp_run_release + the project's shared
    library (-l ./fyp or -l ./ring) if the project was built with --make-so."""
    run_dir = Path(run_dir)
    for cand in [run_dir / run_dir.name] + [run_dir / "out" / sub / run_dir.name for sub in
                                             ("clang-release", "gcc-release", "clang-debug", "gcc-debug")]:
        if cand.exists() and os.access(cand, os.X_OK) and cand.is_file():
            return str(cand), []
    runner = shutil.which("opp_run_release") or "opp_run_release"
    for lib in (run_dir.name, "ring"):
        if any((run_dir / f"lib{lib}{ext}").exists() for ext in (".dylib", ".so")):
            return runner, ["-l", f"./{lib}"]
    sys.exit(f"No compiled project found in {run_dir}: build it first (SETUP.md, Step 1). "
             "Without it OMNeT++ cannot find FrerProbeMerger / RobustGptp.")


def _ned_path(run_dir, inet):
    """Project root + frer/ (if it holds NED files) + INET."""
    parts = ["."]
    if any(Path(run_dir, "frer").glob("*.ned")):
        parts.append("frer")
    parts.append(f"{inet}/src")
    return ":".join(parts)

# ---- status tracking ----
STATUS_DIR = "combined_status"
# a 10 s run at the highest load (condition 6) can take well over 10 min on a laptop
RUN_TIMEOUT_S = 3600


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
    prog, extra = _find_local_exe(run_dir)
    cmd = [
        prog, "-u", "Cmdenv",
        "-c", config, "-r", str(seed),
        "-n", _ned_path(run_dir, inet),
        "-l", f"{inet}/src/INET", *extra,
        "--cmdenv-express-mode=true", "--cmdenv-log-level=warn",
        f"--result-dir={result_dir}",
        "-f", str(ini_path),
    ]

    if dry_run:
        return (config, seed, True, " ".join(cmd))

    status_file.parent.mkdir(parents=True, exist_ok=True)
    status_file.write_text(json.dumps({"status": "running", "t0": time.time()}))

    try:
        r = subprocess.run(cmd, cwd=str(run_dir), capture_output=True,
                           text=True, timeout=RUN_TIMEOUT_S)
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
    """Ask OMNeT++ how many runs a config has. It prints 'Number of runs: N' (plus other
    lines), so parse that line -- int(stdout) would always fail and silently give 0 runs."""
    inet = Path(INET_ROOT).expanduser()
    run_dir = ini_path.parent
    prog, extra = _find_local_exe(run_dir)
    r = subprocess.run(
        [prog, "-u", "Cmdenv", "-c", config, "-q", "numruns",
         "-n", _ned_path(run_dir, inet), "-l", f"{inet}/src/INET", *extra, "-f", str(ini_path)],
        cwd=str(run_dir), capture_output=True, text=True, timeout=60)
    m = re.search(r"Number of runs:\s*(\d+)", r.stdout)
    if not m:
        sys.exit(f"Could not get the run count of {config}:\n{r.stdout[-800:]}\n{r.stderr[-800:]}")
    return int(m.group(1))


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
                sys.exit(f"ERROR: 0 runs for '{cfg}' -- check combined.ini")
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
