# Work summary — 4 Dec 2026: combined campaign, dataset and feature freeze

CARAZONE / VROOM. The data side of 4 Dec: how the combined gPTP + FRER campaign was set up and run,
what the dataset contains, what was found in it, and how the final feature definitions were chosen.
The collector side of the same day is in `WORK_SUMMARY_2026-12-04.md`. The specification of every
feature is `LiveCollector/FEATURE_MAP.md`.

## 1. Result in one paragraph
322 simulations (OMNeT++ 6.4.0, INET 4.7.0, 5-zone TSN ring, 10 s each) were run with gPTP and
FRER active together, covering benign traffic, three gPTP attacks (drift, asymmetric delay,
Sync starvation) and two FRER attacks (frame suppression, delay injection), each under 7 BER/load
conditions. Feature extraction gives **114,310 windows** (322 runs × 5 zones × 71 windows of
0.25 s, step 0.125 s) with 18 gPTP features + 18 cross-zone residuals and 22 FRER features + 3 skew
trend features. Inspecting the data led to four definition changes (stale features, per-run skew
calibration, EWMA instead of CUSUM) and a documented set of decisions; the features were then
frozen, and the live collector reproduces them exactly (parity test, other summary).

## 2. Campaign design
- Pipeline: `CombinedExtraction/combined.ini` (configs), `run_combined.py` (batch runner, skips
  finished runs, `--configs` for batches), `extract_combined.py` (gPTP + FRER extraction and merge),
  `zone_norm.py` (D5/D8). How to run: `CombinedExtraction/RUN_GUIDE.md`.
- **7 conditions per config** (repetition = condition; each config has its own `seed-set` offset):

  | Repetition | BER | Cross-traffic mean inter-arrival |
  |---|---|---|
  | 0 | 1e-10 | 150 µs |
  | 1 | 1e-9 | 150 µs |
  | 2 | 1e-8 | 150 µs |
  | 3 | 1e-7 | 150 µs |
  | 4 | 5e-7 | 150 µs |
  | 5 | 1e-8 | 300 µs (low load) |
  | 6 | 1e-8 | 75 µs (high load) |

- **Configs (322 runs):**

  | Config | Runs | Attack | Labelled zone(s), time |
  |---|---|---|---|
  | `Combined_Benign` | 7 | none | — |
  | `Combined_Drift_{100,200,500,1000,2000}` (ppm) | 35 | clock drift on lidarRR | RR, whole run |
  | `Combined_Delay_{200,500,1000,5000,20000}ns` | 35 | asymmetric link delay on lidarRR | RR, from 5 s |
  | `Combined_Starve_{250,500,1000,2000,4000}ms` | 35 | swFL drops Sync/FollowUp on its slave port (`RobustGptp`), no link cut | FL, RL, from 5.0625 s (+0.5 s recovery) |
  | `Combined_FrerSuppress` | 70 | 5 members (one per stream: C long, FL short, FR long, RL short, RR long) × p {1.0, 0.01} | target zone, 4–6 s |
  | `Combined_FrerDelay` | 140 | the other 5 members × {0.25, 0.5, 1, 2} µs | target zone, 4–6 s |

- **Reduced from 602 to 322 runs** (FRER sweeps were 490 of 602): one member per stream per FRER
  config, complementary sets so all 10 members (every zone, short and long path) are still attacked;
  p = 0.2 dropped (p = 1 and p = 0.01 keep both ends); all 4 delays kept. gPTP/benign configs
  unchanged (the 7 repetitions are the conditions). Implemented with a `constraint =` line, because
  OMNeT++ forbids redefining the inherited `${member}` iteration variable.

## 3. Running it
- Fresh run folder `~/Documents/sim/omnetpp-6.4.0/samples/fyp` built from the repo (layout in
  `RUN_GUIDE.md` §3), executable `fyp`.
- Checks before the campaign: `-q numruns` per config (70 / 140), dry run (322), member list per
  FRER config.
- **Mini test** (5 runs: Benign, Drift 500, Starve 1000 ms, FrerSuppress frerC_swFR p=1, FrerDelay
  frerRR_swRL 0.5 µs): 1,775 rows; starvation dropped 16 messages at swFL (8 Sync + 8 FollowUp in 1 s),
  labels only in FL/RL, no FRER loss in FL/FR/RL; FRER labels only in the target zone, 17 windows
  each, `frer_label` / `target_path` correct.
- All 322 runs ran on one laptop in 4+1 batches (~25 min per 42 runs with `--jobs 4`), 0 failures.
  The planned split between two laptops was not needed; `RUN_GUIDE.md` still documents it.
- Fixes on the way: zsh does not word-split `$R` (use a shell function); `extract_combined.py` now
  prefers `frer/frer_extract.py` and prints the extractor paths (a stale root copy had been picked
  up on the second laptop).

## 4. Dataset (`features_norm.csv`, not in git, 144 MB)
- 114,310 rows × 105 columns; every run 355 rows (5 zones × 71 windows from 1.0 s).
- Labels (`attack_label`): benign 105,762 (92.5 %), gPTP delay 1,400, drift 2,485,
  starvation 1,148, FRER redundancy 3,515 (≤ 3,570 possible; at p = 0.01 a few windows get no hit).
  Sub-labels `frer_label` (suppression / delay) and `target_path` (short / long).
- Strong class imbalance by design (attacks hit 1–2 of 5 zones for part of a run): report macro-F1
  and per-class recall, weight or oversample only in training folds, split by run, never balance the
  test set.
- Empty values only in 3 information columns (empty by design for non-FRER runs).

## 5. Findings in the data
1. **Old `stale_clock_ms` depended on the seed.** Defined as "time since the last clock update at the
   window end", with a 125 ms step equal to the Sync interval it only encoded the Sync phase
   (124.97 ms vs 0.05 ms in benign windows of different seeds). Now: largest update gap inside the
   window → 125 ms benign at every phase, 250 ms during starvation. `stale_pdelay_ms` had the same
   problem and was changed the same way (benign 100 ms, 200 ms when a pdelay exchange is lost).
2. **At high BER a lost Sync gives 250 ms benign** (up to 0.6 % of benign windows at 5e-7), so a single
   250 ms value is not proof of starvation.
3. **Drift is visible in the rate ratios, not the offset**: gPTP keeps correcting the offset; 500 ppm
   on lidarRR shows as `gmrr_mean_ppm` ≈ 133 vs 29 benign in RR.
4. **Zone C skew level differs per run.** In **13 of 322 runs** zone C's FRER skew is −1 to −12 µs for
   the whole run (long copy first in 100 % of frames) instead of +1.3 µs, already before any attack;
   any config and condition, never in the other zones. Most likely the random traffic phase makes
   frerC's short-path frames queue behind another periodic flow on swFL→swC. This shift is larger
   than the FRER delay attacks (0.25–2 µs), so a fixed per-zone baseline would flag these runs.
5. **FRER sibling residuals add nothing** (FRER disturbances are zone-local) — earlier evaluation, kept.

## 6. Choosing the skew normalisation and trend (D5, D8)
Evaluated single features on the 140 FRER delay runs (`LiveCollector/eval/`); threshold = 99th
percentile of |feature| over benign windows of **training runs only** (5 folds by run), scored on
held-out runs.

- **Rolling baseline rejected:** a 2 s rolling median learns a 2 s attack as normal — at 2 µs only
  15 % of 5–6 s windows still detected vs 91 % with a frozen baseline.
- **Frozen per-run calibration chosen:** each (run, zone) calibrates from its own windows starting
  1.0–2.75 s (data 1.0–3.0 s), median and max(1.4826·MAD, 0.1 µs), then frozen. Fixes zone C: the odd
  runs alarm no more than normal runs.
- **Trend:** EWMA (λ = 0.2, decays in windows without skew) primary, sum of the last 8 deviations as
  ablation; standard CUSUM dropped (fewer weak attacks detected, slow recovery, more false alarms in
  the odd zone C runs).

| Delay | EWMA: runs detected / 5–6 s windows | sum8 | dev alone |
|---|---|---|---|
| 0.25 µs | 34 % / 20 % | 31 % / 19 % | 23 % / 3 % |
| 0.5 µs | 71 % / 58 % | 66 % / 59 % | 60 % / 25 % |
| 1 µs | 94 % / 88 % | 94 % / 89 % | 83 % / 58 % |
| 2 µs | 100 % / 99 % | 100 % / 99 % | 94 % / 89 % |
| Benign (run, zone) with ≥ 1 alarm (3–10 s) | 10.4 % | 9.2 % | 17.8 % |
| Odd zone C runs with ≥ 1 alarm | 1 of 11 | 0 of 11 | 0 of 11 |

These are single-feature numbers that support the feature choice; they are **not** detector
results. A 1 % per-window threshold still gives ~10 % of benign run-zones at least one alarm, so the
trained model and any persistence rule must be measured on held-out runs (overlapping windows: two
consecutive alarms are not independent).

## 7. Decisions (feature freeze)

| | Decision | Reason |
|---|---|---|
| stale_clock / stale_pdelay | largest gap inside the window | old value depended on message phase |
| D-2 | gPTP residual = zone − **mean** of other 4 zones | comparable with Iteration 03; median only as a sensitivity check in evaluation (`eval/residual_median.py`) |
| D-3 | `low_samples` dropped | `n_clock` (pooled, benign 30–54) and stale_clock = 250 carry it |
| D-4 | FRER sibling residuals kept in the CSV, not used | no benefit |
| D5 | frozen per-run calibration on 1.0–3.0 s | zone C level differs per run |
| D8 | signed EWMA primary, sum8 ablation, CUSUM dropped | section 6 |
| D6 | `frer_ooo_count`, `frer_flag_dup_ooo` are rules, not model inputs | integrity checks, always 0 here |
| Alarm direction | features signed (sign = which path is late), threshold rules on absolute value | |

**Model inputs:** gPTP detector 36 (18 + 18 `_xzresid`); FRER detector 22 (20 `frer_*` without the
2 integrity flags + `frer_skew_dev` + `frer_skew_ewma`; + `frer_skew_sum8` in the ablation).

## 8. Assumptions and limitations (for the report)
- No attack in the first 3 s of a run (0–1 s gPTP warm-up, 1–3 s skew calibration).
- An attack present from the start, or a traffic change during a run, is not covered by the frozen
  calibration.
- 0.25 µs FRER delay is at the edge of detectability (~1/3 of runs with one feature).
- Training runs only: all attacks start at fixed times (FRER 4 s, gPTP delay 5 s, starvation
  5.0625 s) with one victim per gPTP attack (lidarRR / swFL); latency must be measured on a new
  evaluation campaign with varied start times, new seeds and in-between strengths.
- Evaluation split: "seed" in the dataset is the repetition = the BER/load condition; leave-one-seed-out
  means leave-one-condition-out (harder) — state which split is used.

## 9. How to reproduce
```bash
cd ~/Documents/sim/omnetpp-6.4.0 && source setenv
cd samples/fyp && source env.sh
caffeinate -i python3 run_combined.py --jobs 4          # all 322 runs (or --configs ... per batch)
python3 extract_combined.py --results results --out features.csv
python3 zone_norm.py --data features.csv --out features_norm.csv
python3 ~/Documents/VROOM/LiveCollector/eval/heldout_eval.py features_norm.csv ~/Documents/VROOM/CombinedExtraction
```

## 10. Next
- Train and evaluate the gPTP and FRER detectors on `features_norm.csv` (run-held-out; macro-F1,
  per-class / per-strength / per-condition recall, false alarms per run; D-2 median and sum8 as
  ablations).
- Task 36: trained detectors inside the collector, alerts and latency on a new evaluation campaign.
