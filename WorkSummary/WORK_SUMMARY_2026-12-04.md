# Work summary — 4 Dec 2026: feature freeze support and the live collector (Tasks 31–35)

CARAZONE / VROOM. What was done, what was found, what was decided, and where everything is.
The specification is `LiveCollector/FEATURE_MAP.md`; this file is the story of the day.

## 1. Result in one paragraph
The real-time C++ collector is built and verified. Inside OMNeT++ it computes, per zone and
0.25 s window (step 0.125 s), **all model inputs** of both detectors — 36 gPTP inputs (18 features +
18 cross-zone residuals) and 22 FRER inputs (20 features + skew deviation + skew EWMA, plus
`sum8` for the ablation) — and they **match the offline extractors** that built the training dataset.
The parity test passed on **10 of 10 runs** covering every attack family, strength extremes and
all BER/load conditions, and the collector **does not change the simulation** (the `.frer.csv` of
every run is byte-identical to the campaign). Remaining: Task 36 (detectors inside the collector).

## 2. Timeline

| Step | What | Result |
|---|---|---|
| Task 31 | Feature map: every offline column, formula, live INET signal, gaps | `LiveCollector/FEATURE_MAP.md` |
| Extractors | `stale_clock_ms` → largest clock-update gap inside the window; first D5/D8 version (`zone_norm.py`) | stale value no longer depends on the Sync phase (125 ms at every phase instead of 124.9 / 65 / 0.1 ms) |
| Freeze (other work stream, same day) | D5 rewritten as frozen per-run calibration, D8 = EWMA + sum8, CUSUM dropped, `stale_pdelay_ms` also largest gap, residual = mean, `low_samples` dropped | FEATURE_MAP §5b, §10 |
| Task 32 | `FrerProbeMerger` emits per-copy signals | `.frer.csv` byte-identical with the new merger |
| Task 33.1 | Collector inputs (gPTP + FRER), raw dumps | inputs identical to `.vec` / `.frer.csv` |
| P1 | Master clock interpolation like `np.interp` | offset difference 9.94 ns → 1.8e-6 ns |
| Task 33.2 | 22 FRER features | match `frer_extract.py` |
| Task 33.3 | D5/D8 (`skew_dev`, `ewma`, `sum8`) | match `zone_norm.py` (after P9, see below) |
| Task 33.4 | 18 gPTP features | match `extract_features_v2.py` |
| Task 34 | 18 gPTP cross-zone residuals | match `extract_combined.py` |
| Task 35 | Parity test, 10 runs | **PASS 10/10** |

## 3. Task 32 — FRER signal in `FrerProbeMerger`
- New `FRER/topology5/FrerCopyEvent.h`: one object per member copy (time, node, stream, member, seq,
  event). Two signals: `frerCopy` (accepted / discarded → features) and `frerTruth`
  (suppressed / delayed → labels and latency only).
- Emitted next to each CSV row; nothing is built without a listener; no random numbers used.
- Done after the campaign, in a copy of the run folder (`fyp_live/`), because `RUN_GUIDE.md`
  forbids C++ changes during a campaign.
- Check: reruns of `Combined_FrerSuppress` run 7 (p = 0.01, the only attack that uses random numbers)
  and `Combined_FrerDelay` run 0 give byte-identical `.frer.csv`.

## 4. Task 33/34 — the collector (`LiveCollector/`)
- `LiveCollector.cc/.ned`: one module, one listener at the network module.
- `LiveRing.ned`: `ZonalRingTopology` + the collector. Selected with `--network=LiveRing`, so no `.ini`
  or campaign file changes and the result file names stay the same.
- Outputs per run: `<run>.live_frer_features.csv` (25 columns), `<run>.live_gptp_features.csv`
  (36 columns), raw input dumps `<run>.live_gptp.csv` / `.live_frer.csv` (`writeRaw`).
- FRER: per zone the recent per-path arrivals, accepted/discarded events and a frame table; window
  k closes at `w1 + 1 ms` (so a frame first seen near the end still gets its second copy).
- D5/D8: per zone calibration buffer (windows starting 1.0–2.75 s), frozen at 3.0 s, then dev,
  EWMA (decays on windows without skew) and sum8.
- gPTP: per node offsets (master interpolated), pdelay, nrr, gmrr; a window closes when a master
  sample at or after its end arrives; forward fill as offline; residuals computed for all 5 zones in
  the same module at the same window close (Task 34 needs no exchange between modules).

## 5. Findings along the way
- **gPTP signal names confirmed in INET 4.7**: `gmRateRatioChanged`, `neighborRateRatioChanged`,
  `pdelayChanged` (gptp), `timeChanged` (clock).
- **Clock samples (P8):** the `.vec` records `timeChanged` with `localSignal`, i.e. only from the clock
  module itself; `clock.underlyingClock` also emits `timeChanged`, which reaches a listener on the
  clock. The collector accepts only the clock module itself.
- **Each gPTP correction gives 3 clock samples at the same time** (old, old, corrected). Syncs every
  125 ms at a fixed phase → 6 samples per node per window: `n_clock` = 6 × nodes (RR 36, RL 30,
  FR 48, FL/C 54). The earlier guess ("oscillator changes") was wrong and corrected.
- **Master clock (P1):** emits every 12.5 ms on a 10 ns tick; offline interpolates between these.
  Reading it directly differs by up to 9.94 ns → the collector interpolates like `np.interp`
  (max difference 1.8e-6 ns). Cost: a gPTP window waits for the master sample at its end.
- **pandas parser (P9):** the offline extractors read CSV times with pandas' default float parser,
  which is one last bit off on ~1.4 % of `.frer.csv` times (≤ 1.8e-15 s). Effect on the dataset:
  ~1e-9 noise in `frer_skew_dev/_ewma/_sum8`, immaterial. The collector parses exactly;
  `compare_frer.py` parses exactly by default (`--dataset-parse` shows the dataset way).
- **Zone C skew level** differs per run in some benign runs (old test data: −6.3 µs vs ~1.3 µs for a
  whole run) → reason for the per-run frozen calibration (D5).

## 6. Parity test (Task 35)
`run_parity.sh` runs 10 collector simulations; `parity_test.py` checks every run and writes
`results_parity/parity_summary.md`.

| Run | Inputs FRER | Inputs gPTP | FRER features (25) | gPTP features (36) | Campaign `.frer.csv` |
|---|---|---|---|---|---|
| Combined_Benign r4 (highest BER) | SAME | SAME | SAME | SAME | SAME |
| Combined_Benign r5 (high load) | SAME | SAME | SAME | SAME | SAME |
| Combined_Delay_20000ns r0 | SAME | SAME | SAME | SAME | SAME |
| Combined_Delay_200ns r4 | SAME | SAME | SAME | SAME | SAME |
| Combined_Drift_100 r2 | SAME | SAME | SAME | SAME | SAME |
| Combined_FrerDelay frerC_swFL 2 µs r5 | SAME | SAME | SAME | SAME | SAME |
| Combined_FrerSuppress frerC_swFR p=0.01 r4 | SAME | SAME | SAME | SAME | SAME |
| Combined_FrerSuppress frerC_swFR p=1.0 r3 | SAME | SAME | SAME | SAME | SAME |
| Combined_Starve_250ms r6 (low load) | SAME | SAME | SAME | SAME | SAME |
| Combined_Starve_4000ms r1 | SAME | SAME | SAME | SAME | SAME |

Tolerances: relative 1e-9; absolute 1e-3 for `offGM_*` (ns), 1e-6 other gPTP, 1e-9 FRER. Largest
`offGM` difference 1.4e-6 ns. Gap: the three FRER attack runs all target zone C members (other zones
were compared under benign conditions only).

## 7. Files added or changed (repo)

| Path | What |
|---|---|
| `LiveCollector/FEATURE_MAP.md` | specification (Task 31) + collector status (§12) |
| `LiveCollector/LiveCollector.cc`, `.ned` | the collector |
| `LiveCollector/LiveRing.ned` | network with the collector |
| `LiveCollector/check_raw.py` | inputs vs `.vec` / `.frer.csv`, P1 |
| `LiveCollector/compare_frer.py` | 25 FRER columns vs `frer_extract` + `zone_norm` |
| `LiveCollector/compare_gptp.py` | 36 gPTP columns vs `extract_features_v2` + residuals |
| `LiveCollector/parity_test.py`, `run_parity.sh` | Task 35 |
| `FRER/topology5/FrerCopyEvent.h`, `FrerProbeMerger.cc/.ned` | Task 32 |
| `GPTP/topology5/extract_features_v2.py` | `stale_clock_ms` = largest gap |
| `CombinedExtraction/zone_norm.py`, `RUN_GUIDE.md` §7 | D5/D8 step (later rewritten in the freeze) |
| `WorkSummary/` | this summary and the handoffs |

Commits: Task 32 + Task 33 steps 1–2; Task 33 step 3; Task 33 step 4; Task 34 / step 5; Task 35.

## 8. How to reproduce
In `~/Documents/sim/omnetpp-6.4.0/samples/fyp_live/` (copy of `fyp/` with the files above):
```bash
cd ~/Documents/sim/omnetpp-6.4.0 && source setenv
cd samples/fyp_live && source env.sh
opp_makemake -f --deep -O out -I. -I$INET/src -L$INET/src -lINET -DINET_IMPORT
make MODE=release -j8
bash run_parity.sh        # 10 runs + parity table
```

## 9. Next
- **Task 36:** trained gPTP and FRER detectors (weights + scaler) inside the collector, forward pass
  at each window close, integrity flags as rules, alert CSV; detection latency per attack and
  strength on a **new evaluation campaign** (new seeds, in-between strengths, varied attack start
  times, no attack before 3.0 s), not on the training runs.
- Optional: one FRER attack parity run in a corner zone (e.g. RR).
- Check the collector's effect on run time (with vs without `--network=LiveRing`).
