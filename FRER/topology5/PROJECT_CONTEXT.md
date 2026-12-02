# CARAZONE Project Context and Handoff

**Last updated:** 2 December 2026 (Asia/Karachi)  
**Current project folder:** `/Users/Adeena/Documents/VROOM/FRER/topology5/`  
**Purpose:** Self-contained context for a new ChatGPT conversation continuing CARAZONE, especially Iterations 03b and 03c. Treat this as a project handoff, not as permission to change the scope decisions below.

## 1. Executive summary

CARAZONE (FYP26-113-VROOM) is a federated intrusion-detection project for time-sensitive networking (TSN) in a zonal automotive network. It uses a five-zone ring simulated in OMNeT++ and INET. The central research idea is that an attack in one zone makes that zone behave differently from its sibling zones. Therefore, **cross-zone sibling residuals**—a zone's features compared with equivalent features from the other zones—may reveal attacks better than looking at a zone alone.

Iteration 03 established this principle for gPTP clock-synchronization attacks. Across three models, cross-zone features reportedly improved macro-F1 over within-zone features by about **0.43–0.49**, passing the decision gate. Iteration 03c extends the experiment to FRER (IEEE 802.1CB frame replication and elimination) on a five-zone ring. The benign FRER configuration and all four baseline behavior checks have been reported as passing. A corrected clock-reference check found a worst node-to-grandmaster offset of **458 ns** with FRER both on and off.

The latest reported Step 4 rerun directly logged both copies at every merge switch and confirmed both paths carried all 10,000 delivered frames in the 10-second run. Step 5 initially measured exactly constant benign arrival skew (zero standard deviation) in every zone, making a subtle-delay attack easy to detect locally. The current `gen_topology.py` and generated `frer.ini` now enable randomized application phases and background traffic to introduce benign variability. That revised setup is present in the source files, but its new envelope results have **not yet been reported in this conversation**. Treat validation of that setup as the immediate next task.

## 2. Research objective and detector concept

### Project objective

Build a reproducible simulation and data pipeline for a federated IDS that detects attacks in zonal TSN networks. The system should use protocol-level behavior, not only gross packet-loss or traffic-volume signals, and should test whether peer-zone comparisons help identify an attacked zone.

### Residual principle

For each zone and measurement window, create a consistent feature vector. Compare the target zone's value with the corresponding values from sibling zones. A compromised zone should diverge while benign zones remain comparatively aligned. In the gPTP work, this cross-zone approach substantially outperformed within-zone features.

### Learning plan

- Supervised **multiclass MLP** is the planned model.
- FRER features should be evaluated as within-zone features and as cross-zone sibling residuals.
- The 03c exit target is residual-feature macro-F1 **greater than 0.90** on the redundancy-attack class. The plan also hypothesizes that the corresponding within-zone features stay near chance. This is a hypothesis to test, not a result to force: if local features detect the attack, report that and compare residual performance honestly.
- Flower/FedAvg federation is planned for **Iteration 04**; the present 03c task is the data and model evidence, not the federated training implementation.

## 3. Scope decisions already made

Keep these decisions fixed unless the project owner explicitly changes them:

- Attack families in scope: **gPTP and FRER only**.
- No PSFP.
- Do not use Meyer 2024a traffic-volume or frame-size features as detector features. The current Step 5 generator adds best-effort traffic only to produce benign path/load variation; it is not part of the FRER feature set.
- One FRER attack class for this iteration: selectively suppress or delay one member copy of a replicated stream in one target zone. A link cut is a resilience demonstration, not a substitute for this attack class.
- Use a supervised multiclass MLP for this evaluation. FedAvg comes in Iteration 04.
- A real-time C++ collector is desired and must match `extract_features.py` exactly. First settle and validate the offline feature definitions.
- Every zone must receive at least one comparable replicated stream so it has FRER sibling measurements.
- The 03b gPTP dataset-depth work is independent and can proceed in parallel with 03c.

## 4. Simulation architecture

### Network model

The generated NED network is `ZonalRingTopology`. It contains five TSN switches: `swFL`, `swFR`, `swRL`, `swRR`, and `swC`; four corner zones and a central/cabin zone; 25 endpoint ECUs; zonal controllers; `centralCompute`; `connectivityGateway`; and `masterClock`. The ring links are FL–FR, FR–RR, RR–RL, and RL–FL. The center switch `swC` connects to `swFL` and `swFR`, giving flows from/to the center two directions around the ring. The generator structurally checks connectivity and that a single switch-link cut does not partition the network.

The static gPTP synchronization tree is rooted at `masterClock`, then goes to `swC`, then `swFL` and `swFR`, and onward to `swRL` and `swRR` and endpoint devices. The ring cross-links are not used in this static gPTP tree. INET's gPTP port roles are explicitly configured; the setup does not depend on BMCA selecting a tree.

Ordinary baseline UDP traffic includes brake control, front camera, powertrain control, rear-left lidar, and V2X traffic, all delivered to `centralCompute`. The 03b baseline configuration is kept separate from the new 03c corner FRER flows.

### Technologies

- OMNeT++ **6.4.0**
- INET **4.7.0**
- C++ custom module `FrerProbeMerger`, extending INET's `StreamMerger` while preserving its elimination behavior and adding per-copy logging
- Python topology/config generator and result-analysis utilities
- Simulations are run on macOS (Apple M4 per the existing findings note)

## 5. Implementation map

The current folder contains the following project files:

| File | Purpose / status |
|---|---|
| `gen_topology.py` | Editable source of truth for zones, links, baseline flows, FRER stream definitions, route computation and validation. Generates `ZonalRingTopology.ned`, `omnetpp.ini`, `frer.ini`, and `frer_streams.json`. Also contains current Step 5 variability settings. |
| `ZonalRingTopology.ned` | Generated network topology, including scenario manager. Regenerate from the Python source rather than editing by hand. |
| `omnetpp.ini` | Generated 03b/basic baseline: topology, gPTP, ordinary traffic and vector/scalar recording. Current simulation limit in the file is 2 s; reported 03c runs were 10 s, using a runtime override or equivalent run setting. |
| `attacks.ini` | Includes `omnetpp.ini` and `frer.ini`, then declares the older gPTP/FRER attack configs and gPTP asymmetric-delay configs. |
| `frer.ini` | Generated FRER-off, FRER-on ring, and link-cut configurations; includes manual paths and enables `FrerProbeMerger` logging. |
| `frer_streams.json` | Generated zone-to-stream/path map used by analysis scripts. |
| `FrerProbeMerger.ned`, `FrerProbeMerger.cc` | Drop-in merger probe. Logs time, node, stream, member path, ingress interface, sequence number, and whether each copy was accepted or discarded. |
| `Makefile` | OMNeT++ project makefile. It currently has `INET_4_7_0_PROJ=../inet-4.7.0`; check that this relative path matches the new project location before building locally. |
| `frer_check.py` | Checks delivery, exact duplicate elimination, direct per-member counts when a `.frer.csv` exists, ordinary-flow delivery and gPTP offsets against the grandmaster. |
| `frer_envelope.py` | Computes per-zone long-minus-short arrival skew and per-path cadence spread from the merger CSV, with a 0.5 s warm-up. |
| `run_experiments.py` | Runs configs and appends labels to `results/manifest.json`. Its scenario registry predates 03c and does not currently include `Frer_Ring`, `FrerOff_Traffic`, `Frer_Ring_LinkCut`, or the newer delay configs. Update it before relying on it to batch-label these runs. Its default INET path is also a placeholder to check. |
| `FINDINGS.md` | Earlier work log plus the 03c history and Step 4/initial Step 5 findings. It contains older 2-second notes; the later 03c section supersedes those where they conflict. |
| `README_attacks.md`, `HOWTO_run.md` | Earlier scenario and setup instructions. Some listed scenario names/statuses are stale relative to the 03c generated configs; use current `.ini` and Python source as implementation truth. |
| `csv/` | Small CSV exports from earlier analysis. `csv/frer_check.csv` currently contains only a header; the latest 03c raw `.sca`, `.vec`, and `.frer.csv` outputs are not present in the folder inventory. |

### Topology generator behavior

`gen_topology.py` validates that the graph is connected, checks single-link-cut survivability, verifies endpoint port counts and flow endpoints, requires a received FRER stream for every zone, checks port conflicts, and computes a shortest switch path plus the shortest alternate path that is edge-disjoint from it. It writes a stable JSON mapping for the downstream checks. Generated files should not be hand-edited unless deliberately followed by regeneration changes.

### 03c FRER configuration

`FrerOff_Traffic` is the five-stream reference with FRER disabled. `Frer_Ring` turns on 802.1CB, adds sequence handling, pins two member paths per replicated stream and merges at each destination zone's switch. Ordinary flows are pinned too and MAC learning is disabled. This is required because learning can mislearn `centralCompute`'s own traffic and prevent the intended second copy from traversing its route. `Frer_Ring_LinkCut` takes the `swFL–swFR` link down from 1.0 to 1.5 seconds; this link is outside the configured gPTP tree.

The probe logs both copies at the merge point before elimination. A first-arriving copy is tagged `accepted` and forwarded; its duplicate is tagged `discarded` and eliminated. That CSV is the direct evidence for per-path transport and is the raw input for skew measurement.

## 6. Five replicated streams and routes

All five use 100-byte frames every 1 ms. Their two switch paths differ by exactly one hop. This makes the configured route geometry comparable without normalizing for hop difference.

| Zone | Stream | Talker → listener | Short path | Long path | Merge switch |
|---|---|---|---|---|---|
| FL | `frerFL` | `centralCompute → zcFL` | swC→swFL | swC→swFR→swFL | swFL |
| FR | `frerFR` | `centralCompute → zcFR` | swC→swFR | swC→swFL→swFR | swFR |
| RL | `frerRL` | `centralCompute → zcRL` | swC→swFL→swRL | swC→swFR→swRR→swRL | swRL |
| RR | `frerRR` | `centralCompute → zcRR` | swC→swFR→swRR | swC→swFL→swRL→swRR | swRR |
| C | `frerC` | `brakeECU → centralCompute` | swFL→swC | swFL→swFR→swC | swC |

The center stream reuses the existing brake stream and port 1000. The four corner streams use ports 2001–2004 and are added only in the FRER configs, preserving the 03b baseline traffic.

## 7. Feature and logging plan

### Already available from normal simulation results

- gPTP synchronized clock vectors and underlying oscillator vectors
- gPTP correction signals including `gmRateRatio`, `neighborRateRatio`, and `pdelay`
- application sent/received counts and merger duplicate counts

### FRER offline feature plan (not yet reported as implemented end-to-end)

For each zone and common time window, planned features include:

- inter-member arrival skew
- sequence-number deviation (observed minus expected)
- inter-arrival cadence for each member path
- windowed mean, standard deviation and maximum
- discrete duplicate, out-of-order and timeout indicators
- a consistent fixed feature layout across zones and a 0/1 FRER-active indicator
- sibling-zone residuals for each corresponding feature

`frer_envelope.py` currently computes skew distribution summaries and cadence standard deviations. The final feature extraction and MLP comparison remain to be completed. A separate real-time C++ collector should later reproduce the exact offline feature definitions and windows.

## 8. Experiments and results

Results below combine the existing findings file and results reported by the project owner in this conversation. Unless explicitly stated otherwise, the most recent 03c simulation outputs were run on the owner's Mac and were not independently replayed during document preparation.

### Earlier 2-second baseline and attack work

The original baseline received all configured traffic at `centralCompute` with no loss: brakeECU 2,000; cameraFront 8,000; powertrainECU 2,000; lidarRL 4,000; V2X 1,000; 17,000 total over 2 seconds. gPTP converged to within about 2 µs in that 2-second case.

Earlier gPTP drift experiments found that constant oscillator drift can be mostly absorbed by the gPTP servo: the corrected synchronized clock barely moved. The more diagnostic signals were `gmRateRatio` and, more sparsely, `neighborRateRatio` and `pdelay`. A 2,000 ppm drift shifted `gmRateRatio` to about 0.998 from roughly 1.0. Drift sweeps were configured at 500, 2,000, 5,000 and 10,000 ppm and were reported to show a monotonic rate-ratio response.

Earlier single-stream FRER experiments used `brakeECU → centralCompute`, splitting at `swFL` and merging at `swC`. At 2 seconds, `swC` eliminated 2,000 duplicates and delivered 2,000 frames. A 0.5-second `swFR` path outage preserved all 2,000 deliveries while reducing duplicate eliminations to 1,500 (500 frames had no surviving duplicate). A same-port flood from `radarFL` did not match the protected FRER stream identity and passed to the application, increasing sink receipts from 2,000 to 12,000 while elimination remained 2,000.

The config-level `Gptp_Drift_Timed` scenario is present but was reported to fail because INET does not allow its oscillator `driftRate` parameter to be changed at runtime. This is an INET mutability constraint. Time-varying protocol-level attacks would require a C++ change.

The current `attacks.ini` also contains asymmetric-delay scenarios (`Gptp_Delay_Leaf`, `Gptp_Delay_Uplink`, `Gptp_Delay_Sweep`), but this handoff does not have validated result summaries for them. Do not infer their success from the fact that configs exist.

### 03c baseline checks (10 seconds)

`frer_check.py` defines the baseline checks:

1. **Zero loss:** receiver count matches sender count, allowing one final in-flight frame.
2. **Exact elimination:** merge-switch duplicate count equals delivered frame count.
3. **Both directions:** every member path carried each delivered stream frame; the `.frer.csv` gives direct path counts, while without it the script only infers this from duplicate totals.
4. **gPTP unchanged:** compare each non-grandmaster clock to `masterClock`, then compare FRER-on and FRER-off maxima after a 0.5 s warm-up.

The reported 10-second `Frer_Ring` run passed all four checks. Every stream sent 10,001, delivered 10,000, and eliminated 10,000 duplicates at its merge switch. Both short and long paths carried 10,000 copies for every zone. Ordinary flows also arrived with only the final in-flight frame difference:

| Sink app / port | Sent | Received |
|---|---:|---:|
| centralCompute.app[1] / 1001 | 40,001 | 40,000 |
| centralCompute.app[2] / 1002 | 10,001 | 10,000 |
| centralCompute.app[3] / 1003 | 20,001 | 20,000 |
| centralCompute.app[4] / 1004 | 5,001 | 5,000 |

First arrival was the short path for all 10,000 frames in FL, FR, RL and RR. In zone C, the short path arrived first only once; the long path arrived first 9,999 times. The reported explanation is contention on `swFL → swC`, which also carries camera and lidar traffic, allowing the longer `swFL → swFR → swC` route to win the arrival race. Both paths nevertheless carried every frame, so delivery and redundancy checks passed.

The FRER-on/off comparison used 37 clocks (all nodes except `masterClock`) after the 0.5-second warm-up. The largest increase in maximum absolute node-to-grandmaster offset was reported as 0.0 ns (50 ns tolerance); worst offset was 458 ns in each run. This means FRER had no measurable gPTP effect at the reported precision.

### Link-cut resilience demonstration

For the 10-second link-cut run, the `swFL–swFR` link was unavailable from 1.0 to 1.5 seconds. FL, FR and C each had exactly 500 frames arrive by one path only, matching 0.5 seconds × 1,000 frames/s, while no frames were lost. RL and RR were untouched. This is a resilience demonstration and does not replace the selected selective-member suppression/delay attack.

### Clock-reference correction

An earlier check incorrectly compared every node to simulation time and showed about 31 µs by 10 seconds. The `masterClock` grandmaster itself uses a `RandomDriftOscillator` and drifts from simulation time (about 30.6 µs at 9.875 s in the examined run). Synchronized nodes follow it, so the shared drift was mistakenly labeled a gPTP error. The corrected check uses each node's synchronized clock minus the grandmaster clock. Its reported maximum was 458 ns (about 0.46 µs), with `zcRL` the worst node around 6.6 s in the examined run. For feature extraction, compare against the grandmaster rather than simulation time when the desired signal is synchronization error. Common-mode residuals could cancel shared drift, but simulation-time offsets still mix oscillator drift into local features.

### Step 4 direct-copy logging rerun

The `FrerProbeMerger` C++ module was built and loaded locally, then `Frer_Ring` was rerun with `-l ./ring`. This changed check 3 from an inference based on duplicate counts to a direct per-path count from the `.frer.csv`. The rerun passed all four checks and logged 10,000 copies on each path in all five zones. See the arrival-order summary above for the center-zone first-copy exception.

### Step 5 initial benign envelope result and current source changes

The first `frer_envelope.py` measurement on the deterministic benign run found exactly constant arrival skew in every zone: standard deviation zero, with the same timing pattern for each frame. Traffic started periodically at time zero and the corner FRER streams did not share links with other traffic. Under that setup, there is no measured benign spread inside which to hide a subtle delay, so a small delay could be locally obvious. Repeating identical deterministic runs with different seeds might also reproduce identical FRER traces.

**Current implementation state from file inspection (not yet a validated result):** `gen_topology.py` now has `FRER_VARIABILITY = True`, and generated `frer.ini` reflects it. The config assigns each application's start offset uniformly over 0–1 ms and adds six best-effort flows (four center-to-corner and two camera-mirror uplinks) on the FRER paths. Packet sizes are randomized from 200 to 1,400 bytes and inter-arrival intervals are exponential with mean `300 us / (1 + repetition)`. This is meant to create benign path-load and phase variability. The earlier zero-width measurement predates this source configuration; rerun the FRER-on configurations and `frer_envelope.py` before deciding whether the problem is solved. Use repetitions/seeds intentionally and preserve the resulting raw logs.

## 9. Current progress snapshot

### Completed or reported complete

- Five-zone ring topology built and structural single-link-cut partition test passes.
- gPTP drift and delay configs are present; the earlier project handoff reports gPTP delay, drift and SyncStarvation scenarios migrated to/running on the ring. However, no SyncStarvation config is visible in the current `attacks.ini`; resolve this discrepancy before claiming it is runnable from this checkout.
- Five comparable FRER streams defined, generated paths stored, and 03c FRER-on/off/link-cut configs generated.
- Baseline normal-run delivery, exact elimination, both-path use and gPTP non-interference checks reported as passing in the 10-second run.
- Link-cut resilience demo reported zero loss.
- C++ per-member merger probe built and used for the Step 4 rerun.
- Correct clock reference established: node minus grandmaster, not node minus simulation time.

### In progress

- Step 5: validate the revised variability design in the current generator and measure the benign skew/cadence envelope for every zone. The revised source is present; output values are not yet in this handoff.
- Determine whether repeated configurations/repetitions produce meaningful benign variation while preserving zero loss and valid gPTP comparison behavior.

### Remaining

1. Run the current `Frer_Ring`/`FrerOff_Traffic` configurations at the intended 10-second duration with per-copy logs and the intended repetitions/seeds.
2. Run `frer_envelope.py` for each relevant benign run; retain the output table and CSV. Check skew width, standard deviation and cadence spread by zone.
3. If benign spread is still too small, adjust background load/phase design. Do not make a subtle-delay claim without an empirical envelope.
4. Implement configurable selective suppression of one member copy in one target zone/stream (target, start/stop, probability, labelled). Delay remains optional and should be designed relative to the measured benign envelope.
5. Run the early within-zone versus cross-zone residual detection comparison. If suppression is locally obvious, preserve that result and phrase the conclusion honestly.
6. Define/finalize FRER window features in `extract_features.py`: arrival skew, sequence deviation, member cadence, window mean/std/max, discrete flags and active indicator, with fixed columns and sibling residual construction.
7. Build benign and attack datasets across controlled seeds/repetitions; evaluate the macro-F1 exit target and compare local features fairly with residual features.
8. Merge FRER rows with the gPTP multiclass dataset. Keep this separate from the parallel 03b data-depth work until the relevant datasets are ready.
9. Build the real-time C++ collector and verify it exactly matches the offline extractor's windows, columns, labels and residual calculations.
10. Update `run_experiments.py` scenario metadata and its INET path for the new project location; check the Makefile INET path; reconcile the missing SyncStarvation config; keep the run manifest and raw artifacts with the project.
11. Write the report account of §5.5.6 and clearly separate the benign link-cut demonstration from the actual FRER attack experiment.

The original project handoff targeted the core of 03b and 03c by Friday, 4 December 2026. Treat this as the original target date, not as evidence that the remaining tasks are complete.

## 10. How to continue a simulation session

On the Mac, activate the same OMNeT++ environment as before (`source setenv`) and ensure `$INET` points at the INET 4.7.0 checkout. From this project folder, launch `attacks.ini` (it includes both generated baseline and FRER configurations). Example command shape:

```bash
opp_run_release -u Cmdenv -c Frer_Ring \
  -n .:$INET/src -l $INET/src/INET -l ./ring \
  --cmdenv-log-level=warn --sim-time-limit=10s attacks.ini
```

Use the equivalent `FrerOff_Traffic` config for the clock reference. After result files are written, the analysis commands are:

```bash
python3 frer_check.py "results/Frer_Ring-#0" \
  --ref "results/FrerOff_Traffic-#0"

python3 frer_envelope.py "results/Frer_Ring-#0" \
  --csv results/Frer_Ring-skew-envelope.csv
```

Result stems vary with OMNeT++ repetition/run naming; use the actual matching `.sca`, `.vec` and `.frer.csv` stems. To test link resilience, use `-c Frer_Ring_LinkCut` and `--linkcut` with the checker as appropriate. The source comments show the intended checker options. The command above is a usage template, not a claim that it was run during this document update.

## 11. Evidence and interpretation rules for the next conversation

- Distinguish **source/config present**, **run reported by the owner**, and **independently inspected raw output**. The 03c numeric results in this handoff are owner-reported; the raw 10-second `.sca`, `.vec`, and `.frer.csv` files were not present in the current file inventory.
- The current generator enables benign variability, but the reported zero-skew result is from the earlier deterministic setup. Do not conflate them.
- A duplicate eliminated by FRER is a redundant copy, not a lost application frame.
- “Both directions” means direct evidence that the member copies traversed both paths before merge; a duplicate count alone is inferential. The Step 4 log now supplies direct path counts for its run.
- Clock synchronization error means node clock relative to `masterClock`; simulation-time drift of the grandmaster is not a gPTP synchronization error.
- Do not claim the 03c attack exit criterion is achieved yet. The selected attack class, dataset and model comparison remain outstanding.
- Preserve previous project history in `FINDINGS.md`; this context document is the concise operational handoff to read first in a new conversation.
