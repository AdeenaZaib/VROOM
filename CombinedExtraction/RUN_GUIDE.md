# Combined campaign — run guide (split + batches)

322 runs in total, split over two laptops. Read all of it before starting.

## 1. What gets run

| Config(s) | Runs | Labelled zone(s) |
|---|---|---|
| `Combined_Benign` | 7 | — |
| `Combined_Drift_100/200/500/1000/2000` | 35 | RR (drift) |
| `Combined_Delay_200ns/500ns/1000ns/5000ns/20000ns` | 35 | RR (gPTP delay, from 5 s) |
| `Combined_Starve_250ms/500ms/1000ms/2000ms/4000ms` | 35 | FL, RL (starvation, swFL from 5.0625 s) |
| `Combined_FrerSuppress` (5 members × p {1.0, 0.01}) | 70 | target zone (redundancy / suppression), 4–6 s |
| `Combined_FrerDelay` (other 5 members × {0.25, 0.5, 1, 2} µs) | 140 | target zone (redundancy / delay), 4–6 s |
| **Total** | **322** | |

The 7 repetitions of every config are the 7 BER/load conditions (`CONDITIONS` in `frer/gen_topology.py`),
so never lower `repeat`. Every config has its own `seed-set` offset, so a run gives the same result
on any machine with the same files.

## 2. The split

| Person | Configs | Runs |
|---|---|---|
| **Adeena** | all 16 gPTP/benign configs + `Combined_FrerSuppress` | 182 |
| **Group mate** | `Combined_FrerDelay` | 140 |

**Never run the same config on both laptops.** That creates duplicate runs and the merge step errors out.

## 3. Setting up the second laptop (once)

The two `fyp/` folders must be **identical** (same files, same OMNeT++ 6.4.0, same INET 4.7.0).
Build `fyp/` from the pushed repo, so both laptops use the same file versions.

### Folder structure
```
~/Documents/sim/omnetpp-6.4.0/samples/
├── inet-4.7.0/                     INET (already built)
└── fyp/
    ├── combined.ini                ← VROOM/CombinedExtraction/
    ├── run_combined.py             ← VROOM/CombinedExtraction/
    ├── extract_combined.py         ← VROOM/CombinedExtraction/
    ├── SETUP.md, RUN_GUIDE.md      ← VROOM/CombinedExtraction/
    ├── extract_features_v2.py      ← VROOM/GPTP/topology5/
    ├── ZonalRingTopology.ned       ← VROOM/FRER/topology5/
    ├── RobustGptp.cc / .ned        ← VROOM/FRER/topology5/
    ├── FrerProbeMerger.cc / .ned   ← VROOM/FRER/topology5/
    ├── env.sh                      (create, step 2)
    ├── frer/
    │   ├── attacks.ini             ← VROOM/FRER/topology5/
    │   ├── frer.ini                ← VROOM/FRER/topology5/
    │   ├── omnetpp.ini             ← VROOM/FRER/topology5/
    │   ├── frer_streams.json       ← VROOM/FRER/topology5/
    │   └── frer_extract.py         ← VROOM/FRER/topology5/
    │
    │   created by the build / runs (never copy these between laptops):
    ├── Makefile, out/, fyp         build output
    ├── results/                    simulation results + results/combined_status/
    └── results_test/               test run
```
Do **not** copy the repo's old `Makefile` — `opp_makemake` creates a new one.

### Steps
1. Pull the repo (`V` = where the VROOM repo is on this laptop):
   ```bash
   V=~/Documents/VROOM
   P=~/Documents/sim/omnetpp-6.4.0/samples/fyp
   mkdir -p $P/frer
   cp $V/CombinedExtraction/{combined.ini,run_combined.py,extract_combined.py,SETUP.md,RUN_GUIDE.md} $P/
   cp $V/GPTP/topology5/extract_features_v2.py $P/
   cp $V/FRER/topology5/{ZonalRingTopology.ned,RobustGptp.cc,RobustGptp.ned,FrerProbeMerger.cc,FrerProbeMerger.ned} $P/
   cp $V/FRER/topology5/{attacks.ini,frer.ini,omnetpp.ini,frer_streams.json,frer_extract.py} $P/frer/
   ```
2. Create `env.sh` (change the path if INET is elsewhere):
   ```bash
   cat > $P/env.sh <<'EOT'
   export INET=~/Documents/sim/omnetpp-6.4.0/samples/inet-4.7.0
   export INET_ROOT=$INET
   EOT
   ```
3. Build and check:
   ```bash
   cd ~/Documents/sim/omnetpp-6.4.0 && source setenv
   cd samples/fyp && source env.sh
   opp_makemake -f --deep -O out -I. -I$INET/src -L$INET/src -lINET -DINET_IMPORT
   make MODE=release -j8
   ls -la fyp                                                     # executable exists
   python3 run_combined.py --dry-run 2>/dev/null | head -1        # must say: 322 runs
   ```
4. **Check that both laptops give the same numbers.** Both run this one run and compare
   `results_test/test_features.csv` (e.g. the `offGM_absmax_ns` and `frer_skew_*` columns of the first rows).
   If the numbers differ, stop and compare files before running anything else.
   ```bash
   ./fyp -u Cmdenv -n ".:$INET/src" -l $INET/src/INET --cmdenv-express-mode=true \
         --cmdenv-log-level=warn --result-dir=results_test -f combined.ini -c Combined_Benign -r 2
   python3 extract_combined.py --results results_test --out results_test/test_features.csv
   ```

If the group mate already has an old `fyp/`, rename it (`mv fyp fyp_old`) and follow these steps
into a fresh folder rather than mixing old and new files.

Note: in zsh, don't put the `./fyp ...` command in a variable and call `$R` — zsh doesn't split it.
Type it out or use a shell function.

## 4. Running in batches

Every terminal session starts with:
```bash
cd ~/Documents/sim/omnetpp-6.4.0 && source setenv
cd samples/fyp && source env.sh
```

**Adeena** — one line per batch:
```bash
caffeinate -i python3 run_combined.py --jobs 4 --configs Combined_Benign Combined_Drift_100 Combined_Drift_200 Combined_Drift_500 Combined_Drift_1000 Combined_Drift_2000   # 42 runs
caffeinate -i python3 run_combined.py --jobs 4 --configs Combined_Delay_200ns Combined_Delay_500ns Combined_Delay_1000ns Combined_Delay_5000ns Combined_Delay_20000ns   # 35 runs
caffeinate -i python3 run_combined.py --jobs 4 --configs Combined_Starve_250ms Combined_Starve_500ms Combined_Starve_1000ms Combined_Starve_2000ms Combined_Starve_4000ms   # 35 runs
caffeinate -i python3 run_combined.py --jobs 4 --configs Combined_FrerSuppress   # 70 runs
```

**Group mate:**
```bash
caffeinate -i python3 run_combined.py --jobs 4 --configs Combined_FrerDelay   # 140 runs
```

### Stopping and resuming
- Every finished run is marked done in `results/combined_status/`. Re-running the **same command**
  skips finished runs and redoes only unfinished ones. So Ctrl-C, a crash or a power cut is safe:
  just run the same line again.
- Don't delete or edit anything in `results/combined_status/` or `results/` between batches.
- Don't change `combined.ini`, `frer/*.ini` or the C++ files in the middle of the campaign.
  If something has to change, tell everyone: the affected configs must be re-run on both laptops.

### Keep the laptop awake
- Plugged in, **lid open**. `caffeinate -i` stops idle sleep only; closing the lid still sleeps the Mac.
- `--jobs 4` on a MacBook Air. If it gets very hot or slow, use `--jobs 3`.

### Disk
About 23 MB per run → ~4.5 GB (Adeena) and ~3.5 GB (group mate). The script stops when free space is
below 5 GB (`--disk-guard-gb`).

### Time
About 1–2 minutes per run per job. Condition 6 (high load) is the slowest.
Rough guide with `--jobs 4`: Adeena ~3–5 h, group mate ~2.5–4 h.

## 5. If a run fails
The script prints `FAIL <config>-<run>: exit N` (or `timeout`). The error text is saved in
`results/combined_status/<config>-<run>.json`; send that file. Failed runs are retried when you
re-run the same command, but don't keep re-running a failing config blindly. Other configs/batches can carry on meanwhile.

## 6. After all batches
Each person, in their own `fyp/`:
```bash
python3 extract_combined.py --results results --out features_<name>.csv
```
Put both CSVs in `VROOM/CombinedExtraction/`. They get concatenated and checked:
every config × 7 repetitions × 5 zones × 71 windows, no duplicate keys.
Keep `results/` until the dataset is checked — raw files may be needed to re-extract.

Expected rows: 322 × 355 = 114,310. Attacked rows ≈ drift 2,485, gPTP delay 1,400,
starvation 1,148, FRER ≤ 3,570; benign ≈ 94%.

## 7. Known extraction changes (no re-simulation needed)
- **Done (4 Dec):** `stale_clock_ms` in `extract_features_v2.py` is now the largest clock-update gap
  inside the window (window edges included, max over the zone's nodes). The old value depended on
  the seed phase (124.97 ms vs 0.05 ms in benign windows); the new one is 125 ms in benign windows
  whatever the phase. Copy the new `extract_features_v2.py` into `fyp/` before extracting.
- **Done (4 Dec):** `stale_pdelay_ms` changed the same way (D-5): largest pdelay-update gap in the window.
- **Done (4 Dec):** D5 + D8 are a separate step, `zone_norm.py`, run on the extracted CSV. It adds
  `frer_skew_dev`, `frer_skew_ewma` and `frer_skew_sum8`. Each (run, zone) calibrates its normal
  skew from its own 1.0–3.0 s and freezes it, so nothing is fitted across runs or folds:
  ```bash
  python3 zone_norm.py --data features.csv --out features_norm.csv
  ```
  Definitions and decisions: `LiveCollector/FEATURE_MAP.md` sections 5b and 10.
- No C++ file changes during the campaign. The live collector's FRER hook in `FrerProbeMerger.cc`
  (Task 32) waits until every batch is finished.
