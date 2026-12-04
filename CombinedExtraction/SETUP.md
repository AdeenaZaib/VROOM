# CARAZONE Combined Simulation & Feature Extraction — Setup Guide

## Overview

This project runs **combined gPTP + FRER simulations** on a 5-zone TSN ring topology
(C, FL, FR, RL, RR) using OMNeT++ and INET. Each simulation produces:

- `.vec` / `.sca` files → gPTP feature extraction (clock sync metrics)
- `.frer.csv` files → FRER feature extraction (frame replication/elimination metrics)

The extraction pipeline merges both into a **unified dataset** with 80 features per
(run, zone, window) for training a federated intrusion detection system.

---

## Prerequisites

| Dependency | Version | Notes |
|---|---|---|
| **OMNeT++** | 6.4.0 | Discrete event simulator. Install from [omnetpp.org](https://omnetpp.org) |
| **INET Framework** | 4.7.0 | Network models for OMNeT++. Must be compiled as a shared library |
| **Python** | 3.9+ | For batch running and feature extraction |
| **pandas** | 1.5+ | `pip install pandas` |
| **numpy** | 1.21+ | `pip install numpy` |
| **opp_scavetool** | (bundled with OMNeT++) | Used internally by the gPTP extractor to export `.vec` data |

### Python Virtual Environment (Recommended)

```bash
cd <omnetpp-root>
python3 -m venv .venv
source .venv/bin/activate
pip install pandas numpy
```

---

## Directory Layout

The simulation and extraction files must be arranged as follows:

```
<omnetpp-root>/samples/fyp/           # Main project directory
├── combined.ini                       # Combined simulation configs (19 configs)
├── run_combined.py                    # Batch runner script
├── extract_combined.py                # Unified feature extraction
├── extract_features_v2.py            # gPTP feature extractor (imported by extract_combined)
├── env.sh                            # Environment setup (sets INET path)
├── omnetpp.ini                       # Base OMNeT++ config
├── ZonalRingTopology.ned             # Network topology definition
├── RobustGptp.cc / .ned              # Custom gPTP module (C++)
├── FrerProbeMerger.cc / .ned         # Custom FRER probe module (C++)
├── Makefile                          # Build file for C++ modules
├── fyp                               # Compiled executable (after make)
├── frer/                             # FRER subfolder
│   ├── frer.ini                      # FRER-specific configs (BER seeds, streams)
│   ├── attacks.ini                   # FRER attack configs (suppress, delay-inject)
│   ├── omnetpp.ini                   # FRER base OMNeT++ settings
│   ├── frer_extract.py               # FRER feature extractor (imported by extract_combined)
│   ├── frer_streams.json             # FRER stream definitions (5 replicated streams)
│   └── Makefile                      # Build file for FRER modules
└── results/                          # Simulation output (auto-created)
    ├── Combined_Benign-#0.vec        # gPTP vectors
    ├── Combined_Benign-#0.frer.csv   # FRER frame logs
    ├── Combined_Benign-#0.sca        # Scalar results
    └── combined_status/              # Run tracking (auto-created by run_combined.py)
```

### Key Files Explained

| File | Role |
|---|---|
| `combined.ini` | Defines all 19 simulation configs. Includes `frer/attacks.ini` which chains to `frer/frer.ini` and `frer/omnetpp.ini` |
| `run_combined.py` | Batch runner — manages parallelism, status tracking, disk guards. Automatically finds the compiled `fyp` executable and INET path |
| `extract_combined.py` | Main extraction pipeline — imports both extractors, runs gPTP + FRER extraction, computes cross-zone residuals, merges into one CSV |
| `extract_features_v2.py` | gPTP feature extractor — extracts 18 features per (zone, window) from `.vec` files using `opp_scavetool` |
| `frer/frer_extract.py` | FRER feature extractor — extracts 22 features per (zone, window) from `.frer.csv` files |
| `frer/frer_streams.json` | Defines the 5 replicated FRER streams and their zone/member mappings |
| `RobustGptp.cc` | Custom OMNeT++ module for gPTP clock synchronization |
| `FrerProbeMerger.cc` | Custom OMNeT++ module that logs FRER frame events to `.frer.csv` |

---

## Step 1: Compile the C++ Modules

The simulation uses custom C++ modules (`RobustGptp`, `FrerProbeMerger`) that must be
compiled into a local executable. **You cannot use `opp_run` directly** — it won't find
these modules.

```bash
cd <omnetpp-root>
source setenv                    # Load OMNeT++ environment variables

cd samples/fyp
source env.sh                    # Sets INET path

# Generate Makefile and compile
opp_makemake -f --deep -O out \
  -I$INET/src \
  -L$INET/src -lINET
make -j$(nproc)
```

This produces the `fyp` executable in the project directory. Verify:

```bash
ls -la fyp                       # Should show the compiled binary (~230KB)
```

> **Note:** If you modify any `.cc` or `.ned` file, re-run `make` before simulating.

---

## Step 2: Run Simulations

### Option A: Batch Runner (Recommended)

The batch runner handles everything — finding the executable, parallelism, status
tracking, and resuming interrupted campaigns.

```bash
cd <omnetpp-root>/samples/fyp
source env.sh

# Run ALL 322 simulations (16 configs × 7 conditions + 70 FRER suppression + 140 FRER delay)
# To split between two laptops and run in batches, see RUN_GUIDE.md
python3 run_combined.py --jobs 4

# Run specific configs only
python3 run_combined.py --configs Combined_Benign Combined_Drift_500

# Preview commands without running
python3 run_combined.py --dry-run

# Limit parallelism on low-memory machines
python3 run_combined.py --jobs 1
```

**Status tracking:** Each completed run writes a JSON status file to
`results/combined_status/`. Re-running `run_combined.py` automatically skips
completed runs — safe to interrupt and resume.

### Option B: Manual Single Run

```bash
cd <omnetpp-root>/samples/fyp
source env.sh

./fyp -u Cmdenv -f combined.ini \
  -c Combined_Drift_500 -r 0 \
  -n ".:$INET/src" \
  -l $INET/src/INET \
  --result-dir=results
```

Parameters:
- `-c <config>`: Config name from `combined.ini` (see list below)
- `-r <run>`: Run number (0–6 for gPTP/benign configs = the 7 BER/load conditions; 0–209 / 0–279 for the FRER configs)
- `-f combined.ini`: The ini file (must be specified)
- `--result-dir=results`: Where output files go

---

## Step 3: Feature Extraction

After simulations complete, extract features:

```bash
cd <omnetpp-root>/samples/fyp

# Extract all results into one CSV
python3 extract_combined.py --results ./results --out combined_features.csv

# Custom output path
python3 extract_combined.py --results ./results --out my_dataset.csv
```

### What It Does

1. **gPTP extraction** — Scans `Combined_*.vec` files, extracts 18 features per
   0.25s window (0.125s stride) per zone using `opp_scavetool`
2. **Cross-zone residuals** — Computes 18 sibling residuals (zone value minus mean
   of other 4 zones) for gPTP features
3. **FRER extraction** — Scans `Combined_*.frer.csv` files, extracts 22 features
   per window per zone from frame replication/elimination logs
4. **Merge** — Inner-joins gPTP and FRER on (full run name incl. iteration variables,
   repetition, zone, window_start), producing rows with all 80 features populated.
   FRER windows before the gPTP warm-up (t < 1.0 s) are dropped. FRER attack labels come
   from the FRER extractor's ground truth: only the target zone's attacked windows.

### Output Format

| Column | Description |
|---|---|
| `run_id` | Unique run identifier |
| `config` | Simulation config name (e.g. `Combined_Drift_500`) |
| `seed` | Repetition = condition index (0–6), see "Run conditions" |
| `ber`, `load_us` | The run's bit error rate and best-effort load (mean inter-arrival, µs) |
| `zone` | Zone name (C, FL, FR, RL, RR) |
| `window` / `t_start` | Window index and start time |
| `offGM_mean_ns` ... `stale_pdelay_ms` | 18 gPTP features |
| `*_xzresid` | 18 gPTP cross-zone residual features |
| `frer_*` | 22 FRER features |
| `sibling_residual_*` | 22 FRER cross-zone residual features |
| `gptp_active` / `frer_active` | Flags (both = 1 for combined runs) |
| `attack_label` | Unified label: 0=benign, 1=delay, 2=drift, 3=starvation, 4=redundancy |
| `frer_label` | FRER sub-label on redundancy windows: suppression / delay (benign elsewhere) |
| `target_path` | Attacked FRER path on redundancy windows: short / long (none elsewhere) |

---

## Simulation Configs

### gPTP Attack Configs (7 conditions each = 112 runs)

| Config | Attack | Target | Strength |
|---|---|---|---|
| `Combined_Benign` | None | — | — |
| `Combined_Drift_100` ... `_2000` | Clock drift | lidarRR | 100–2000 ppm |
| `Combined_Delay_200ns` ... `_20000ns` | Asymmetric link delay | lidarRR link | 200–20000 ns |
| `Combined_Starve_250ms` ... `_4000ms` | Sync starvation (gPTP-only) | swFL ignores Sync/FollowUp from swC (RobustGptp `starveStart/Stop`); the link stays up, FRER untouched | 250–4000 ms |

### FRER Attack Configs (iteration variables, 490 runs)

| Config | Attack | Iteration Variables |
|---|---|---|
| `Combined_FrerSuppress` | Frame suppression | 5 members (one per stream) × p {1.0, 0.01} × 7 conditions = 70 |
| `Combined_FrerDelay` | Delay injection | the other 5 members × 4 delays × 7 conditions = 140 |

**Total: 322 runs.** 10 s each; on a MacBook Air with `--jobs 4` expect roughly 5–10 hours in total (less when split over two laptops)
(the high-load condition 6 is the slowest). Status tracking lets you stop and resume.

---

## Run Conditions (BER and load, decision A3)

Each config is repeated over 7 **conditions**; the repetition number selects one. BER and
best-effort load are separate factors in a "cross" grid (one shared middle point):

| Repetition | BER | Load (mean best-effort inter-arrival) | Varies |
|---|---|---|---|
| 0 | 1×10⁻¹⁰ | 150 µs (~43 Mbit/s per flow) | BER |
| 1 | 1×10⁻⁹ | 150 µs | BER |
| 2 | 1×10⁻⁸ | 150 µs | BER (middle point) |
| 3 | 1×10⁻⁷ | 150 µs | BER |
| 4 | 5×10⁻⁷ | 150 µs | BER |
| 5 | 1×10⁻⁸ | 300 µs (~21 Mbit/s) | load |
| 6 | 1×10⁻⁸ | 75 µs (~85 Mbit/s) | load |

Defined once in `CONDITIONS` in `frer/gen_topology.py` (which writes `frer/frer.ini`);
`extract_combined.py` has the same table to add the `ber` / `load_us` columns.

Every config has its own seed range (`seed-set = ${runnumber} + offset` in `combined.ini` /
`frer.ini`), so no two runs share random background traffic (no train/test leakage between
runs that only differ in the attack).

## Troubleshooting

### "Class RobustGptp/FrerProbeMerger not found"
You're using `opp_run` instead of the compiled `./fyp` executable. Use `./fyp` or
run `make` first if the binary doesn't exist.

### "Cannot open ini file"
You're passing the ini filename without `-f`. Use `-f combined.ini`, not just
`combined.ini` at the end of the command.

### "Cannot load library libINET.dylib"
The INET path is wrong. Run `source env.sh` first, then use `$INET/src/INET` in the
`-l` flag. Check that `env.sh` points to your actual INET installation.

### "frer_extract.py not found"
The FRER extractor must be in `frer/frer_extract.py` relative to `extract_combined.py`.
Ensure the `frer/` subfolder exists and contains `frer_extract.py` and
`frer_streams.json`.

### Feature extraction produces 0 rows
- Check that `.vec` files exist in the results directory for gPTP
- Check that `.frer.csv` files exist for FRER
- Ensure `opp_scavetool` is on your PATH (run `source setenv` from OMNeT++ root)

### Resuming an interrupted batch
Just re-run `python3 run_combined.py` — it reads status files in
`results/combined_status/` and skips completed runs. To re-run a specific config,
delete its status files first:
```bash
rm results/combined_status/Combined_Drift_500-*.json
python3 run_combined.py --configs Combined_Drift_500
```
