#!/usr/bin/env python3
"""
Task 8 - run the gPTP batch: Baseline + every attack x intensity (sweep_levels.csv) x seeds 0..4.

Features
  * resumable: finished runs are recorded in batch_status/ and skipped on re-run
  * parallel (--jobs)
  * disk guard: before starting each run it waits while free space < --min-free-gb
    (so you can free space or plug in a drive and the batch carries on instead of dying)
  * a failed run deletes its partial result files, so no truncated results are left behind
  * --verify checks that every expected run finished (the Task 8 "done when")

Usage (from samples/fyp, after `source setenv` and `export INET=...`):
  python3 run_batch.py --dry-run                 # list what would run + current free space
  python3 run_batch.py --configs Baseline Gptp_Delay_200ns --seeds 1     # tiny test
  python3 run_batch.py --jobs 4 --min-free-gb 6  # the real batch
  python3 run_batch.py --verify                  # completeness report (exit 1 if anything is missing)
"""
import argparse, csv, glob, json, os, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed

ap = argparse.ArgumentParser()
ap.add_argument("--jobs", type=int, default=4)
ap.add_argument("--seeds", type=int, default=5, help="seeds 0..N-1 (default 5)")
ap.add_argument("--configs", nargs="*", help="default: Baseline + all configs in sweep_levels.csv")
ap.add_argument("--min-free-gb", type=float, default=5.0, help="wait while free space is below this")
ap.add_argument("--ini", default="attacks.ini")
ap.add_argument("--dry-run", action="store_true")
ap.add_argument("--verify", action="store_true")
args = ap.parse_args()

os.makedirs("results", exist_ok=True); os.makedirs("logs", exist_ok=True); os.makedirs("batch_status", exist_ok=True)

if args.configs:
    configs = args.configs
else:
    configs = ["Baseline"] + [r["config"] for r in csv.DictReader(open("sweep_levels.csv"))]
tasks = [(c, s) for c in configs for s in range(args.seeds)]

def stem(c, s):      return f"results/{c}-#{s}"
def status_path(c, s): return f"batch_status/{c}-{s}.json"
def free_gb():       return shutil.disk_usage("results").free / 1e9

def done_ok(c, s):
    p = status_path(c, s)
    if not os.path.exists(p): return False
    st = json.load(open(p))
    return st.get("rc") == 0 and all(os.path.exists(stem(c, s) + e) and os.path.getsize(stem(c, s) + e) > 0
                                     for e in (".sca", ".vec"))

# ------------------------------------------------------------------ verify
if args.verify:
    bad, warn = [], []
    for c, s in tasks:
        problems = []
        p = status_path(c, s)
        if not os.path.exists(p): problems.append("never run")
        else:
            st = json.load(open(p))
            if st.get("rc") != 0: problems.append(f"exit code {st.get('rc')}")
        for e in (".sca", ".vec"):
            f = stem(c, s) + e
            if not os.path.exists(f): problems.append(f"missing {e}")
            elif os.path.getsize(f) == 0: problems.append(f"empty {e}")
        log = f"logs/{c}-{s}.log"
        if os.path.exists(log) and "time limit reached" not in open(log, errors="ignore").read():
            warn.append(f"{c}-#{s}: log has no 'time limit reached' line (check tail of {log})")
        if problems: bad.append((c, s, problems))
    total = sum(os.path.getsize(f) for f in glob.glob("results/*") if os.path.isfile(f))
    print(f"expected runs: {len(tasks)}   ok: {len(tasks) - len(bad)}   problems: {len(bad)}")
    for c, s, pr in bad: print(f"  FAIL {c}-#{s}: {', '.join(pr)}")
    for w in warn[:10]: print("  warn:", w)
    if len(warn) > 10: print(f"  ... {len(warn) - 10} more warnings")
    print(f"results/ size: {total/1e9:.2f} GB   free: {free_gb():.1f} GB")
    print("RESULT:", "PASS" if not bad else "FAIL")
    sys.exit(0 if not bad else 1)

# ------------------------------------------------------------------ run
INET = os.environ.get("INET")
if not INET and not args.dry_run:
    sys.exit("INET is not set: export INET=~/omnetpp-6.4.0/samples/inet-4.7.0 (and `source setenv`)")
if not os.path.exists(args.ini):
    sys.exit(f"{args.ini} not found - run from samples/fyp")

todo = [(c, s) for c, s in tasks if not done_ok(c, s)]
print(f"{len(tasks)} runs in total, {len(tasks) - len(todo)} already done, {len(todo)} to run; "
      f"free space {free_gb():.1f} GB; jobs={args.jobs}")
if args.dry_run:
    for c, s in todo[:20]: print("  ", c, s)
    if len(todo) > 20: print(f"   ... and {len(todo) - 20} more")
    sys.exit(0)

def wait_for_space(label):
    warned = 0
    while free_gb() < args.min_free_gb:
        if time.time() - warned > 60:
            print(f"[wait] {label}: free {free_gb():.1f} GB < {args.min_free_gb} GB. "
                  f"Free some space (or Ctrl-C and resume later); continuing automatically when there is room.")
            warned = time.time()
        time.sleep(15)

def run_one(c, s):
    wait_for_space(f"{c}-#{s}")
    cmd = ["opp_run_release", "-u", "Cmdenv", "-c", c, "-r", str(s),
           "-n", f".:{INET}/src", "-l", f"{INET}/src/INET", "--cmdenv-log-level=warn", args.ini]
    t0 = time.time()
    with open(f"logs/{c}-{s}.log", "w") as lg:
        rc = subprocess.call(cmd, stdout=lg, stderr=subprocess.STDOUT)
    if rc != 0:                                   # never leave a truncated result behind
        for f in glob.glob(stem(c, s) + ".*"): os.remove(f)
    json.dump({"config": c, "seed": s, "rc": rc, "seconds": round(time.time() - t0, 1)}, open(status_path(c, s), "w"))
    return c, s, rc, time.time() - t0

fails, n_done = [], 0
t_start = time.time()
try:
    with ThreadPoolExecutor(max_workers=args.jobs) as ex:
        futs = [ex.submit(run_one, c, s) for c, s in todo]
        for f in as_completed(futs):
            c, s, rc, dt = f.result(); n_done += 1
            if rc != 0: fails.append((c, s))
            eta = (time.time() - t_start) / n_done * (len(todo) - n_done) / 60
            print(f"[{n_done}/{len(todo)}] {c}-#{s}  {'ok' if rc == 0 else 'FAILED rc=' + str(rc)}  "
                  f"{dt:.0f}s  free {free_gb():.1f} GB  ETA ~{eta:.0f} min", flush=True)
except KeyboardInterrupt:
    print("\ninterrupted - re-run the same command to resume (finished runs are skipped).")
    sys.exit(130)

print(f"\nfinished. failed: {len(fails)}")
for c, s in fails: print(f"  {c}-#{s}  (see logs/{c}-{s}.log)")
print("next: python3 run_batch.py --verify")
sys.exit(1 if fails else 0)
