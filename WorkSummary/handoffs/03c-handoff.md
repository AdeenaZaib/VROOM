# CARAZONE — Iteration 03c handoff (FRER on the 5-zone ring)

Context for starting a new chat focused on 03c. Written 1 Dec 2026, updated the same evening.

## Project in one paragraph
CARAZONE (FYP26-113-VROOM): federated IDS for TSN zonal vehicle networks. OMNeT++ 6.4.0 + INET 4.7.0. Core idea: an attack in one zone makes it diverge from its sibling zones, so **cross-zone sibling residuals** (this zone minus the other zones) are the key features. Iteration 03 proved this for gPTP: cross-zone features beat within-zone by +0.43 to +0.49 macro-F1 across three models (decision gate passed).

## Current status
- 5-zone ring topology built and structurally checked (single-link-cut partition test passes → disjoint paths exist).
- gPTP attacks (delay, drift, SyncStarvation) already migrated to and run on the ring.
- gPTP features in `extract_features.py` with cross-zone residuals (window-outer, zone-inner construction).
- 03b (gPTP dataset depth) runs in parallel and is independent of 03c.
- Target: core of 03b + 03c by Friday 4 Dec.

## Scope decisions (do not re-open)
- Attacks are gPTP + FRER only. **No PSFP.** No traffic features (bandwidth/frame size) from Meyer 2024a.
- **One** FRER attack class for this iteration: selective suppression (or delay) of one member of a replicated stream in a single target zone.
- Supervised multiclass MLP; FedAvg via Flower comes in Iteration 04.
- A real-time C++ collector (in-simulation feature extraction for live detection) is wanted; it must exactly match `extract_features.py`.

## 03c tasks (from the shared checklist sheet, tasks 14–30)
1. Choose replicated streams. **Give every zone at least one received replicated stream** (otherwise no siblings to compute residuals against). Keep streams comparable (period, frame size, similar clockwise vs counter-clockwise hop difference), or normalise skew by each zone's benign mean.
2. Configure 802.1CB: sequence generation at talkers, recovery at listeners. Split at source zone controller, merge at destination zone controller. Use **manual** path configuration (template: `inet/showcases/tsn/framereplication/`).
3. Benign baseline with FRER on: sent = received, zero loss; duplicates eliminated = frames sent; both ring directions carry the stream; gPTP offset unchanged vs FRER-off baseline; record the 4 behavioural checks (report §5.5.6). Optional demo: cut one ring link mid-run (scenario manager) → zero loss.
4. Logging: before the merge, per member copy: arrival time, path/ingress interface, sequence number. After the merge: accepted copy, discarded duplicates. Check `grep -rn "@signal" inet/src/inet/protocolelement/redundancy/`; if insufficient, write a small listener reading packet tags (reusable in the C++ collector).
5. Measure the benign arrival-skew envelope per zone.
6. Implement the attack: suppress one member in a target zone (configurable zone, stream, start/stop, probability; labelled).
7. **Early check (checklist task 23):** test whether within-zone FRER features already detect suppression (likely: cadence gap, skew jump). Run this early; the result decides step 8.
8. **Delay variant (task 22):** if step 7 shows local detection works, the subtle-delay variant (delay one member, kept inside the benign skew envelope) becomes **required**, because it is the case where cross-zone comparison may add value.
9. Features in `extract_features.py`: inter-member arrival skew, sequence deviation (observed − expected), per-member inter-arrival cadence; windowed mean/std/max on the same window as gPTP; discrete flags (duplicate/out-of-order, timeout); cross-zone sibling residuals; fixed column layout across zones with a 0/1 FRER-active indicator. **Keep both within-zone and residual FRER columns.**
10. FRER dataset (benign + attack × seeds), evaluation (see below), merge into the full multiclass dataset.

## Evaluation and exit criterion
Original criterion: FRER residual features reach macro-F1 > 0.90 on the redundancy attack class while the corresponding within-zone features remain at chance.

Agreed approach (task 29): the goal is to **test whether cross-zone comparison adds value, not to force a result**. Run three feature arms — within-zone only, residuals only, both — at two attack strengths: plain suppression and the subtle delay. If within-zone features already detect suppression, revise the criterion (e.g. "residual ≥ within-zone", or residuals add value on the subtle delay) and report honestly.

Local per-zone detection is acceptable and breaks nothing: each zone still trains the same model locally for FedAvg, the feature vector keeps both families, zone attribution is preserved, and local features need no sibling exchange (slightly lower detection latency in the collector).

Framing for the report (task 38): gPTP is a network-wide shared clock, so deviations are only visible relative to siblings → cross-zone comparison is essential. FRER is per-stream with a known specification (sequence numbers, cadence), so strong attacks are visible locally; cross-zone comparison may matter only for subtle attacks. Conclusion: the right detection scope depends on the protocol.
