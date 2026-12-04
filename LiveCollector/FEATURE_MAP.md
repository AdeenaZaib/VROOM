# CARAZONE live collector — feature map (Task 31)

Every column the offline pipeline produces, how it is calculated, where the collector gets
the input inside OMNeT++, and what is missing. Written 4 Dec 2026 from the code at commit
`e1174d8`:

- `CombinedExtraction/extract_combined.py` (merge, gPTP residuals, labels)
- `GPTP/topology5/extract_features_v2.py` (gPTP features)
- `FRER/topology5/frer_extract.py` + `frer_streams.json` (FRER features and residuals)
- `FRER/topology5/FrerProbeMerger.cc`, `RobustGptp.cc` (our modules)

**Rule: the code wins.** Where the handoff says something different, this file follows the code
(see section 9). If an offline extractor changes, update this file before touching the collector.

---

## 1. Windowing and row identity

| | gPTP | FRER |
|---|---|---|
| Window | 0.25 s | 0.25 s |
| Step | 0.125 s | 0.125 s |
| First window start | 1.0 s (warm-up skipped) | 0.0 s |
| Window starts | `1.0 + k*0.125`, k = 0..70 | `i*0.125`, i = 0..78 |
| Last window | [9.75, 10.0) | [9.75, 10.0) |
| Windows per zone per run | 71 | 79 |
| Sample in window if | `lo <= t < hi` | `w0 <= t < w1` |

- The merge is an **inner join** on (config incl. iteration variables, repetition, zone, window start),
  so the dataset only has the 71 shared windows from 1.0 s on.
- **Collector:** use an integer window index, not accumulated floats. Compute FRER from 0 s
  (needed anyway for the previous-arrival state), but only emit/score rows with start >= 1.0 s.
- Row key for the collector output: `(run, zone, window_start)`; also write `window_end` for alerts.
- Each sample falls in two windows (50 % overlap). Easiest exact design: keep samples in
  0.125 s bins and build each window from the last two bins. Raw samples are needed anyway for
  `pdelay_p99_ns` and `offGM_slope_nsps`, so pure running sums are not enough. Volumes are small
  (gPTP ~50 samples per zone per window, FRER ~500 copies per zone per window).
- **Boundary events:** an event at exactly `t == hi` belongs to the next window. Filter by
  timestamp when closing a window; don't rely on event ordering at equal sim times.

## 2. Zones and nodes

gPTP features pool the samples of **all nodes of the zone** (end nodes, zone controller and switch).
`masterClock` is in no zone, so it is excluded.

| Zone | Nodes |
|---|---|
| FL | lidarFL, radarFL, cameraFront, cameraMirrorL, steeringECU, brakeECU, ultrasonicFront, zcFL, swFL |
| FR | lidarFR, radarFR, cameraMirrorR, powertrainECU, ultrasonicFR, headlampECU, zcFR, swFR |
| RL | lidarRL, radarRL, ultrasonicRL, zcRL, swRL |
| RR | lidarRR, radarRR, cameraRear, v2xUnit, zcRR, swRR |
| C  | infotainmentHU, instrumentCluster, cameraDriverMonitor, audioAmp, gnssReceiver, centralCompute, connectivityGateway, zcC, swC |

FRER features come from **one stream per zone**, observed at that zone's merge switch
(`frer_streams.json`, period 1 ms for all five):

| Zone | Stream | Merge switch | short member | long member |
|---|---|---|---|---|
| C  | frerC  | swC  | frerC_swFL  | frerC_swFR  |
| FL | frerFL | swFL | frerFL_swC  | frerFL_swFR |
| FR | frerFR | swFR | frerFR_swC  | frerFR_swFL |
| RL | frerRL | swRL | frerRL_swFL | frerRL_swRR |
| RR | frerRR | swRR | frerRR_swFR | frerRR_swRL |

**Collector:** zone node lists, member to (zone, path) map and stream period are module parameters
(or read `frer_streams.json` at init), not hard-coded.

## 3. Raw inputs: offline source and live source

| Input | Offline source | Live source in OMNeT++ | Status |
|---|---|---|---|
| Clock update | vector `timeChanged:vector` of `<node>.clock` (not `clock.underlyingClock`) | signal `timeChanged` of each node's `clock` module | exists, subscribe |
| Master clock time | `masterClock.clock` `timeChanged` vector, **linearly interpolated** at the node's sample time | `masterClock.clock` → `IClock::getClockTime()` at the event | exists (see parity risk P1) |
| Peer delay | `<node>.gptp` vector `pdelay:vector` (s) | signal `pdelayChanged` (simtime_t, s) | exists, subscribe |
| Neighbour rate ratio | `neighborRateRatio:vector` | signal `neighborRateRatioChanged` (double) | exists, subscribe |
| GM rate ratio | `gmRateRatio:vector` | signal `gmRateRatioChanged` (double) | exists, subscribe |
| FRER copy (accepted / discarded) | `<run>.frer.csv` rows written by `FrerProbeMerger::writeRow` | signal `frerCopy` (payload `carazone::FrerCopyEvent`) from `FrerProbeMerger` | **added in Task 32** |
| FRER ground truth (suppressed / delayed) | same CSV | signal `frerTruth` (same payload) | labels/latency only, never a feature |

Signal names **confirmed in INET 4.7** (4 Dec, `Gptp.ned` lines 64–70, `ClockBase.ned` 30–31).
Each statistic records its signal unchanged, so **subscribing to the same signal gives exactly the
same samples** as the `.vec` file, with one condition (P8):

- `timeChanged` is recorded with `source=localSignal(timeChanged)`: only emissions **by the clock
  module itself**. Signals propagate to ancestors, so a listener on `<node>.clock` also receives the
  `timeChanged` of `<node>.clock.underlyingClock`. **Accept only `source == <node>.clock`.**
- **What a node's clock emits** (checked on `results_test/Combined_Benign-#2.vec`): every gPTP
  correction gives **3 samples at the same sim time**: the old clock time twice, then the corrected
  time (`SettableClock` + `OscillatorBasedClock`). Plus one at init and one at finish. Syncs arrive every
  125 ms at a fixed phase (~16 µs after each 0.125 s mark), so each window has 2 corrections =
  **6 samples per node**: `n_clock` = 6 × nodes (RR 36, RL 30, FR 48, FL/C 54). Keep all three
  samples, including the duplicate; their order inside one time step doesn't change any formula.
- `masterClock.clock` has no correction: it emits every 12.5 ms (its RandomDriftOscillator changes),
  values on a 10 ns tick. These are the points the offline offset interpolates between (P1).
- `emitClockTimeInterval` (periodic emission) is 0 / unset in our configs: no periodic samples.

`RobustGptp` extends `Gptp`, so it emits the same signals. The gPTP side needs **no
instrumentation**: a `cIListener` subscribed from the collector is enough, and INET stays untouched.

## 4. gPTP features (18 per zone)

Unit conversions: offsets and pdelay ×1e9 (ns); rate ratios `|v − 1| × 1e6` (ppm).
`std` is the population std (ddof = 0). "pooled" = all samples of all zone nodes in the window.

| # | Column | Formula (per zone, per window) | Input | Empty / short window |
|---|---|---|---|---|
| 1 | `offGM_mean_ns` | mean of pooled offsets `o = (node_clock − master_clock) × 1e9` | clock + master | NaN → fill |
| 2 | `offGM_std_ns` | std of pooled offsets | clock + master | **NaN if n < 2** → fill (unlike the others) |
| 3 | `offGM_absmax_ns` | max `|o|` | clock + master | NaN → fill |
| 4 | `offGM_slope_nsps` | per node with ≥ 3 samples: least-squares slope of o vs t (ns/s); then **mean over those nodes** | clock + master | NaN if no node has 3 → fill |
| 5 | `pdelay_mean_ns` | mean of pooled pdelay | pdelay | NaN → fill |
| 6 | `pdelay_std_ns` | std (0.0 if n = 1) | pdelay | NaN → fill |
| 7 | `pdelay_p99_ns` | `np.percentile(p, 99)`, linear interpolation: rank `0.99·(n−1)` | pdelay | NaN → fill |
| 8 | `pdelay_max_ns` | max | pdelay | NaN → fill |
| 9 | `nrr_mean_ppm` | mean | nrr | NaN → fill |
| 10 | `nrr_std_ppm` | std (0.0 if n = 1) | nrr | NaN → fill |
| 11 | `nrr_max_ppm` | max | nrr | NaN → fill |
| 12 | `gmrr_mean_ppm` | mean | gmrr | NaN → fill |
| 13 | `gmrr_std_ppm` | std (0.0 if n = 1) | gmrr | NaN → fill |
| 14 | `gmrr_max_ppm` | max | gmrr | NaN → fill |
| 15 | `n_clock` | number of clock samples in the window, all zone nodes | clock | 0 |
| 16 | `n_pdelay` | number of pdelay samples in the window | pdelay | 0 |
| 17 | `stale_clock_ms` | **largest clock-update gap inside the window**: per node, `max(diff([lo, samples in [lo,hi), hi])) × 1000`, window edges included (no sample in the window → 250 ms); **max over nodes**. Changed 4 Dec (was time since the last sample at `hi`). | clock | see fill |
| 18 | `stale_pdelay_ms` | **largest pdelay-update gap inside the window**, same formula as `stale_clock_ms` on the pdelay samples (no sample in the window → 250 ms); max over nodes. Changed 4 Dec (D-5). Benign ≈ 100 ms (pdelay every 100 ms), ≈ 200 ms when a pdelay exchange is lost at high BER. Not "time since the last message at the end". | pdelay | see fill |

Least-squares slope (feature 4): `tc = t − mean(t)`, `slope = Σ(tc·o) / Σ(tc²)`; NaN if
`Σ(tc²) <= 1e-18`.

**Fill rules (after all windows of the run are built):**

- `offGM_*`, `pdelay_*`, `nrr_*`, `gmrr_*`: forward-fill within the zone (use the zone's last
  window value), then 0.0 if there is no earlier value. **Causal:** the collector keeps "last
  valid value" per zone and feature.
- `stale_*`: NaN → the **maximum of that column over the whole run**. Not causal. It only happens
  if no node of the zone ever produced that series, which doesn't happen in our topology. Collector:
  log an error instead of guessing.

### gPTP cross-zone residuals (18 per zone)

`<f>_xzresid = f_zone − mean(f over the other 4 zones, same window)`, for all 18 features
(counts and stale included), computed **after** filling. Needs all 5 zones' rows for the window
→ Task 34 (sibling exchange). Column order: the 18 features, then the 18 residuals in the same order.

## 5. FRER features (22 per zone)

Input: every copy at the zone's merge switch with event `accepted` or `discarded`.
`time` = when the copy reaches elimination (for a delayed copy: after the attack delay, so this is
causal). Constants: `TIMEOUT = 1 ms`, `TIMEOUT_GAP = 2 ms`, `period = 1 ms`, `W = 0.25 s`.

**Per-frame values** (one frame = one sequence number of the zone's stream):

- `t_short`, `t_long` = earliest copy of that frame on each path (NaN if never seen)
- `t_first = min(t_short, t_long)` — windows by this time
- `single` = one path missing **or** `|t_long − t_short| > TIMEOUT`
- `long_first` = `t_long < t_short` (true if short is missing and long exists)
- `skew_us = (t_long − t_short) × 1e6`, only if both exist (no time limit) — windows by `t_short`

**Per-path arrival series:** the first copy of each frame on that path, sorted by time.
Gap list = differences between consecutive arrivals (µs).

| # | Column | Formula | Windowed by | Empty value |
|---|---|---|---|---|
| 1 | `frer_n_short` | arrivals on short path in window | path arrival time | 0 |
| 2 | `frer_seqdev_short` | `n_short − W / period` (= n − 250) | — | −250 |
| 3 | `frer_cad_short_mean` | mean of gaps **ending** in the window (includes the gap from the last arrival before the window) | gap end time | 0.0 |
| 4 | `frer_cad_short_std` | std of those gaps (ddof 0) | | 0.0 |
| 5 | `frer_cad_short_max` | `max(max gap, open_gap)`; `open_gap = (w1 − last arrival in window) µs`, or **the whole window (250000 µs) if no arrival in the window** | | 250000 |
| 6–10 | `frer_n_long`, `frer_seqdev_long`, `frer_cad_long_mean`, `frer_cad_long_std`, `frer_cad_long_max` | same for the long path | | |
| 11 | `frer_single_count` | number of frames with `single` | `t_first` | 0 |
| 12 | `frer_single_frac` | mean of `single` | `t_first` | 0.0 |
| 13 | `frer_long_first_frac` | mean of `long_first` | `t_first` | 0.0 |
| 14 | `frer_n_accepted` | accepted events | event time | 0 |
| 15 | `frer_dup_ratio` | discarded events ÷ accepted events (0 if none accepted) | event time | 0.0 |
| 16 | `frer_ooo_count` | accepted seq numbers in time order: count of `diff <= 0`. Only pairs **inside** the window (the first accepted frame isn't compared with the one before the window) | event time | 0 |
| 17 | `frer_skew_mean` | mean skew_us | `t_short` | 0.0 |
| 18 | `frer_skew_std` | std (ddof 0) | `t_short` | 0.0 |
| 19 | `frer_skew_max` | max | `t_short` | 0.0 |
| 20 | `frer_skew_min` | min | `t_short` | 0.0 |
| 21 | `frer_flag_timeout` | `1 if max(cad_short_max, cad_long_max) > 2000 µs` | | |
| 22 | `frer_flag_dup_ooo` | `1 if ooo_count > 0` | | |

The column order above is the CSV order (path-1 block, path-2 block, then the rest), which is not
the `BASE` list order in the script.

`ooo_count` / `flag_dup_ooo` are integrity flags: the handoff says to use them as **rules, not
model inputs**. In current data `frer_ooo_count` is always 0.

### FRER sibling residuals (22 per zone)

`sibling_residual_<f> = f_zone − median(f over the other 4 zones, same window)`, for all 22
features, computed over every window from 0 s. In the CSV after the 22 features, in `BASE` order
(n_short, n_long, seqdev_short, seqdev_long, n_accepted, single_count, ...).
Evaluation found they add nothing for FRER → see decision D-4.

### What the collector must do differently for FRER

- **Grace period.** Whether a frame is `single` depends on the second copy arriving up to 1 ms later.
  Close each FRER window at `w1 + 1 ms`, not `w1`. Adds 1 ms of detection latency.
- **Late copies (parity risk P5).** Offline `skew` uses both copies with no time limit; with a
  1 ms grace, a copy that arrives > 1 ms late is missing from `skew_*`. It doesn't happen at the
  tested delays (≤ 2 µs) but can in theory.
- **State carried between windows:** last arrival time per path (for the first gap), per-frame
  table of the frames still open (seq → t_short, t_long), last valid values.
- Sequence numbers: ~10 000 per 10 s run, so no 16-bit wrap. Handle the wrap if runs get longer.

## 5b. Skew normalisation and trend (D5, D8) — `CombinedExtraction/zone_norm.py`

Run after extraction on the CSV (`python3 zone_norm.py --data features.csv --out features_norm.csv`).
No parameters are fitted on other runs: every (run, zone) calibrates from its own first seconds.

**Calibration (D5), per (run, zone), frozen:**
- Calibration windows: the 15 windows that **start at 1.0 … 2.75 s** (they end by 3.0 s), skipping
  windows without skew.
- `calib_median = median(frer_skew_mean)`, `calib_spread = max(1.4826 × MAD, 0.1 µs)`.
- Fixed when the 2.75 s window closes (t = 3.0 s); never updated afterwards.
- **Assumption: no attack in 1.0–3.0 s of a run.** (0–1 s is gPTP warm-up, not in the dataset.)

**Scored windows:** start ≥ 3.0 s (first decision when the 3.0 s window closes at 3.25 s).
Before that, all three columns are 0.

| Column | Formula | Window without skew* |
|---|---|---|
| `frer_skew_dev` | `(frer_skew_mean − calib_median) / calib_spread` | 0 |
| `frer_skew_ewma` (primary) | `E = 0.2·dev + 0.8·E_prev`, `E = 0` before the first scored window | dev = 0 → **decays** (`E = 0.8·E_prev`) |
| `frer_skew_sum8` (ablation) | sum of `dev` over the current and the 7 previous **scored** windows | adds 0 |

\* no frame seen on both paths (`skew_mean = skew_min = skew_max = 0`). Never happens in benign
windows; ~15 % of FRER-attacked windows (suppression), at most 15 in a row.

- All three are **signed**: positive = long path later than usual, negative = short path later.
  The model gets the signed values; **threshold rules use the absolute value**.
- Collector state per zone: calibration buffer (15 values), `calib_median/spread`, `E`, last 8 `dev`.
  Windows overlap, so each frame enters two consecutive updates, exactly as offline.
- Why: in 13 of 322 runs zone C sits at −1 … −12 µs skew for the whole run with no attack (random
  traffic phase), so a fixed value per zone fails. A rolling 2 s median learns a 2 s attack as
  normal (at 2 µs only 15 % of 5–6 s windows detected vs 91 % frozen). Standard CUSUM detects
  fewer weak delays and recovers more slowly, so it was dropped. Evidence:
  `LiveCollector/eval/baseline_compare.py`, `heldout_eval.py`.

**Single-feature check** (`eval/heldout_eval.py`; thresholds from training runs only, 5 folds by
run, 99th percentile of |feature| over benign windows; 140 FRER delay runs). Supports the feature
choice only; it is **not** the detector result.

| Delay | EWMA: runs detected / 5–6 s windows | sum8 | dev alone |
|---|---|---|---|
| 0.25 µs | 34 % / 20 % | 31 % / 19 % | 23 % / 3 % |
| 0.5 µs | 71 % / 58 % | 66 % / 59 % | 60 % / 25 % |
| 1 µs | 94 % / 88 % | 94 % / 89 % | 83 % / 58 % |
| 2 µs | 100 % / 99 % | 100 % / 99 % | 94 % / 89 % |
| Benign (run, zone) with ≥ 1 alarm, 3–10 s | 10.4 % | 9.2 % | 17.8 % |
| The odd zone C runs with ≥ 1 alarm | 1 of 11 | 0 of 11 | 0 of 11 |

## 6. Labels (only for latency reporting, not computed by the collector)

| | Rule |
|---|---|
| gPTP | zone is affected (drift/delay → RR; starvation → FL, RL) **and** window overlaps `[start, end + post]` by ≥ 0.125 s (50 %). `post` = 0.5 s for starvation, 0 otherwise. Drift 0–10 s, delay from 5.0 s, starvation from 5.0625 s. |
| FRER | target zone **and** the window contains at least one ground-truth `suppressed` / `delayed` event. **Not** a 50 % rule. Attacks 4–6 s. |

For the latency figures, define "attack start" per class from these same times.

## 7. Missing and instrumentation (Task 32)

| Item | Needed for | Action |
|---|---|---|
| FRER per-copy event inside the simulation | all 22 FRER features | **Done (Task 32, 4 Dec).** `FrerProbeMerger` emits `frerCopy` (accepted / discarded) and `frerTruth` (suppressed / delayed) next to each `writeRow`, payload `FrerCopyEvent.h` (time, node, stream, member, seq, event; zone/path via `frer_streams.json`). Nothing is built without a listener; no RNG use. Check passed: `fyp_live` reruns of `Combined_FrerSuppress` run 7 (p = 0.01) and `Combined_FrerDelay` run 0 give byte-identical `.frer.csv`. |
| Master clock reference | `offGM_*` | No instrumentation: collector looks up `masterClock.clock` and calls `getClockTime()`. |
| gPTP signals | gPTP features | None: subscribe to `timeChanged`, `pdelayChanged`, `neighborRateRatioChanged`, `gmRateRatioChanged`. |
| Zone / member / period tables | both | Collector parameters or read `frer_streams.json`. |
| `low_samples` flag | handoff only | **Dropped (D-3).** |
| Skew normalisation (`frer_skew_dev`) | D5 | Section 5b. Calibrated live from the run's own 1.0–3.0 s; no file to load. |
| EWMA / sum8 of skew deviation | D8 | Section 5b. Collector keeps E and the last 8 dev per zone. |

## 8. Parity risks (Task 35)

| ID | Risk | Mitigation |
|---|---|---|
| P1 | Offline master time is interpolated (np.interp) between its `timeChanged` samples (every 12.5 ms, 10 ns tick); reading `getClockTime()` directly differs by up to ~10 ns (measured: max 9.94 ns, median 2.79 ns). | **Decided (4 Dec): reproduce the offline method.** The collector holds each node clock sample until the next master sample (≤ 12.5 ms) and interpolates with numpy's formula, so `offGM_*` match exactly. Consequence: a gPTP window can only close once a master sample at or after its end has arrived (≤ 12.5 ms extra latency). |
| P2 | Events at exactly the window boundary | Filter by timestamp, `t < hi`. |
| P3 | `np.percentile` method | Use linear interpolation at rank `0.99·(n−1)`. |
| P4 | std definitions | ddof = 0 everywhere; `offGM_std` NaN for n < 2, the others 0.0 for n = 1. |
| P5 | FRER copies > 1 ms late | See section 5. |
| P6 | Fill state | Forward-fill per zone, starting at the first window of the run. |
| P8 | `timeChanged` from `clock.underlyingClock` also reaches a listener on `clock` (signal propagation) but is **not** in the `.vec` (`localSignal`) | Accept a `timeChanged` only if its source is the node's `clock` module. |
| P9 | The offline extractors read CSVs with pandas' default float parser, which is not correctly rounded: ~1.4 % of `.frer.csv` time stamps are one last bit off (≤ 1.8e-15 s). The collector parses exactly. Effect on the dataset: skew-derived columns carry ~1e-9 noise (`frer_skew_dev`, `_ewma`, `_sum8`), immaterial for the model. | Parity test parses the offline side exactly (`compare_frer.py` default, `float_precision="round_trip"`); `--dataset-parse` shows the dataset-parser difference. |
| P7 | Reference CSV is stale | `CombinedExtraction/test_features.csv` was made before the latest pipeline changes (no `ber`, `load_us`, `frer_label`, `target_path`). Regenerate it with the current `extract_combined.py` on the parity run first. |

## 9. Handoff vs code

| Handoff says | Code does (this map follows the code) |
|---|---|
| gPTP window 0.25 or 0.5 s | 0.25 s, step 0.125 s, from 1.0 s (71 windows) |
| FRER windows aligned with gPTP | FRER from 0 s; the merge keeps only the shared windows from 1.0 s |
| gPTP residual = zone − median of other zones | `_xzresid` = zone − **mean** of other 4 zones |
| FRER uses no cross-zone residuals | `sibling_residual_frer_*` (median) are in the CSV |
| gPTP features: offGM, pdelay, gmrr (mean/std/min/max/slope), n | also `nrr_*`, `n_pdelay`, `stale_clock_ms`, `stale_pdelay_ms`; `offGM_slope` but no `min` anywhere |
| Window label: attack ≥ 50 % of the window | true for gPTP; FRER labels any window with a ground-truth event |
| `low_samples` flag in the collector | not in the offline code |
| Stats per node, then aggregated to the zone | samples of all zone nodes are pooled (slope is the exception: per node, then mean) |

## 10. Decisions (4 Dec 2026)

| | Decision | Reason |
|---|---|---|
| `stale_clock_ms` | largest gap inside the window | the old value depended on the Sync phase per seed |
| D-2 | gPTP residual stays **zone − mean** of the other 4 zones | comparable with Iteration 03. Median is a **sensitivity check in the evaluation only** (`eval/residual_median.py`), not in the dataset |
| D-3 | `low_samples` **dropped** | `n_clock` (pooled, benign 30–54) and `stale_clock_ms` = 250 carry it; a pooled count of 1 practically never occurs. Per-node starvation would need a new per-node feature, if ever |
| D-4 | `sibling_residual_frer_*` **kept in the CSV, not used** by the FRER model or the collector | no benefit in evaluation |
| D-5 | `stale_pdelay_ms` → largest gap inside the window | same phase problem as stale_clock |
| D-6 / D5 | frozen per-run calibration on 1.0–3.0 s | zone C level differs per run (13/322 runs) |
| D8 | EWMA (primary) + sum8 (ablation); CUSUM dropped | section 5b |
| D6 | `frer_ooo_count`, `frer_flag_dup_ooo` **rules only**, not model inputs | integrity checks, always 0 in our data |

**Parity rule:** the parity test (Task 35) covers the **model input columns** (section 11), plus
the two integrity flags used as rules. Columns that no model uses are not required to match.

Task 32 done (4 Dec). **Tasks 33–35 done (4 Dec):** the collector (`LiveCollector.cc`, network
`LiveRing`, run with `--network=LiveRing`) computes all model inputs live — see section 12.

## 11. Column count and model inputs

| Group | In the CSV | gPTP model | FRER model |
|---|---|---|---|
| gPTP features | 18 | 18 | – |
| gPTP residuals `_xzresid` (mean) | 18 | 18 | – |
| FRER features `frer_*` | 22 | – | 20 (all except `frer_ooo_count`, `frer_flag_dup_ooo`) |
| FRER residuals `sibling_residual_frer_*` | 22 | – | – (D-4) |
| D5 / D8 (`zone_norm.py`) | 3 | – | `frer_skew_dev`, `frer_skew_ewma` (+ `frer_skew_sum8` in the ablation) |
| **Total** | **83** | **36** | **22** (23 with sum8) |

The collector must compute the 36 + 22 (+1) model inputs and the two integrity flags.

## 12. Live collector status (4 Dec 2026)

Files (`LiveCollector/`): `LiveCollector.cc/.ned`, `LiveRing.ned`, plus `FRER/topology5/FrerCopyEvent.h`
and the `FrerProbeMerger` signals (Task 32). Build in `fyp_live/` (copy of `fyp/`), run with
`--network=LiveRing`; outputs per run in the result dir:

| File | Content |
|---|---|
| `<run>.live_frer_features.csv` | per zone and window from 1.0 s: 22 `frer_*` + `frer_skew_dev`, `frer_skew_ewma`, `frer_skew_sum8` |
| `<run>.live_gptp_features.csv` | per zone and window from 1.0 s: 18 gPTP features + 18 `_xzresid` |
| `<run>.live_gptp.csv`, `<run>.live_frer.csv` | raw inputs (parity checks only; `writeRaw = false` to switch off) |

How it works (details in the code header):
- One listener at the network; `timeChanged` only from the zone nodes' own `clock` (P8) and the master.
- Master time interpolated like `np.interp` (P1): a clock sample waits ≤ 12.5 ms for the next master
  sample; a gPTP window closes when a master sample at or after its end arrives.
- FRER window k closes at `w1 + 1 ms` (self-message); windows ending at the run end close in `finish()`.
- D5/D8 per zone in the collector (frozen calibration 1.0–3.0 s, scoring from 3.0 s).
- gPTP residuals: all 5 zones in the same module at the same window close (Task 34, no exchange).
- No RNG use, no effect on the simulation: `.frer.csv` byte-identical to the campaign in every test.

**Parity test (Task 35, `run_parity.sh` + `parity_test.py`): PASS, 10 of 10 runs SAME in every check**
(inputs FRER, inputs gPTP, 25 FRER columns, 36 gPTP columns, campaign `.frer.csv`):
Benign r4 (highest BER) and r5 (high load), Drift 100 ppm r2, gPTP Delay 200 ns r4 and 20000 ns r0,
Starve 250 ms r6 and 4000 ms r1, FRER suppression p = 0.01 r4 and p = 1.0 r3, FRER delay 2 µs r5.
Tolerances: relative 1e-9, absolute 1e-3 (offGM, ns) / 1e-6 (others) / 1e-9 (FRER); largest offGM
difference 1.4e-6 ns. Gap: all three FRER attack runs target zone C members (other zones benign).

Scripts: `check_raw.py` (inputs), `compare_frer.py` (FRER, exact parsing per P9),
`compare_gptp.py` (gPTP + residuals, needs `opp_scavetool`), `parity_test.py` (all, one table),
`run_parity.sh` (the 10 runs + test).

Next: **Task 36** — load the trained detectors (36 gPTP / 22 FRER inputs), forward pass in C++ at
each window close, alerts (zone, protocol, class, window end, confidence) and latency. Needs the
trained model and its scaler. Run it on a new evaluation campaign (new seeds, in-between strengths,
varied attack start times; no attack before 3.0 s), not on the training runs.

