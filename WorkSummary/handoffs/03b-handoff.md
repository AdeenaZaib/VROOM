# CARAZONE — Iteration 03b handoff (gPTP dataset depth)

Context for starting a new chat focused on 03b. Written 3 Dec 2026.

## Project in one paragraph
CARAZONE (FYP26-113-VROOM): federated intrusion detection for TSN zonal vehicle networks, built in OMNeT++ 6.4.0 + INET 4.7.0 on a 5-zone ring topology. Core idea: an attack in one zone makes it diverge from its sibling zones, so **cross-zone sibling residuals** (a zone's value minus the other zones' values in the same window) are key features for gPTP. Iteration 03 showed this: cross-zone features beat within-zone features by +0.43 to +0.49 macro-F1 across three models (decision gate passed).

## gPTP attacks
- **Delay**: asymmetric link delay (e.g. on an uplink).
- **Drift**: clock drift on a victim node (e.g. 2000 ppm and weaker).
- **SyncStarvation**: Sync messages withheld from the victim.

## Windowing and features
- Windows of **0.25 s**, step **0.125 s**, starting at 0.
- Per window, gPTP features from each node's own clock state: offset from the grandmaster (`offGM_*`), peer delay (`pdelay_*`), rate ratio (`gmrr_*`: mean / std / min / max / slope), and Sync cadence / sample count (`n_samples` / `n_clock`).
- Cross-zone residuals: each zone's value minus its siblings' values in the same window (as in Iteration 03).
- Metadata columns (not model inputs): run_id, config, seed, intensity, zone, window start, attack_type, is_attack.

## 03b goal (from the plan)
Extract SyncStarvation to give a genuine multiclass problem; sweep attack intensity downwards to find the detection boundary against the benign envelope; introduce differentiated per-zone traffic profiles (DEF-02).

## 03b tasks (checklist tasks 1–13)
1. **Add SyncStarvation as its own class.** Done when the label column holds benign, delay, drift and starvation.
2. **Fix the label scheme.** Keep drift and delay as separate classes; mapping written once in `extract_features.py` and stated in the report.
3. **Design DEF-02 traffic profiles** for each of the 5 zones (streams, rates, frame sizes) with deliberately different density and diversity.
4. **Implement DEF-02** in the ring `.ini`; a benign run passes the ring's behavioural checks.
5. **Non-IID check.** Per-zone feature distributions differ measurably (KS or Wasserstein distance), with a short table of results.
6. **Define intensity levels** for the sweep: drift e.g. 2000, 1000, 500, 200, 100 ppm, plus weaker delay and starvation levels.
7. **Fix the seed list.** At least 5 seeds, used for every configuration.
8. **Run the gPTP batch.** Benign + each attack × intensity × seed; all runs finish with none failed or truncated.
9. **Extract features** for the whole batch into one dataset with run_id, config, seed, intensity, zone, attack_type, is_attack.
10. **Train the multiclass detector.** Report per-class F1 and a confusion matrix.
11. **Plot the intensity sweep.** Macro-F1 vs attack intensity, marking where detection drops to chance.
12. **Report variance across seeds.** Results as mean ± std over held-out seeds.
13. **Re-run the within-zone vs cross-zone feature ablation** on the new dataset. This is a **feature** comparison with the same pooled model and the same split: (a) within-zone features only vs (b) within-zone + cross-zone residual features. Done when the Iteration 03 decision-gate result still holds, or the change is explained. (Not to be confused with Iteration 04's local-only / pooled / FedAvg training comparison.)

## Status (as of 3 Dec)
Tasks 1–9 marked done; 10–13 remaining.
