# CARAZONE — gPTP & FRER Attack Simulation: Work Log and Findings

**Project:** Federated IDS for TSN-based zonal automotive networks (CARAZONE)
**Simulation environment:** OMNeT++ 6.4.0 + INET 4.7.0 (macOS, Apple M4)
**Network under test:** `ZonalRingTopology` — 5-zone TSN ring (FL/FR/RL/RR + central cabin), 5 TSN switches, 1 gPTP grandmaster, 25 endpoint ECUs + zonal controllers
**Simulation length:** 2 s per run (~496,500 events, ~2.3 s wall-clock)

---

## 1. Objective

Establish a reproducible simulation pipeline that produces a benign baseline and injects two attack families — gPTP time-synchronisation attacks and FRER (IEEE 802.1CB) stream-redundancy attacks — on the zonal ring topology, and verify that each attack produces a measurable, separable signal suitable as a feature for the federated IDS.

---

## 2. What was built

A single-source-of-truth pipeline, extending the existing topology generator:

| File | Role |
|------|------|
| `gen_topology.py` | Generates `ZonalRingTopology.ned` + `omnetpp.ini` from editable tables (zones, links, **traffic flows**). Now also emits benign application traffic, result recording, and a `scenarioManager` module. |
| `omnetpp.ini` | Generated benign **baseline**: topology + gPTP + traffic + recording. |
| `attacks.ini` | Includes `omnetpp.ini`, layers attack scenarios as selectable `[Config ...]` sections. |
| `run_experiments.py` | Launches runs and writes `results/manifest.json` tagging each run (scenario, victim node, attack window) for automatic labelling. |

**Benign traffic** (five UDP flows, one representative per zone, all → `centralCompute`), defined in a `FLOWS` table and validated against the node list at generation time.

**Result recording** was extended to capture, in addition to delivery counts and the synchronised clock:
- the **uncorrected underlying oscillator** (`clock.underlyingClock`), and
- the **gPTP correction-effort signals**: `gmRateRatio`, `neighborRateRatio`, `pdelay`.

---

## 3. Scenario catalogue

| Config | Type | Mechanism | Status |
|--------|------|-----------|--------|
| `Baseline` | benign | no fault | ✅ run & validated |
| `Gptp_Drift_Deep` | gPTP attack | victim `lidarRR` forced constant drift | ✅ run & analysed |
| `Gptp_Drift_Shallow` | gPTP attack | victim `gnssReceiver` forced drift | ✅ run |
| `Gptp_Drift_Sweep` | gPTP attack | drift sweep 500/2000/5000/10000 ppm | ✅ run (4 runs) |
| `Gptp_Drift_Timed` | gPTP attack | clean window then drift at t=1 s (ScenarioManager) | ⚠️ not runnable (see 4.5) |
| `Frer_Enabled` | benign (FRER on) | redundant `brakeECU→centralCompute` stream | ✅ run & validated |
| `Frer_PathCut` | FRER attack | crash `swFR` to cut one redundant path | ✅ run & analysed |
| `Frer_DuplicateFlood` | FRER attack (port flood) | rogue node floods the protected port | ✅ run & analysed |
| `Frer_Plus_GptpDrift` | combined | gPTP drift on a FRER-path node | ✅ run |

All runs are 2 s and complete in ~2–7 s wall-clock. Eight of nine configs run
successfully (the sweep expanding to four); one is blocked by an INET limitation (§4.5).
`run_experiments.py --all` executes the batch and writes `results/manifest.json`
labelling each run for the feature-extraction stage.

---

## 4. Findings

### 4.1 Baseline is valid (reference dataset)

The baseline run completed cleanly to t = 2 s with **zero packet loss**. Delivery at `centralCompute` matched the configured flow rates exactly:

| Flow (source) | Rate | Packets received (2 s) |
|---------------|------|------------------------|
| brakeECU | 1 ms | 2000 |
| cameraFront | 250 µs | 8000 |
| powertrainECU | 1 ms | 2000 |
| lidarRL | 500 µs | 4000 |
| v2xUnit | 2 ms | 1000 |
| **Total** | | **17000** |

gPTP converged: the victim node's **synchronised** clock tracked the grandmaster to within ~2 µs over the whole run (final value 2.00000206 s at t = 2 s). ~75 per-node clock vectors were recorded.

### 4.2 gPTP drift attack — detectable, but *not* via the corrected clock

A constant-drift attack was injected on `lidarRR` (deepest node in the sync tree).

**Key finding:** the gPTP servo *absorbs* a constant drift, so the **synchronised clock barely moves** and a naïve clock-offset monitor would miss the attack:

| Signal (at t≈2 s) | Baseline | Attack (500 ppm) |
|---|---|---|
| Synchronised clock | 2.00000206 s | 2.00000316 s (≈ **1 ns** difference) |

The attack fingerprint instead appears clearly in the **correction-effort signal** `gmRateRatio` (the rate ratio the servo applies to track the grandmaster). At 2000 ppm:

| Signal | Baseline | Attack (2000 ppm) |
|---|---|---|
| `gmRateRatio` | ≈ 0.99999 (noise ±tens of ppm) | ≈ **0.99800** (flat −2000 ppm offset) |
| `neighborRateRatio` | ≈ 1.00006 | ≈ 0.99807 |

The ratio shifts by ~0.2 % and remains displaced for the entire run — a stable, unmistakable deviation the benign node never produces.

**Implication for the IDS:** the detection feature for drift attacks must be the gPTP rate-ratio / underlying-clock signals, *not* the delivered clock time. This is a concrete, defensible result: it shows why rate-ratio monitoring is necessary and offset monitoring is insufficient.

*Caveat:* `neighborRateRatio` updates only per peer-delay measurement, so it is sparse (≈2 samples/run) and best used as a coarse per-window statistic; `gmRateRatio` is the dense, reliable feature.

### 4.3 FRER (802.1CB) is confirmed replicating and eliminating

With FRER enabled, the full 802.1CB pipeline instantiated correctly (stream identifier, encoder/decoder, stream relay merger) at the split point (`swFL`) and the merge point (`swC`). Duplicate elimination at `swC` was exact:

| `swC` stream merger | Count |
|---|---|
| Incoming frames | 24060 |
| Outgoing frames | 22060 |
| **Dropped (duplicates eliminated)** | **2000** (each exactly 1024 B) |

The arithmetic closes (24060 = 22060 + 2000), and the 2000 dropped frames are uniformly 1024 B — i.e. exactly the `brakeECU` protected stream. The destination received its 2000 frames intact over two disjoint ring paths.

**Implication for the IDS:** `swC.streamRelay.merger.droppedPacketLengths` is a direct FRER-health signal. Its benign value (~2000, = protected-stream rate) is now characterised, and the two FRER attacks move it in opposite directions (§4.4).

### 4.4 FRER attacks — two distinct, opposite fingerprints

Two attacks were run against the FRER-protected `brakeECU → centralCompute` stream. They produce opposite signatures, and neither is visible in simple packet-loss monitoring:

**(a) Path-cut** — `swFR` crashed t=1 s, restarted t=1.5 s (one redundant path down for 0.5 s):

| Metric | Clean FRER | Path cut |
|---|---|---|
| Delivery at sink (`app[0]`) | 2000 | **2000** (no loss) |
| Duplicates eliminated at `swC` | 2000 | **1500** |

Delivery survived the outage completely — FRER masked the single-path failure. The eliminated-duplicate count fell by exactly **500**, which matches the outage precisely: 0.5 s × 1000 frames/s (the 1 ms brake stream) = 500 frames that had no duplicate to eliminate while one path was down. *Signature: service maintained, redundancy consumed.*

**(b) Port flood** — rogue node `radarFL` sends to the protected port at 5× the stream rate:

| Metric | Clean FRER | Port flood |
|---|---|---|
| Delivery at sink (`app[0]`) | 2000 | **12000** |
| Duplicates eliminated at `swC` | 2000 | **2000** (unchanged) |

The flood did **not** affect the elimination counter — the 2000 genuine brake duplicates were still the only frames dropped (all 1024 B). Instead the flood frames passed straight through to the application (2000 → 12000 received). *Signature: application-layer overload, FRER mechanism untouched.*

This is an important mechanistic finding: FRER's elimination keys on **stream identity + sequence number**, not destination port, so a same-port flood does not match the protected stream and bypasses elimination entirely, landing as application overload. A true 802.1CB **sequence-number replay** (which *would* fool elimination) requires tampering inside the sequence-encoding module — i.e. the C++ attack on the roadmap. The config-level flood empirically demonstrates *why* the C++ attack is needed.

**FRER signal summary:**

| Scenario | `swC` eliminations | `app[0]` delivery | Detection layer |
|---|---|---|---|
| Frer_Enabled (benign) | 2000 | 2000 | — |
| Frer_PathCut | **1500** ↓ | 2000 | FRER mechanism |
| Frer_DuplicateFlood (port flood) | 2000 (unchanged) | **12000** ↑ | application / rate |

### 4.5 Limitation: config-level *timed* drift is not possible

The `Gptp_Drift_Timed` scenario (clean window, then drift injected at t=1 s via ScenarioManager `set-param`) fails at runtime: INET's oscillator `driftRate` is **not marked mutable**, so it cannot be changed mid-simulation (`Setting the parameter is not allowed at runtime`). The clean window runs correctly; the error occurs the instant the parameter change is attempted.

This is not a setup error but an INET design constraint. Time-varying drift — the attack class that would genuinely defeat the gPTP servo's steady-state tracking — therefore requires the protocol-level C++ attack rather than configuration alone. Within the current config-only scope, severity variation is already provided by `Gptp_Drift_Sweep`, and a working timed clean→attack→recovery window is provided by `Frer_PathCut`.

### 4.6 gPTP severity sweep

The drift sweep (500 / 2000 / 5000 / 10000 ppm on `lidarRR`) expands into four runs and shows the `gmRateRatio` deviation scaling monotonically with attack magnitude — the rate-ratio displacement is approximately the drift itself (e.g. 2000 ppm → ratio ≈ 0.9980). This gives a graded-severity axis for training and a single figure demonstrating dose-response of the primary detection feature.

---

## 5. Detection signals identified

| Attack family | Primary feature | Benign value | Attack behaviour |
|---|---|---|---|
| gPTP drift | `gmRateRatio` (per node) | ≈ 1.0 | persistent offset (≈ 1 − drift) |
| gPTP drift | underlying-clock offset | small, bounded | grows with drift |
| FRER (path cut) | `swC …merger.droppedPacketLengths` | ~2000 (= protected stream rate) | **falls** during path outage (redundancy consumed) |
| FRER (port flood) | per-flow `packetReceived:count` at sink | matches flow rate | **rises** (application overload) |
| Delivery (all) | per-flow `packetReceived:count` | matches flow rate | drops if deadlines missed |

**Cross-cutting theme:** in both attack families the attack is invisible to the naïve metric (clock time; packet loss) and visible in the protocol-mechanism metric (gPTP rate ratio; FRER elimination count). This directly motivates the IDS feature set.

---

## 6. Limitations / honest notes

- Eight of nine scenarios (incl. a 4-level sweep) are **run and analysed**; one (`Gptp_Drift_Timed`) is **blocked by an INET constraint** — oscillator `driftRate` is immutable at runtime (§4.5).
- A **constant** drift is the easiest case for gPTP to compensate; time-varying drift would stress the servo harder but requires the protocol-level C++ attack, not configuration alone.
- Attacks so far are **configuration-level** (oscillator / traffic manipulation). Protocol-level C++ attacks (gPTP message tampering via a `Gptp` subclass; 802.1CB sequence-number replay) are the planned research-grade extension — and §4.4 gives empirical justification for why they are necessary.
- Results are from single runs; repeated seeds are needed for variance before training.

---

## 7. Next steps

1. **Feature extraction:** parse the recorded vectors, window them, and label rows from `manifest.json` into per-zone datasets (one per zonal controller = one federated client). *(immediate next step)*
2. Add repeated seeds per scenario for variance.
3. Extend to protocol-level (C++) attacks for higher fidelity — gPTP message/correction-field tampering and 802.1CB sequence-number replay.

---

## 8. Iteration 03c — FRER on the five-zone ring (updated 2026-12-02)

This section records the later 03c work on the five-zone ring. It supersedes the earlier 2 s / single brake-stream FRER snapshot above where the two differ. The 03c scope is gPTP plus one FRER attack class (selective suppression or delay); PSFP and traffic-volume/frame-size features are out of scope. The intended detector is a supervised multiclass MLP; federated FedAvg is planned for Iteration 04.

### 8.1 Stream plan and comparability

Five replicated streams provide one FRER observation point for each zone. All use 100-byte frames every 1 ms, and each stream's two configured routes differ by one switch hop. This makes the per-zone arrival-skew measurements comparable without normalising by path length. Corner streams run from `centralCompute` to their local zone controllers on ports 2001–2004; the center stream reuses `brakeECU → centralCompute` on port 1000. The four corner streams are added only to the FRER configurations, leaving the 03b baseline traffic unchanged.

| Zone | Stream | Talker → listener | Short route | Long route | Hop difference |
|---|---|---|---|---|---:|
| FL | `frerFL` | `centralCompute → zcFL` | `swC → swFL` | `swC → swFR → swFL` | 1 |
| FR | `frerFR` | `centralCompute → zcFR` | `swC → swFR` | `swC → swFL → swFR` | 1 |
| RL | `frerRL` | `centralCompute → zcRL` | `swC → swFL → swRL` | `swC → swFR → swRR → swRL` | 1 |
| RR | `frerRR` | `centralCompute → zcRR` | `swC → swFR → swRR` | `swC → swFL → swRL → swRR` | 1 |
| C | `frerC` | `brakeECU → centralCompute` | `swFL → swC` | `swFL → swFR → swC` | 1 |

`gen_topology.py` validates received-stream coverage, ports, and link-disjoint alternate routes, and writes `frer_streams.json` to record each stream's member paths.

### 8.2 FRER configurations and baseline checks

`frer.ini` is generated by `gen_topology.py` and included by `attacks.ini`. It defines:

- `FrerOff_Traffic`: the same five streams without 802.1CB, used as the clock-sync comparison run.
- `Frer_Ring`: sequence generation, two manually pinned member paths, and merging at each destination zone switch. MAC learning is disabled and ordinary flows are pinned so the intended paths are deterministic.
- `Frer_Ring_LinkCut`: takes the `swFL–swFR` ring link down from 1.0 to 1.5 s. The cut window and link are set in the generator.

The configurations record gPTP and clock vectors, avoiding the much larger all-signal result files. A normal 10 s `Frer_Ring` run was reported to pass the four behavioural checks:

| Check | Reported result |
|---|---|
| Delivery / zero loss | 10,000 of 10,000 frames received for every zone |
| Duplicate elimination | 10,000 duplicates removed at each zone's merge switch |
| Both member paths used | Every delivered frame arrived by both paths; path-specific counts were added for direct confirmation |
| gPTP unchanged by FRER | Corrected comparison: worst node-to-grandmaster offset is 458 ns both FRER-on and FRER-off; difference 0.0 ns at reported precision |

The reported link-cut demo had zero loss. FL, FR, and C each had 500 frames arrive via one path only during the 0.5 s outage (500 = 0.5 s × 1,000 frames/s); RL and RR were unaffected. This demonstrates that the replicated streams continue over the surviving route for the tested cut.

`frer_check.py` reads ordinary OMNeT++ `.sca` / `.vec` results for the four checks; a C++ collector is not required for these baseline checks. The `Frer_Ring_LinkCut` and baseline results above are reported outcomes; this log does not independently rerun or recalculate them.

### 8.3 Clock-reference correction

An earlier check compared each node clock with simulation time and reported roughly 31 µs at the end of a 10 s run. Investigation found that `masterClock` itself uses a `RandomDriftOscillator` and drifts from simulation time. Other clocks track the grandmaster, so comparing them to simulation time measured the grandmaster's common-mode oscillator drift as if it were synchronization error.

`frer_check.py` was corrected to compare node clocks with `masterClock`. In the reported 10 s FRER-on and FRER-off runs, the worst node-to-grandmaster offset was 458 ns (about 0.46 µs), attributed to `zcRL` near 6.6 s in the examined run. The FRER-on/off difference was 0.0 ns at the reported precision. The earlier ~31 µs number is therefore not the gPTP synchronization error and should not be used as such in the report.

For 03b feature extraction, clock-error features should use the grandmaster as reference. Features computed against simulation time would include the grandmaster's oscillator drift. Common-mode cross-zone residuals may cancel a shared drift, but that does not make simulation-time offset a clean local synchronization feature.

### 8.4 FRER attack and features still to evaluate

The selected 03c attacks are selective member suppression and subtle member delay, both implemented in `FrerProbeMerger` and evaluated with within-zone features (§8.8–§8.11). Strong suppression is locally obvious; weak suppression becomes noisy at high BER. The completed delay curve shows within-zone performance declining sharply below 2 µs and with increasing shared load. The earlier `Frer_PathCut` result is a link-outage resilience demo, not either attack. The remaining scientific test is whether cross-zone residuals improve delay detection under shared load, compared fairly with within-zone features.

The planned FRER window features are inter-member arrival skew, sequence deviation, per-member inter-arrival cadence, windowed mean / standard deviation / maximum, and discrete duplicate / out-of-order / timeout flags. They will use the same windows as gPTP, a fixed column layout across zones, an FRER-active indicator, and cross-zone sibling residuals. A real-time C++ collector is desired later and must match `extract_features.py` exactly; first establish the logged packet-tag data and offline feature semantics.

Per-member arrival time and path data are logged before merging; suppression, BER-aware early checks, and the subtle-delay variant are implemented and reported (§8.8–§8.11). Remaining work is Step 9: align features with `extract_features.py`, compare within-zone-only, residual-only, and combined models, then produce the final multiclass FRER dataset and evaluate the revised criterion. The original target (residual macro-F1 > 0.90 with within-zone features at chance) is superseded by the early-check result. The revised criterion is residual performance at least as good as within-zone performance, and a direct test of whether residuals add value on the subtle-delay attack. 03b dataset-depth runs are independent and can continue in parallel.

### 8.5 Current 03c status

**Completed / reported:** five-zone stream plan; generated on/off/link-cut configurations; 10 s benign delivery and duplicate-elimination checks; per-copy logging and direct path counts; link-cut zero-loss demo; corrected FRER-on/off gPTP comparison.

**Completed / reported:** the initial deterministic and revised variable-load benign arrival-skew envelopes have both been measured. The revised 10 s run passes all four FRER checks and has nonzero per-zone skew spread.

**Completed / reported:** configurable selective suppression is implemented; the RR-long-path demo and an FL-short-path sweep case both ran for 10 s and passed the reported delivery/elimination/path checks. The attack is locally visible in the path and duplicate counts.

**Completed / reported:** the standalone early check covers 23 runs with 100 ms windows and confirms near-perfect within-zone suppression detection (macro-F1 0.991, zero false alarms). This resolves the suppression risk check and makes the subtle-delay variant required.

**Completed / reported:** Step 8 subtle-delay sweep completed; within-zone delay performance was measured over 124 reported runs with BER and per-seed load. Detectability declines from 2 µs to 0.25 µs and worsens with load at 1 and 0.5 µs.

**Still outstanding:** Step 9 feature integration with `extract_features.py`; reconcile which suppression combinations are covered by the 63 reported BER-aware runs versus the 90-run planned matrix; evaluate within-zone-only, residual-only and combined features; merge FRER into the multiclass dataset; and build a live C++ collector matching the offline extractor.

### 8.6 Step 4 rerun — explicit per-path logging (10 s)

The C++ FRER probe was built and loaded, and `Frer_Ring` was rerun with per-copy logging. All four checks passed. Unlike the earlier check 3 result, the path counts below are directly measured from the per-copy records rather than inferred from elimination totals.

| Zone | Short-path copies received | Long-path copies received | Short path arrived first |
|---|---:|---:|---:|
| FL | 10,000 / 10,000 | 10,000 / 10,000 | 10,000 frames |
| FR | 10,000 / 10,000 | 10,000 / 10,000 | 10,000 frames |
| RL | 10,000 / 10,000 | 10,000 / 10,000 | 10,000 frames |
| RR | 10,000 / 10,000 | 10,000 / 10,000 | 10,000 frames |
| C | 10,000 / 10,000 | 10,000 / 10,000 | 1 frame; long path first for 9,999 |

For every replicated stream, the talker sent 10,001 frames, the listener received 10,000, and the merge switch discarded exactly 10,000 duplicates. The one-frame sent/received difference is the final frame still in flight at the simulation boundary. Each member path carried every delivered frame. Zone C differs in arrival order: `swFL → swC` also carries camera and lidar traffic, and the reported explanation is that the brake stream queues behind that load long enough for the extra-hop `swFL → swFR → swC` copy to arrive first in 9,999 cases. This is an arrival-order effect; it did not cause loss.

Ordinary flows also passed their checks: `centralCompute.app[1]` (port 1001) received 40,000 of 40,001 sent; app[2] (port 1002) received 10,000 of 10,001; app[3] (port 1003) received 20,000 of 20,001; and app[4] (port 1004) received 5,000 of 5,001. Each one-frame difference is reported as the final in-flight frame.

The FRER-on clock check compared 37 non-grandmaster clocks against the FRER-off run after a 0.5 s warm-up. The largest increase in max absolute offset was 0.0 ns (reported at zcRR, with a 50 ns tolerance); the worst max offset was 458 ns in both runs. Thus this rerun again found no measurable gPTP effect from FRER.

### 8.7 Step 5 — benign arrival-skew envelope and variability (updated result)

Arrival skew is computed for each sequence number at the destination zone switch as `arrival_time(long path) − arrival_time(short path)`. Negative values mean the long-path copy arrived first. `frer_envelope.py` skips the first 0.5 s warm-up, then summarizes the per-zone skew (mean, standard deviation, min/max, and 1st/50th/99th percentiles) and the standard deviation of each member path's inter-arrival cadence.

#### Initial deterministic run

The first `Frer_Ring` measurement had no stochastic traffic variation: every application started at t = 0 and the FRER flows were periodic. Skew was a single constant per zone with zero standard deviation. FL, FR, RL and RR were about +1.319 µs (the one-hop difference: about 1.232 µs serialization for a roughly 154-byte frame at 1 Gbit/s plus cable and switch delay). Zone C was −5.792 µs: the nominally short `swFL → swC` route carried camera and lidar traffic, so the brake stream queued behind them by the same amount on each cycle. Cadence standard deviation was near zero (at most about 0.06 µs from clock-tick rounding), with one copy per path every 1 ms.

This deterministic setup could not fairly test whether residuals add value: missing or delayed copies break an otherwise perfect within-zone pattern. A subtle delay had no benign skew range in which to hide, and changing only gPTP oscillator seeds did not vary FRER traffic. Under that setup, within-zone detection was expected to win trivially; this was a confound in the experiment design, not evidence against the residual principle.

#### Revised benign variability design

The generator and FRER config combine three variability sources:

- **Random start phase:** each application starts at a random phase in [0, 1 ms). This changes alignment between periodic flows from run to run, particularly for zone C.
- **Random cross-traffic on the paths:** one best-effort downlink from `centralCompute` to each corner controller, plus two camera-mirror uplinks to `infotainmentHU` along zone C's two paths. Frame sizes are random from 200 to 1,400 bytes and inter-arrival gaps are exponential. This makes frames queue behind variable amounts of traffic within a run.
- **Load varied by repetition/seed:** mean interval is `300 us / (1 + repetition)`, corresponding to approximately 21, 43 or 64 Mbit/s per flow at repetitions 0, 1 or 2 (reported). This changes the shared driving/load condition between runs.

These best-effort flows exist to create realistic benign path-load variability; their bandwidth and frame sizes are not proposed as IDS features. The earlier claim that all seeds would produce identical FRER data applies only to the deterministic setup and is superseded by this randomized configuration.

#### Revised 10-second results

The revised `Frer_Ring` run passes all four FRER checks. Every replicated stream sent and delivered 10,000 frames, eliminated exactly 10,000 duplicates, and carried 10,000 copies over each member path. Random start phase meant no final frame was in flight at the simulation boundary. The first-arrival counts show the long path sometimes wins when the nominal short path is queued:

| Zone | Short path first | Long path first | Long path first share |
|---|---:|---:|---:|
| C | 9,798 | 202 | 2.02% |
| FL | 9,264 | 736 | 7.36% |
| FR | 9,207 | 793 | 7.93% |
| RL | 9,154 | 846 | 8.46% |
| RR | 9,135 | 865 | 8.65% |

All ordinary flows passed with sent equal to received: centralCompute ports 1001–1004 received 39,999, 10,000, 19,999 and 5,000 frames respectively; infotainmentHU ports 3005/3006 received 33,296/33,342; and the corner controllers' best-effort ports 3001–3004 received 33,505, 33,119, 33,411 and 33,169.

The FRER-on/off gPTP check again found no measurable FRER effect. After a 0.5 s warm-up, all 37 non-grandmaster clocks passed with a largest increase of max absolute node-to-grandmaster offset of 0.0 ns (50 ns tolerance). The worst offset was 630.6 ns in both this FRER-on run and its FRER-off reference. This run's absolute maximum (630.6 ns) differs from the 458.0 ns reported in the earlier run; both comparisons found no on/off increase. Report the value together with its run, rather than treating the two stochastic-run maxima as contradictory.

#### Measured skew envelope after variability was enabled

All values below are microseconds and come from the revised 10-second benign run after the 0.5 s warm-up:

| Zone | Frames | Mean | Std | Min | p1 | Median | p99 | Max | Width | Short cadence std | Long cadence std |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| C | 9,500 | 1.322 | 1.092 | −9.163 | −3.083 | 1.319 | 5.664 | 12.635 | 21.798 | 1.085 | 1.099 |
| FL | 9,500 | 1.315 | 2.487 | −9.080 | −7.961 | 1.319 | 10.472 | 11.712 | 20.792 | 4.172 | 4.115 |
| FR | 9,500 | 1.324 | 2.617 | −9.072 | −8.041 | 1.319 | 10.655 | 11.719 | 20.792 | 4.617 | 4.613 |
| RL | 9,500 | 1.324 | 4.276 | −19.481 | −15.529 | 1.319 | 17.287 | 22.104 | 41.584 | 5.757 | 5.673 |
| RR | 9,500 | 1.287 | 4.061 | −19.464 | −14.156 | 1.319 | 17.200 | 22.120 | 41.584 | 5.358 | 5.299 |

The median remains about +1.319 µs, the nominal one-hop difference. In most frames there is no queueing interference; when a best-effort frame occupies the short path, that copy can be delayed enough for the long path to arrive first. The long path won about 2–9% of the time, instead of never or always. RL and RR show roughly twice the skew range of FL and FR because their two routes cross two loaded links. Zone C is now the tightest; random phases remove the previous fixed −5.8 µs queueing pattern. Per-path cadence standard deviations are about 1.1–5.8 µs, while copies still arrive at roughly 1 ms intervals.

The measured p1–p99 intervals are about −8 to +10.7 µs for FL/FR, about −15.5 to +17.3 µs for RL/RR, and −3.1 to +5.7 µs for C. Candidate delay values of 2, 5 and 8 µs were proposed for Step 8, but must be checked against the target zone's measured distribution and the chosen member path; the same delay should not be assumed equally subtle in every zone.

**Interpretation:** the revised benign setup has real within-run variability, and its load level and phase also vary between repetitions. The cross-zone experiment is now meaningful: local features will see natural jitter, while sibling residuals may cancel shared run-level load effects. This does not establish that residual features outperform local features. Step 7's early within-zone attack check and Step 8's model comparison are still required. The result named `skew_envelope.csv` was reported by the owner; its numerical contents are preserved in this section of the findings.

### 8.8 Step 6 — selective member suppression attack

#### Implementation and label handling

`FrerProbeMerger.ned/.cc` now supports a configurable attack at one zone's merge switch. It drops copies from a selected member path before normal duplicate elimination. The controls are `attackEnabled`, `attackMember`, `attackStart`, `attackStop`, and `attackProbability` (1.0 suppresses every selected copy; 0.2 suppresses about one fifth). Suppressed events are written to the per-copy CSV as `event=suppressed`.

The `suppressed` event is **ground truth only**: it indicates which copies the attack injected/dropped and must never be included as an input feature. A real detector cannot observe the hidden attack decision inside this probe. Use it only to assign attack labels and verify attack ground truth. Features should be derived from observable consequences at the zone (arrival/cadence/sequence/duplicate behavior) and sibling zones.

`Frer_Suppress_Demo` targets `frerRR_swRL` (zone RR, long path) with probability 1.0 from 4 to 6 s. The generated `Frer_Suppress` config defines 10 member choices (short and long member for each of five zones) crossed with probabilities 1.0 and 0.2, producing 20 configurations with the same 4–6 s attack window. The full 20-run sweep is configured. The later early-check analysis is reported to cover 23 runs, consistent with the 20 attack combinations plus benign reference runs; the raw per-run files are not in this folder for audit. The RR and FL examples below are the directly described attack-window results.

#### RR long-path demo (10 s)

The RR long-path member `frerRR_swRL` was suppressed during 4–6 s. `zcRR` still received all 10,000 frames. The merge switch eliminated 8,000 duplicates rather than 10,000 because 2,000 copies on the other member were suppressed before elimination. The selected long member carried 8,000 copies outside the attack window and had 2,000 suppressed copies; together those account for its 10,000 expected frames. The RR short path carried all 10,000 frames, and it was the first copy for 9,338.

| Window | RR short path | RR long path |
|---|---|---|
| 3–4 s, clean | 908 first; 92 duplicates | 92 first; 908 duplicates |
| 4–6 s, attack | 2,000 first; 0 duplicates | 2,000 suppressed |
| 6–7 s, clean | 915 first; 85 duplicates | 85 first; 915 duplicates |

The other four zones were reported to have exactly the same first-arrival counts as the benign run with the same seed: C 9,798/202, FL 9,264/736, FR 9,207/793, and RL 9,154/846 (short/long first). This indicates the observed effect was confined to the target RR zone in that paired run, leaving its siblings as a clean reference. Delivery remained lossless throughout.

#### FL short-path suppression case

A representative sweep run targeted `frerFL_swC`, the FL short path, at probability 1.0. The long path took over during the attack window:

| Window | FL short path | FL long path |
|---|---|---|
| 3–4 s, clean | 919 first; 81 duplicates | 81 first; 919 duplicates |
| 4–6 s, attack | 2,000 suppressed | 2,000 first |
| 6–7 s, clean | 922 first; 78 duplicates | 78 first; 922 duplicates |

Again, the reported delivery remained lossless. This shows the surviving FRER member carried traffic while the attacked member was silent.

#### Interpretation and evaluation consequence

The attack is hidden from application delivery counts: both the RR demo and the reported FL case deliver all 10,000 frames. It is clearly visible in the target zone's local merger/path observations: during suppression the attacked member has no arrivals, the surviving path carries every frame and arrives first, and duplicate eliminations drop for exactly the attack window. This is the locally visible case anticipated in the original risk check. The formal early-check model now confirms strong within-zone suppression detection (§8.9). It does not yet show whether cross-zone residuals add value on the required subtle-delay variant; that experiment remains to be run.

The posted demo output shows the zero-loss, elimination and direct per-path checks plus ordinary-flow delivery. It does not show a gPTP FRER-on/off comparison section for that attack run; the separate benign-run check remains the evidence that FRER does not measurably affect gPTP.


### 8.9 Step 7 — standalone within-zone suppression early check (pre-BER)

#### What the check measures

The new `frer_early_check.py` reads per-copy `.frer.csv` logs and builds one row per run, zone and 100 ms window. These are **within-zone-only** features: they use events observed at that zone's own merger, with no sibling residuals and no integration into `extract_features.py`. The nine features are:

- `n_short`, `n_long`: copies observed on each member path.
- `dup_ratio`: discarded duplicates divided by accepted frames.
- `single_frac`: share of frames observed on only one path; a second copy arriving more than 1 ms later also counts as single.
- `long_first_frac`: share whose first observed copy came via the long path.
- `skew_mean`, `skew_std`: long-minus-short arrival skew in microseconds for frames with both copies.
- `cad_short_max`, `cad_long_max`: longest observed gap between consecutive copies on each path.

The `suppressed` events label an attack window for the target zone only. They are excluded from all nine features. This distinction is essential: the attack probe knows which copies it suppressed, but a real switch cannot observe that hidden decision. Use it only to assign attack labels and verify attack ground truth. The script also computes one-feature ROC-AUC values and trains a small standardized MLP, cross-validating by whole run so windows from a test run do not appear in training.

The simulations for this check used the existing `Frer_Ring` and `Frer_Suppress` configs, but ran for 7 s with three seeds, vector recording disabled, and a separate `results_early/` output folder. These are standalone early-check feature rows, not the final 03c feature set. They do not contain cross-zone residuals and are not in `extract_features.py`. The final extractor needs to match the established gPTP window length and fixed column layout; the current early-check's 100 ms windows are provisional for this comparison.

#### Early-check results

The initial no-BER analysis covers 23 runs with 100 ms windows. Per-feature AUC is either 1.0 or 0.0 for perfect separation; 0.0 means the feature moves in the opposite direction during attacks, not that it is uninformative. BER-aware results are recorded separately in §8.10.

| Feature | Reported AUC/result | Interpretation |
|---|---|---|
| `single_frac` | 1.000 throughout | Benign windows have no single-path frames; any suppressed copy creates at least one in a 100 ms window. |
| `dup_ratio` | 0.000 throughout | Duplicate counts vanish as a mirror-image signal when suppression removes one member; lower values perfectly separate attack windows. |
| `cad_short_max` / `cad_long_max` | 0.999 for the hit path; about 0.5 for the other | The suppressed path develops a long cadence gap; the untouched path barely changes. |
| `n_short` / `n_long` | 0.000 for the hit path | The target member's copy count falls; lower counts indicate attack. |
| `long_first_frac` | 0.98 / 0.16 by hit-path role | Suppressing the short path makes long copies arrive first; suppressing the long path makes short copies first more consistently. |
| `skew_mean` / `skew_std` | around 0.5 at p=0.2 | Skew only exists when both copies arrive, so it carries little evidence for suppression. This motivates using skew for the delay variant. |

The within-zone MLP achieved **macro-F1 0.991** with **zero false alarms**. Full suppression (p=1.0) had 100% recall for both short- and long-path attacks. At p=0.2, recall was 99% for long-path suppression and 87% for short-path suppression. The 87% MLP recall is model underperformance rather than missing feature information: `single_frac` alone had AUC 1.000. This is a feature-separability result; it does not imply the final detector or federated model is complete.

#### Checklist decision and next experiment

The early check answers the planned risk question: within-zone features already detect member suppression very well, including at 20% strength. The agreed decision for checklist task 23 is therefore to require the subtle-delay variant (task 22) and revise the exit criterion to:

> Residual performance is at least as good as within-zone performance, and test whether residuals add value on the subtle-delay attack.

This replaces the earlier expectation that within-zone FRER features would remain at chance for the suppression class. Suppression violates FRER's own normal invariant—one copy on each path for every frame—so strong local signals are expected. The scientific comparison now centers on delay patterns chosen to be subtle relative to the measured benign skew envelope.

#### Limitation to preserve in the report

Benign windows have exactly zero single-path frames because the simulation contains no random frame loss. Real networks may have rare losses, so one missing copy would not be conclusive by itself. However, 20% suppression is about 20 missing member copies in a 100 ms window, far above rare background loss, so the reported separation remains strong at the tested attack strength. Interpret perfect AUC in light of this clean simulator baseline.

The raw `results_early/` logs and `early_check_rows.csv` were not present in the project-folder inventory when this entry was added; the metrics above are recorded from the run results supplied by the project owner. Re-run or retain those artifacts if independent auditability is needed.

### 8.10 BER-aware early check, interpretation and dataset readiness

#### Why BER was added

The initial no-BER simulation had zero benign single-path frames, so any suppressed copy was a perfect local indicator. BER adds random bit corruption; the Ethernet FCS checker drops corrupted frames. This produces occasional benign single-path observations and tests weak suppression against link noise. BER is configured only in the FRER experiment configurations; the 03b baseline remains unchanged.

The configured BER levels are mapped to the repetition/seed profile together with best-effort load:

| Seed / repetition | BER | Scenario description | Best-effort load |
|---:|---:|---|---:|
| 0 | `1e-10` | automotive target reference | ~21 Mbit/s |
| 1 | `1e-8` | noisy / poor-cable case | ~43 Mbit/s |
| 2 | `1e-7` | stress case | ~64 Mbit/s |

These are combined operating profiles, because BER and load change together by seed. Therefore, a difference across seeds cannot be attributed to BER alone unless BER and load are varied independently. The `1e-10` value is supported as a 1000BASE-T1 task-force objective in the cited IEEE objectives document; describe it as a target reference, not a measured field rate or a verified claim for every automotive Ethernet speed.

#### Crash and checker fixes

A high-BER suppression run exposed an INET gPTP crash: a FollowUp may arrive after its corresponding Sync was dropped by FCS checking, and the stock handler assumed the Sync existed. `RobustGptp.ned/.cc` subclasses INET's `Gptp`, ignores unmatched FollowUp/Pdelay response messages, and records ignored-exchange counters. The FRER configs now select it. One later seed-2 run reported zero ignored exchanges, so that run did not exercise the guard; retain or rerun a case with a dropped gPTP predecessor to verify the recovery path stays crash-free.

`frer_check.py` was changed to read BER actually applied to each channel from the result data rather than parse a quoted config string. It now distinguishes loss before the split, loss on a redundant member path (which FRER may mask), and loss after merge. It counts path copies against frames arriving at the merge, checks that a frame is not accepted twice, and uses BER-based expected-loss bounds instead of demanding exact zero loss. This reflects FRER's protection boundary: it protects the split-to-merge redundant section, not the sender-to-split or merge-to-listener single links.

#### Reported BER run and early-check results

For the reported 10 s seed-2 run at BER `1e-7`:

- Zones C, FL and FR lost 2–5 delivered frames on unprotected first/last segments; RL and RR lost none.
- Between 1 and 6 copies per path were lost inside redundant sections and masked by the other member copy.
- Ordinary-flow loss ranged from 0.04% to 0.37%, within the reported BER bounds of 0.55%–0.89%.
- No gPTP exchanges were ignored in that run.
- Skew standard deviation remained about 1.8–6.9 µs; cadence standard deviation rose to 22–34 µs because a lost copy creates a roughly 2 ms gap on that member path.

The BER-aware early analysis is reported as 63 runs with 100 ms windows. This is separate from the initial 23-run no-BER check in §8.9. The configured full matrix is 10 member paths × 3 suppression probabilities (`1.0`, `0.2`, `0.01`) × 3 BER/load profiles = 90 attack runs. The 63-versus-90 suppression coverage gap has not been reconciled in the available project files; map which path/strength/seed combinations are represented before calling that matrix complete. The separately reported 124-run Step 7+8 analysis is consistent with 63 suppression runs, 60 delay-sweep runs and one demo, but confirm this decomposition from the run manifest. The raw `results_early/` logs and generated row CSV were not present in the project-folder inventory when this update was written, so the values below are owner-reported.

For weak suppression `p=0.01`, a threshold of `single_frac > 0` had recall 1.000 at every BER profile. This follows from the labeling rule: a window is labeled attack only when at least one copy was actually suppressed in that window; configured attack windows with no realized suppression are labeled benign. The trade-off is false alarms from benign bit errors:

| Seed / BER | False-alarm rate of `single_frac > 0` | Interpretation |
|---|---:|---|
| 0 / `1e-10` | 0.02% | about one false alarm per 5,000 benign windows |
| 1 / `1e-8` | 0.5% | about one per 200 benign windows |
| 2 / `1e-7` | 4.9% | about one in 20 benign windows |

At seed 2, the reported counts were roughly 300 false alarms versus 90 real attack windows, because benign windows greatly outnumber attack windows. Thus weak suppression is observable, but a single-zone alarm has poor precision at high BER. For this specific weak-attack condition, the practical limit is false alarms rather than a lack of signal.

The MLP recalled only about 0.4 of the p=0.01 attack windows at each BER profile; at seed 2 it kept the false-alarm rate around 0.66% by favoring the benign class. Stronger suppression (at least p=0.2) was reported as perfectly recalled at all three BER profiles, with overall MLP macro-F1 0.94. The discrepancy between the simple threshold and the MLP suggests model/decision-threshold underuse of the signal, compounded by attack-window imbalance. Class weighting, threshold selection on held-out runs, and count-based summaries (such as single-path frame count) are candidates for the final feature/model work; validate them rather than treating them as proven fixes. With fixed window duration and rate, a count may be a scaled version of a fraction, so standardization and threshold choice also need inspection.

#### Updated interpretation and next work

The 100 ms BER-aware early check does not include cross-zone residuals or the final `extract_features.py` layout. It shows that at spec-target BER weak suppression has very few false alarms, while at the high-BER stress setting random link loss creates frequent confounds. The three BER/load profiles are deliberately composite conditions, so the current evidence does not isolate BER's causal contribution.

Independent bit errors do not create a shared common-mode signal for residuals to cancel. Cross-zone comparison may still help detect a persistent target-zone pattern over time, but the weak-suppression figures do not demonstrate that. The subtle-delay variant (checklist task 22) is now complete; its within-zone results show a shared per-seed load effect in skew/cadence, making it the planned test of whether sibling residuals add value. The revised criterion remains: residual performance should be at least as good as within-zone performance, and the experiment should test whether residuals add value on subtle delay.

#### Dataset generation status and target

The 23-run no-BER early-check dataset and 63-run BER-aware early-check analysis are diagnostic datasets using provisional 100 ms windows and standalone within-zone features. They are not the final trainable FRER dataset: there are no sibling residuals, and the features have not been aligned with `extract_features.py`.

At the time of the earlier Step 7/8 analysis, the final trainable FRER dataset was not ready. This was resolved in Step 9: `frer_extract.py` generated the comparison dataset and within-zone, residual-only and combined feature sets were evaluated. The larger integrated multiclass dataset and the 03b dataset-depth work remain separate project work.

The original handoff target for the core of 03b and 03c was Friday, 4 December 2026. This is the project target, not evidence that the remaining delay dataset and comparison are complete.

### 8.11 Step 8 — within-zone subtle-delay detection curve (complete)

#### Attack implementation and run design

`FrerProbeMerger.ned/.cc` now supports `attackMode = "delay"` in addition to suppression. In delay mode, the selected member copy is held for `attackDelay` microseconds, then passed through normal FRER merge/elimination. No copy is intentionally lost; the attack changes arrival skew, cadence timing and potentially which path arrives first. Each delayed copy is logged as `event=delayed`, which is ground truth for labeling only and must never be a feature.

`Frer_Delay_Demo` targets zone RR's short member `frerRR_swFR` with a 5 µs delay from 4–6 s. `Frer_Delay` sweeps the short member in each of five zones across 0.25, 0.5, 1 and 2 µs at three BER/load seeds: 5 × 4 × 3 = 60 sweep runs. A first, larger-delay exploration used 2/5/10 µs; the 2 µs result was already conspicuous because the benign short copy normally leads by about 1.3 µs, so the final sweep concentrated below and around that crossover. The reported Step 7+8 analysis uses 100 ms windows and within-zone features only; it contains no cross-zone residual test and is not yet the final `extract_features.py` dataset.

#### Demo and feature behavior

The 5 µs RR demo delivered without loss and logged 2,000 delayed copies. Across the 7,000 total frames, the RR short path arrived first 4,762 times, compared with about 6,400 first arrivals in other zones, because the long-path copy wins more often during the attack interval.

For the final delay curve, `skew_mean` is the only feature that retains useful sub-2 µs information. The AUC values below are direction-corrected (`1 −` the printed AUC) because delaying the short member lowers the long-minus-short skew. Loss-based features stay at chance because no copies are dropped. `long_first_frac` is informative mainly at 2 µs, where the arrival order flips; cadence and `skew_std` add little signal in these windows.

| Delay | Direction-corrected `skew_mean` AUC | MLP recall, all seeds | Seed 0, low load | Seed 1, mid load | Seed 2, high load |
|---:|---:|---:|---:|---:|---:|
| 2 µs | 0.977 | 0.93 | 0.99 | 0.80 | 1.00 |
| 1 µs | 0.929 | 0.45 | 0.67 | 0.42 | 0.27 |
| 0.5 µs | 0.790 | 0.28 | 0.51 | 0.22 | 0.12 |
| 0.25 µs | 0.675 | 0.04 | 0.08 | 0.01 | 0.04 |

The table shows a smooth strength curve: 2 µs is readily detected, 1 µs is partly detected, 0.5 µs is mostly missed and 0.25 µs is nearly invisible to the within-zone MLP. For 1 µs, recall falls from 0.67 under low load to 0.27 under high load; for 0.5 µs it falls from 0.51 to 0.12. At 2 µs, the per-seed values are not monotonic (0.99/0.80/1.00), so describe the load trend as strongest for the subtler 1 and 0.5 µs cases rather than claiming every delay level falls monotonically.

The reported false-alarm rate for the delay MLP is 0.13–0.24%. At 1 µs, `skew_mean` alone has AUC 0.929 while MLP recall is 0.45; this gap suggested the MLP was conservative on minority attack windows. Step 9 addressed imbalance by oversampling attack rows in training. The completed feature-set results are reported in §8.13; threshold selection for deployment remains a separate operating-point choice.

#### Step 7 and 8 checklist conclusion

The combined Step 7/8 report covers 124 runs with BER and per-seed load, using 100 ms windows and within-zone features only:

- Suppression at p ≥ 0.2 was reported with recall 1.0 across BER levels.
- Suppression at p = 0.01 remained observable as single-path frames, but benign bit-error losses created false alarms. Within-zone MLP recall was about 0.4, and a simple single-path threshold's false-alarm rate reached 4.9% at BER `1e-7`.
- Delay detection ranged from 0.93 recall at 2 µs to 0.04 at 0.25 µs; recall for subtle delays also fell as the per-seed load rose.

Thus strong FRER attacks can be detected within one zone. Sub-microsecond delay is largely invisible to the tested within-zone MLP. The shared per-seed load is a plausible source of degraded local detection and a reason residuals may help, but that is **not yet proven**: all reported Step 7/8 models are within-zone only. The conclusion for CARAZONE must wait for Step 9's direct comparison.

#### Step 9 and dataset status

The 124-run Step 7/8 analysis was diagnostic evidence, not the final integrated FRER dataset. Step 9 has since built and evaluated the three comparable feature sets—within-zone, residual-only and combined—using run-grouped validation; see §8.12–8.13. The original Step 7/8 results remain useful for the within-zone delay curve but should not be mistaken for the final Step 9 comparison.

The 124 total is consistent with 63 BER-aware suppression runs + 60 delay-sweep runs + one 5 µs demo. Confirm that accounting against the manifest; it does not by itself resolve the 63-run versus 90-run planned suppression matrix gap recorded in §8.10. The original handoff target for core 03b/03c work remains Friday, 4 December 2026; Step 9's FRER feature-set comparison is now complete, while the broader integrated multiclass dataset and remaining 03b work should be tracked separately.

### 8.12 Step 9 — FRER feature extraction and sibling residuals

`frer_extract.py` is the bridge from the C++ probe's per-copy `.frer.csv` logs to a classifier-ready FRER table. It produces one record for each run, zone and time window. The FRER feature-set comparison using this extraction is now complete; the broader integrated multiclass dataset remains a separate project step.

#### Windowing, features and labels

The script defaults to 250 ms windows with a 125 ms stride, so neighboring windows overlap by half. It computes a window for all five zones before moving on, allowing each zone to be compared with its siblings in that same time interval. The grid starts at exact stride multiples. This is the schema stated in the script; the earlier Step 7/8 diagnostic tables used 100 ms windows and should not be conflated with this Step 9 extraction.

Each zone-window has 22 within-zone features, all derived from observable `accepted` and `discarded` events at that zone's merge switch:

- Per-member copy counts and sequence deviation from the expected count.
- Accepted-frame count, single-path count and fraction, duplicate ratio, and out-of-order count.
- Fraction of frames whose long-path copy arrived first.
- Long-minus-short arrival skew statistics: mean, standard deviation, minimum and maximum.
- Short- and long-path cadence mean, standard deviation and maximum gap.
- Timeout and duplicate/out-of-order flags.

The attack log events `suppressed` and `delayed` are used only to create ground-truth labels. A window is labelled redundancy (class 4) only for the attacked target zone when such an event occurs in that window; all other zone-windows are benign (class 0). Thus attack labels are not leaked into the measured features. Run metadata retains attack type, strength and seed for sliced evaluation.

This preserves useful count information alongside fractions. For example, a single missing copy in a window of roughly 250 frames can look tiny as a fraction, while `single_count = 1` still records the event. The two measures support evaluating weak suppression in the presence of BER. Delay attacks, by contrast, do not intentionally remove copies, so their main observable signal is in the skew and arrival-order features. Sequence anomaly flags are included for future robustness; they may remain zero in the current traffic and attack runs.

#### Sibling residual construction

For every within-zone feature, the script creates a corresponding `sibling_residual_frer_*` value:

`target zone's feature − median(feature in the other four zones, same run and window)`

The median gives a reference from the four sibling zones and is less sensitive than a mean to one unusual sibling. The `frer_*` columns answer whether a zone's own observed FRER behavior looks unusual; residual columns ask whether it differs from the rest of the vehicle at that moment. `frer_active` is 1 for these FRER rows. It reserves a fixed schema so FRER and gPTP-only rows can later be combined, with inactive FRER columns represented as zero.

The extraction code also checks that an attacked run's labels occur only in its target zone, that zones have equal window counts, and that feature columns contain no NaNs. It skips logs that end materially before their expected simulation limit so an interrupted run is not mistaken for benign data. These are dataset-integrity checks, not model-performance results.

#### Comparison design and status

The completed comparison uses within-zone FRER features only, sibling residuals only, and both together. Validation is five-fold cross-validation grouped by simulation run, so no window from a held-out run appears in training. Attack rows are oversampled in training. The MLP is the planned model; logistic regression is included as a cross-check. Results are reported below. The future real-time C++ collector should reproduce the observable features; the attack-only `suppressed`/`delayed` labels must remain unavailable to that collector.

### 8.13 Step 9 — FRER residual comparison (complete)

#### Dataset and validation

The comparison contains 33,360 zone-windows from 120 runs, including 1,926 attack windows. It evaluates three input sets: 22 within-zone features, 22 sibling residuals, and the combined 44 features. Five-fold validation is grouped by run to prevent windows from the same run leaking across train and test. Attack rows are oversampled in training to balance the classes. Logistic regression serves as a cross-check against the MLP.

#### MLP results

| Metric | Within-zone | Residual-only | Both |
|---|---:|---:|---:|
| All attacks, AUC | **0.933** | 0.900 | 0.924 |
| Suppression, AUC | **0.967** | 0.964 | 0.956 |
| Delay, AUC | **0.903** | 0.844 | 0.896 |

| Attack strength | Within-zone recall | Residual-only recall | Both recall |
|---|---:|---:|---:|
| Suppression p = 1 | 1.00 | 1.00 | 1.00 |
| Suppression p = 0.2 | 1.00 | 1.00 | 1.00 |
| Suppression p = 0.01 | 0.77 | 0.77 | 0.72 |
| Delay 2 µs | 0.95 | 0.89 | 0.99 |
| Delay 1 µs | 0.89 | 0.90 | 0.91 |
| Delay 0.5 µs | **0.81** | 0.66 | 0.79 |
| Delay 0.25 µs | **0.34** | 0.24 | 0.30 |

Logistic regression showed the same overall pattern: the feature-set results were within approximately 0.01 of one another, and within-zone was not outperformed. The reported false-alarm rate was about 5% across feature sets. This is associated with training on balanced classes; deployment thresholds should be chosen for the intended false-alarm/recall tradeoff using held-out validation data. AUC is useful here because it compares ranking quality independently of a single threshold.

#### Why sibling residuals did not help

Benign `skew_mean` correlations between zones in the same window range from −0.06 to +0.03, effectively no window-by-window shared movement. Subtracting the sibling median reduced standard deviation only slightly:

| Zone | Before residual | After sibling-median residual |
|---|---:|---:|
| FL | 0.222 µs | 0.216 µs |
| FR | 0.221 µs | 0.211 µs |
| RL | 0.360 µs | 0.331 µs |
| RR | 0.454 µs | 0.429 µs |
| C | 2.196 µs | 2.179 µs |

In this traffic model, each zone's FRER timing is mainly affected by cross-traffic and bit errors on its own links. The per-seed load changes the noise level but does not move all zones together window by window. With little common-mode variation to cancel, sibling subtraction removes little local noise and may add noise from the other zones. This explains why residual-only performance is similar or worse. It is a measured property of the tested setup, not evidence that residuals can never help under different shared disturbances.

This differs from gPTP: the zones follow a common grandmaster, so sibling comparisons expose divergence from a shared network reference. The results support using cross-zone residuals for gPTP and local features for FRER in the current architecture and traffic model.

#### Interpretation, limits and report conclusion

The FRER residual criterion is not met as “residuals improve detection.” The practical criterion is satisfied in the limited sense that residuals are not required for effective FRER detection in this setup: within-zone features match or outperform them overall, including for sub-microsecond delay. The final report should state the result directly rather than force a positive residual finding. The two difficult cases—1% suppression at high BER and 0.25 µs delay—remain hard within one zone, and residuals did not recover their signal.

The conclusion is limited to the modeled benign traffic, where cross-traffic is independent by zone. A shared disturbance, such as a network-wide burst or congestion on a ring link used by several zones, could create common-mode variation and change the result; this is suitable future work, not a reason to introduce such traffic merely to make residuals appear useful. Zone C also has much larger skew variation (2.196 µs standard deviation) than corner zones because its stream shares links with periodic camera and lidar traffic. This zone-specific baseline should be noted in the report.

Practical implication: FRER detection can run locally at each zone controller, without sibling feature exchange, while the combined project dataset retains residual columns needed for gPTP and for a consistent schema. The experiment's answer is protocol-dependent: gPTP benefits from sibling residuals; FRER, under the tested local-disturbance conditions, does not.

