# CARAZONE — Live feature collector (real-time C++) handoff

Updated 4 Dec 2026, late evening: **collector done, parity test passed (Tasks 31–35)**. Next is
Task 36 (detectors in the collector). Start a collector chat by reading this doc, then
`LiveCollector/FEATURE_MAP.md` in the repo (section 12 = collector status).

## How to work with Adeena
- **Never run OMNeT++ simulations yourself.** Give her the terminal commands; she runs them on her
  Mac and pastes output. Running small Python checks on result files is fine.
- She works step by step: one step, explain it, wait for her. Explain what changed and why in plain
  language when asked.
- Work in the repo (`~/Documents/VROOM`, connected folder); she copies files into her run folder and
  commits herself (give her the `git add` / `git commit` lines).
- She uses zsh: don't put a command in a variable and call `$R` (no word splitting), and never put
  `<N>`-style placeholders in commands (zsh reads `<` as a redirect) — write the real value.
- Never C++/ini changes without telling her; they need a rebuild (`make MODE=release -j8`; a new
  `.cc` file also needs `opp_makemake` again).

## Purpose
Training uses offline features (Python, from recorded results). The collector computes the **same
features live inside OMNeT++**, one row per (zone, window), feeds the trained detectors and raises
alerts. Gives the live demo and detection-latency results (Iteration 04).

## Golden rule
Collector output must match the offline extractors exactly for the **model input columns**
(FEATURE_MAP §11). **Done and verified** (Task 35). Re-run the parity test after any change to the
collector or the offline extractors.

## Source of truth
**`LiveCollector/FEATURE_MAP.md` (repo) is the specification.** Windowing, zone/node lists, every
formula, fill rules, live INET signal per input, D5/D8, decisions, parity risks P1–P9, model input
lists, and the collector status (§12). Where this doc and FEATURE_MAP differ, FEATURE_MAP wins.

## Current state (4 Dec, late)
- Combined campaign done: 322 runs in `~/Documents/sim/omnetpp-6.4.0/samples/fyp/results/` (keep).
- Dataset `features_norm.csv` (114,310 rows; not in git). Features frozen (FEATURE_MAP §10).
- Model inputs: **gPTP detector 36** (18 + 18 `_xzresid`), **FRER detector 22** (20 `frer_*`
  without the 2 integrity flags + `frer_skew_dev` + `frer_skew_ewma`; + `frer_skew_sum8` ablation).
- **Task 32 done:** `FrerProbeMerger` emits `frerCopy` (accepted/discarded) and `frerTruth`
  (suppressed/delayed), payload `FRER/topology5/FrerCopyEvent.h`. No effect without listener.
- **Tasks 33–34 done:** `LiveCollector/LiveCollector.cc/.ned` in network `LiveRing.ned`
  (`ZonalRingTopology` + collector). Writes per run `<run>.live_frer_features.csv` (25 columns) and
  `<run>.live_gptp_features.csv` (36 columns), plus raw input dumps (`writeRaw`).
- **Task 35 done: PASS, 10/10 runs SAME** in all checks (inputs, 25 FRER cols, 36 gPTP cols, run
  unchanged vs campaign). Runs: Benign r4/r5, Drift 100 r2, Delay 200ns r4 / 20000ns r0,
  Starve 250ms r6 / 4000ms r1, FrerSuppress p=0.01 r4 / p=1.0 r3, FrerDelay 2 µs r5.
  Gap: all FRER attack runs target zone C members.
- All of the above is committed (last commit: "Task 35: parity test, PASS 10/10 runs").

## Key facts the collector implements (details in FEATURE_MAP and the code header)
- Inputs: one listener at the network. gPTP: `timeChanged` (only from each zone node's own
  `clock` — P8, `underlyingClock` also emits), `pdelayChanged`, `neighborRateRatioChanged`,
  `gmRateRatioChanged` (names confirmed in INET 4.7). Each gPTP correction gives 3 `timeChanged`
  samples (old, old, new) → `n_clock` = 6 per node per window. FRER: `frerCopy`.
- P1 solved: master clock time interpolated like `np.interp` (clock sample waits ≤ 12.5 ms for the
  next master sample); a gPTP window closes when a master sample at or after its end arrives.
- FRER window closes at `w1 + 1 ms` (self-message); windows ending at the run end close in `finish()`.
- D5/D8 inside the collector: frozen per-zone calibration from the run's own 1.0–3.0 s, scoring
  from 3.0 s. Assumption: no attack before 3.0 s.
- P9: offline extractors parse CSV times with pandas' default parser (1 ulp off on ~1.4 %); the
  collector is exact; `compare_frer.py` parses exactly by default.

## Run environment
- Campaign folder `fyp/` stays untouched. Live build in **`fyp_live/`** (copy of `fyp/` without
  results/build): `cd ~/Documents/sim/omnetpp-6.4.0 && source setenv`, `cd samples/fyp_live && source env.sh`,
  `opp_makemake -f --deep -O out -I. -I$INET/src -L$INET/src -lINET -DINET_IMPORT`, `make MODE=release -j8`.
  Executable is `fyp_live`.
- Files copied into `fyp_live/` from the repo: `FrerProbeMerger.cc/.ned`, `FrerCopyEvent.h`
  (FRER/topology5), `LiveCollector.cc/.ned`, `LiveRing.ned`, `check_raw.py`, `compare_frer.py`,
  `compare_gptp.py`, `parity_test.py`, `run_parity.sh` (LiveCollector), `zone_norm.py`
  (CombinedExtraction).
- One collector run:
  `./fyp_live -u Cmdenv -n ".:$INET/src" -l $INET/src/INET --cmdenv-express-mode=true --cmdenv-log-level=warn --network=LiveRing --result-dir=<dir> -f combined.ini -c <Config> -r <n>`
  (find run numbers of iteration configs with `./fyp_live -n ".:$INET/src" -l $INET/src/INET -f combined.ini -c <Config> -q runs`).
- Parity: `bash run_parity.sh` (10 runs → `results_parity/`, then `parity_test.py`, table in
  `results_parity/parity_summary.md`).
- C++ namespace `carazone`. Never edit INET; subclass instead.

## Tasks
31. Feature map — **done**.
32. `FrerProbeMerger` signals — **done** (byte-identical `.frer.csv` with and without).
33. Collector module — **done** (inputs, FRER 22 + D5/D8, gPTP 18).
34. gPTP residuals — **done** (all zones in one module, no exchange needed).
35. Parity test — **done, PASS 10/10**. Optional: one FRER attack run in a corner zone (e.g. RR).
36. **Next:** detectors inside the collector. Needs the trained models (other work stream) and their
    scalers: export weights + scaler mean/std (e.g. JSON), forward pass in C++ at each window close
    (gPTP 36 inputs after residuals; FRER 22 inputs), integrity flags as rules, alerts (zone,
    protocol, class, FRER path if known, window end, confidence) to a CSV. Then latency on a **new
    evaluation campaign** (new seed-set, in-between strengths, varied attack start times, optionally
    an unseen gPTP victim; no attack before 3.0 s) — not on the training runs.

## Latency (for reporting)
Simulated time from attack start to first correct alert per attack and strength; gPTP and FRER
separately. Components: window close wait (FRER: ≤ one step + 1 ms grace; gPTP: ≤ one step, closes
on the master sample at the window end) + time for the attack to become visible + negligible
compute. Also check the collector doesn't noticeably slow the simulation (compare run times with and
without `--network=LiveRing`).
