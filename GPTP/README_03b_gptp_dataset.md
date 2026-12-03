# FYP26-113-VROOM — Work package 03b: gPTP dataset (Tasks 1–7)

Federated IDS for an automotive TSN zonal architecture. This README records, for each
finished task of work package 03b: **what it was, how it was done, the commands and file
changes, and the results** to quote in the report.

Stack: OMNeT++ 6.4.0 + INET 4.7.0, project folder `samples/fyp` (originally `samples/ring`),
5-zone ring (FL, FR, RL, RR, C), gPTP grandmaster `masterClock` attached to `swC`.

---

## 0. Status

| # | Task | Status | Main artefact |
|---|---|---|---|
| 1 | Add SyncStarvation as its own class | Done (by you) | label column in `extract_features.py` |
| 2 | Label scheme: drift and delay separate | Done (by you) | mapping in `extract_features.py`, stated in report |
| 3 | DEF-02 traffic profile per zone | Done | `DEF-02_profiles.md` |
| 4 | Implement DEF-02 in the ring `.ini` | Done, 5/5 seeds pass | `gen_topology.py` (`FLOWS`), `check_benign.py` |
| 5 | Non-IID check across zones | Done (see caveats) | `noniid_check.py`, `extract_benign_windows.py`, `noniid_results_*.csv` |
| 6 | Intensity levels for the sweep | Done | `gen_sweeps.py`, `sweeps.ini`, `sweep_levels.csv` |
| 7 | Fix the seed list | Done (seeds 0–4) | `repeat = 5` in `Baseline` and all sweep configs |
| 8–13 | Batch run, features, detector, plots, ablation | Not started | — |

### File inventory (all in `samples/fyp/`)

| File | Role |
|---|---|
| `gen_topology.py` | Single source of truth: topology, gPTP, benign traffic (`FLOWS`), recording. Generates `omnetpp.ini` + `ZonalRingTopology.ned` |
| `attacks.ini` | `include omnetpp.ini`, original attack configs, and (last line) `include sweeps.ini` |
| `gen_sweeps.py` | Generates `sweeps.ini` and `sweep_levels.csv` (Task 6) |
| `sweeps.ini`, `sweep_levels.csv` | 15 attack×intensity configs; mapping config → attack_type/intensity/start/end/victim |
| `check_benign.py` | Behavioural check of a benign run (Task 4 acceptance) |
| `extract_benign_windows.py` | Per-zone windowed features from `.vec` files (benign prototype; Task 9 will extend) |
| `noniid_check.py` | KS / Wasserstein non-IID check (Task 5) |
| `sanity_sweep.py` | Before/after check that an attack changes the victim's gPTP signals |
| `DEF-02_profiles.md` | Written traffic profiles (Task 3 deliverable) |

### Environment (every new terminal)

```bash
cd ~/omnetpp-6.4.0 && source setenv
export INET=~/omnetpp-6.4.0/samples/inet-4.7.0
cd samples/fyp
pip install pandas numpy scipy      # once, inside the .venv
```

Run one config (single seed) and five seeds in parallel:

```bash
opp_run_release -u Cmdenv -c Baseline -r 0 \
  -n .:$INET/src -l $INET/src/INET --cmdenv-log-level=warn attacks.ini

seq 0 4 | xargs -P 5 -I{} sh -c 'opp_run_release -u Cmdenv -c Baseline -r {} \
  -n .:$INET/src -l $INET/src/INET --cmdenv-log-level=warn attacks.ini > log_{}.txt 2>&1'
```

Results: `results/<Config>-#<seed>.sca` / `.vec`.

---

## Tasks 1–2 — Label scheme (done by you)

- Label column holds four classes: `benign`, `delay`, `drift`, `starvation` (multiclass, not binary).
- SyncStarvation is its own class; drift and delay are kept separate.
- Mapping is defined **once** in `extract_features.py` and must be stated in the report.

> Fill in: location of the mapping dict, and the exact config → class mapping you used.

Suggested mapping for the new sweep configs (matches `sweep_levels.csv`):

| Config family | `attack_type` |
|---|---|
| `Baseline` | benign |
| `Gptp_Drift_<ppm>` | drift |
| `Gptp_Delay_<ns>ns` | delay |
| `Gptp_Starve_<ms>ms` | starvation |

---

## Task 3 — DEF-02 traffic profile per zone

**What:** a written profile (streams, rates, frame sizes) per zone, deliberately different in
density and diversity, so zones are non-IID for the federated clients.

**How:** read the topology and `gen_topology.py`, assigned each device a stream type
(camera/lidar heavy, radar medium, control small, ultrasonic/GNSS sparse, infotainment/OTA
bursty), computed Mbps = size × 8 / period, and checked no link saturates. Written in
`DEF-02_profiles.md`.

**Result (summary table):**

| Zone | #flows | distinct (size, period) | distinct sizes | stochastic flows | payload Mbps | Density | Diversity |
|---|---|---|---|---|---|---|---|
| FL | 7 | 6 | 4 | 0 | 80.3 | very high | high |
| FR | 3 | 2 | 2 | 0 | 39.2 | high | low |
| RR | 4 | 3 | 3 | 1 | 21.4 | medium | medium |
| C | 6 | 6 | 6 | 2 | 8.1 | low | high (bursty) |
| RL | 3 | 3 | 3 | 0 | 2.2 | very low | low |

Density spans ~36×. Largest leaf-link load: 38.4 Mbps on a 1 Gbps link (cameraFront).
All flows go to `centralCompute`, one sink port per flow (1000–1022, 23 flows).

**Design changes vs. the earlier `FLOWS`:** `lidarRL` 500 µs → 5 ms (RL becomes the sparsest
zone); `v2xUnit` periodic 2 ms → exponential(4 ms); silent devices now send traffic;
`brakeECU` (port 1000, FRER-protected) and `powertrainECU` (1002) unchanged.

---

## Task 4 — Implement DEF-02 in the ring `.ini`

**What:** a benign run with the new profiles must pass the ring's behavioural checks.

**How / changes in `gen_topology.py`:**
1. Replaced the `FLOWS` list with the 23 DEF-02 flows (`"exponential(4ms)"` etc. pass straight
   through as the `productionInterval`).
2. Optional: one line in the source branch of the INI emission loop,
   `source.initialProductionOffset = uniform(0ms, 1ms)`, so seeds also change traffic phase.

```bash
python3 gen_topology.py                 # prints OK ... flows=23
opp_run_release -u Cmdenv -c Baseline ... attacks.ini
python3 check_benign.py "results/Baseline-#0.sca" omnetpp.ini
```

`check_benign.py` compares packets received per flow with sim_time/period (periodic: ±max(3 %, 2 pkts);
exponential: ±4σ) and checks that gPTP vectors (`pdelay`, `gmRateRatio`, `neighborRateRatio`) exist.

**Result:** `RESULT: PASS` for all 5 seeds (`Baseline-#0 … #4`).

---

## Task 5 — Non-IID check

**What:** show per-zone benign feature distributions differ measurably (KS / Wasserstein) with a short table.

### 5a. Problem found: offset was measuring the grandmaster's drift

The old offset (`clock_time − simulation_time`) mostly measures the random drift of the
grandmaster itself, which every node inherits. It varies by seed and grows with run length.
Fix: **GM-relative offset** `offGM = node_clock − masterClock_clock` (master interpolated onto the node's sample times).

| Run | \|clock − simtime\| last 1 s | \|offGM\| last 1 s |
|---|---|---|
| Baseline-#0 | 75.8 µs | 78 ns |
| Baseline-#1 | 68.5 µs | 87 ns |
| Baseline-#2 | 73.7 µs | 106 ns |
| Baseline-#3 | 24.1 µs | 91 ns |
| Baseline-#4 | 120.8 µs | 171 ns |

Use `offGM_*` features; **do not use** the sim-time-referenced offset/slope features
(`ctrl_mean_offset`, `ctrl_drift_slope`) in the dataset.

### 5b. Problem found: pdelay too sparse

Default gPTP Pdelay interval is 1 s, so 100 ms windows were mostly empty (358 of ~450 rows had data).
Changes:
- `gen_topology.py`, in the INI block after `**.referenceClock = "masterClock.clock"`:
  `**.gptp.pdelayInterval = 100ms`
- `extract_benign_windows.py`: `WINDOW = 0.5` (500 ms), `WARMUP = 1.0` (skip gPTP convergence).
- RankWarning fixed with a centred polyfit: `np.polyfit(go.t - go.t.mean(), go.v, 1)`.

Design decision for the report: *Pdelay interval 100 ms (default 1 s) so Pdelay-based features, including the asymmetric-delay signature, are densely sampled for 500 ms windows; 1 s warm-up excluded.*

### 5c. How it was run

```bash
python3 extract_benign_windows.py "results/Baseline-#*.vec"      # -> benign_features.csv (450 rows)
python3 noniid_check.py benign_features.csv \
  --features pdelay_mean_ns pdelay_std_ns pdelay_p99_ns nrr_dev_mean_ppm offGM_std_ns
```

Zone sample = all gPTP modules of the zone's devices plus its zone switch, pooled per window.
Output: 450 rows = 5 zones × 5 seeds × 18 windows (90 rows per zone, every window populated).
The script also measures the **within-zone cross-seed distance** as a null, because KS p-values
are ~0 for any difference at this sample size.

### 5d. Results (benign, 5 seeds, 500 ms windows)

| Feature | between-zone W | within-zone (seed) W | ratio | min pair W |
|---|---|---|---|---|
| pdelay_std_ns | 0.778 | 0.204 | **3.82** | 0.147 |
| pdelay_p99_ns | 0.541 | 0.173 | **3.13** | 0.028 |
| pdelay_mean_ns | 0.842 | 0.381 | **2.21** | 0.263 |
| nrr_dev_mean_ppm | 0.562 | 0.954 | 0.59 | 0.267 |
| offGM_std_ns | 0.044 | 0.312 | 0.14 | 0.031 |

Pairwise, `pdelay_std_ns` (W = IQR-normalised Wasserstein):

| Pair | KS D | W |
|---|---|---|
| C–FL | 0.567 | 0.233 |
| C–FR | 0.600 | 0.219 |
| C–RL | 1.000 | 1.447 |
| C–RR | 1.000 | 0.989 |
| FL–FR | 0.367 | 0.147 |
| FL–RL | 1.000 | 1.374 |
| FL–RR | 1.000 | 0.916 |
| FR–RL | 1.000 | 1.228 |
| FR–RR | 1.000 | 0.770 |
| RL–RR | 0.956 | 0.458 |

**Interpretation (state as heuristic):** ratio > 2 for the three `pdelay` features means zones
differ more than seeds do → non-IID evidence. RL and RR are clearly separated from the rest.
FL, FR and C are close to each other. `nrr_dev_mean` and `offGM_std` are seed-noise dominated:
they are attack features, not zone fingerprints.

**Caveats for the report:**
1. Data supports "RL and RR differ from the others", not "all five zones are mutually distinct".
2. The grouping does not follow the density ranking (C is light but resembles FL/FR); gPTP tree
   depth (FL/FR/C near the root, RL/RR leaves) may be shaping the features. *Hypothesis, not proven.*
3. Only 5 seeds. All traffic flows upstream to `centralCompute`, so leaf devices see little
   application traffic; Pdelay is affected mainly on loaded uplinks and on sensors queueing
   behind their own frames.
4. Rule of thumb ratio > 2 is a heuristic.

---

## Task 6 — Intensity levels for the sweep

**What:** the same attack at several strengths so Task 11 can plot macro-F1 vs intensity.

**How:** `gen_sweeps.py` writes 15 explicit configs (`sweeps.ini`) plus `sweep_levels.csv`;
`include sweeps.ini` added once at the end of `attacks.ini`; each config has `repeat = 5`.

```bash
python3 gen_sweeps.py
grep -c "^\[Config" sweeps.ini          # 15
```

| Attack | Levels | Victim / mechanism | Start |
|---|---|---|---|
| Drift | 2000, 1000, 500, 200, 100 ppm | `lidarRR`, `ConstantDriftOscillator` | whole run |
| Delay | 20000, 5000, 1000, 500, 200 ns | extra one-way delay on `lidarRR→swRR` (`ethg$o[0]`) | t = 5 s |
| Starvation | 4000, 2000, 1000, 500, 250 ms outage | `swC→swFL` (`ethg$o[0]`) `disabled=true`, then re-enabled | t = 5.0625 s |

Config names: `Gptp_Drift_<ppm>`, `Gptp_Delay_<ns>ns`, `Gptp_Starve_<ms>ms`.

**Rationale:** benign wander is ±100 ppm, so 100 ppm drift should be near chance. Servo offset
≈ delay/2 and benign offset noise is ~100–170 ns, so 200 ns delay is near the noise floor.
Starvation strength = outage length.

**Starvation timing:** start/end are mid-Sync-interval (Sync interval 125 ms → k·125 ms + 62.5 ms),
so the link never toggles between a Sync and its FollowUp.

**Rejected design (record in report):** partial frame loss via the channel `per` parameter
crashes INET's gPTP (segfault in `Gptp::processFollowUp` — a FollowUp arriving without its Sync).

### Sanity results (seed 0; `sanity_sweep.py`)

| Config | Signal | Result |
|---|---|---|
| Drift 2000 | `lidarRR` \|rr−1\| | 1995 ppm (offGM unchanged: servo absorbs constant drift) |
| Drift 100 | `lidarRR` \|rr−1\| | 99 ppm, close to benign wander (~74–87 ppm) |
| Delay 20000 ns | `lidarRR` offGM | −6 → **+8789 ns**; other nodes ≈ 0; rate ratio unchanged |
| Delay 200 ns | `lidarRR` offGM | −6 → +88 ns, close to the noise floor |
| Starve 4000 ms | `swFL` clock samples | none for 4 s (see below); post-outage transient mean −4799 ns, max 28618 ns |
| Starve 250 ms | `swFL` clock samples | none for 250 ms; post-outage transient mean −634 ns, max 1171 ns |

Clock-sample cadence at `swFL` (`timeChanged` vector):

| Run | No samples in outage window? | Longest gap between samples |
|---|---|---|
| Baseline | n/a | 125 ms (one Sync interval) |
| Starve 250 ms | yes | 375 ms |
| Starve 4000 ms | yes | 4125 ms |

**Attack fingerprints (use in the report and feature design):**

| Attack | Visible in | Not visible in |
|---|---|---|
| Drift | rate ratio (`gmRateRatio`) of the victim | offset |
| Delay | offset (`offGM`) of the victim, ≈ delay/2 | rate ratio |
| Starvation | **missing updates (gap)**, then an offset transient after recovery | rate ratio |

> Correction: an earlier reading of the 4000 ms run ("subtree free-runs, −2260 ns") averaged in the
> post-recovery transient. During the outage there is simply no data.

**Consequences for Task 9:**
- Add cadence features per zone/window: clock-update count, `pdelay` count, longest gap.
- A window with < 3 clock samples currently gets NaN `offGM_*`; in starvation runs NaN would leak the
  label. Fill with a neutral value (0 or last known) and let the count/gap features carry the signal.
- Labelling: drift = all post-warm-up windows; delay = windows with `t_start ≥ 5 s`; starvation = windows
  overlapping `[attack_start_s, attack_end_s)` plus the first window after re-enable (transient).
  Decide once and state in the report.
- Drift caveat: `ConstantDriftOscillator` removes the victim's random wander, so a detector may exploit
  the missing wander even at 100 ppm. Mention if F1 stays high at 100 ppm.

---

## Task 7 — Seed list

- Seeds **0, 1, 2, 3, 4** (5 seeds). Implemented as `repeat = 5` in `[Config Baseline]` and in every
  sweep config; OMNeT++ default `seed-set = ${repetition}` gives a different seed per repetition.
- Seeds affect: oscillator drift, stochastic traffic (`exponential(...)`), and traffic start offsets.
- Run all with `-r 0..4`. The older configs in `attacks.ini` (`Gptp_Delay_Leaf`, etc.) do not set `repeat`
  and are not part of the sweep.
- Written for the report: *"Every configuration is run with the same five seeds (0–4)."*

---

## Issues log (what went wrong, how fixed)

| Issue | Cause | Fix |
|---|---|---|
| `Duplicate section 'Baseline'` | `[Config Baseline]` added twice | one block with `repeat = 5` |
| `extract_benign_windows.py` not found | files were not in `samples/fyp` | copy scripts there |
| Weak non-IID ratios, 358 rows | Pdelay every 1 s | `pdelayInterval = 100ms`, 500 ms windows |
| 5 of 6 sweep runs: "Cannot write output vector file" | every vector in every module recorded → disk full | delete `**.vector-recording = true`; add `**.vector-recording = false` **after** the specific clock/gPTP lines (first match wins) |
| `Gptp_Starve_25` segfault | `per`-based loss: FollowUp without Sync crashes INET gPTP | duration-based outage with mid-interval toggles |

Verify after editing `gen_topology.py`:

```bash
python3 gen_topology.py && grep -n "vector-recording" omnetpp.ini   # 'false' line last
```

---

## Open items / next steps

1. **Task 8:** run `Baseline` + 15 sweep configs × 5 seeds (80 runs) in parallel; completeness check
   (every `.sca`/`.vec` present, run finished at t = 10 s).
2. **Task 9:** extend extraction to all runs with columns
   `run_id, config, seed, intensity, zone, attack_type, is_attack` (read `sweep_levels.csv`), add
   cadence features, neutral fill for empty windows.
3. **Decision needed:** victims currently sit in RR (`lidarRR`) and the `swFL` subtree only. Federated clients in
   other zones would see no attack samples. Decide with the team whether to add a victim per zone
   (multiplies the run count) before Task 8.
4. Fill in Tasks 1–2 details above and copy the tables of this README into the LaTeX report.
5. Baseline results were recorded before the vector-recording reduction; re-run `Baseline` in Task 8 so
   all runs share the same settings.
