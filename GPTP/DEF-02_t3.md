# DEF-02 — Benign Traffic Profiles per Zone

**Project:** FYP26-113-VROOM · **Work package:** 03b gPTP dataset · **Task 3**
**Topology:** 5-zone TSN zonal ring (FL, FR, RL, RR, C), OMNeT++ 6.4.0 + INET 4.7.0

## 1. Purpose

The federated IDS trains one local model per zone. For federated learning to be
meaningful, the zones must produce **non-IID** data. DEF-02 therefore gives
every zone a deliberately different benign traffic profile along three axes:

- **Density**: total application payload rate (Mbps).
- **Diversity**: number of flows, and number of distinct (size, period) pairs and sizes.
- **Timing**: strictly periodic vs stochastic (bursty) inter-packet times.

The skew mirrors real zonal vehicles: a sensor-rich front, a sparse rear-left,
a V2X-facing rear-right, and a bursty cabin/central zone. Profiles are fixed at
design time (no runtime reconfiguration), consistent with the project's
certification constraint.

All flows are UDP, unicast to `centralCompute` (one sink port per flow).
Mbps = size [B] x 8 / period [s] / 10^6 (application payload only; ~66 B of
UDP/IP/Ethernet overhead per frame is added on the wire). Stochastic flows use
an exponential inter-packet time with the stated mean.

## 2. Per-zone profiles

### Zone FL — Front-Left (very high density, high diversity, all periodic)

| Source | Dest | Port | Size | Period | Mbps | Role |
|---|---|---|---|---|---|---|
| cameraFront | centralCompute | 1001 | 1200 B | 250 us | 38.40 | front camera |
| lidarFL | centralCompute | 1005 | 1200 B | 500 us | 19.20 | lidar |
| cameraMirrorL | centralCompute | 1006 | 1200 B | 500 us | 19.20 | mirror camera |
| radarFL | centralCompute | 1007 | 300 B | 1 ms | 2.40 | radar |
| brakeECU | centralCompute | 1000 | 100 B | 1 ms | 0.80 | safety control (FRER-protected, unchanged) |
| steeringECU | centralCompute | 1008 | 64 B | 2 ms | 0.26 | steering control |
| ultrasonicFront | centralCompute | 1009 | 64 B | 20 ms | 0.03 | ultrasonic |
| **Total** | | | | | **80.3** | 7 flows |

### Zone FR — Front-Right (high density, low diversity, all periodic)

| Source | Dest | Port | Size | Period | Mbps | Role |
|---|---|---|---|---|---|---|
| lidarFR | centralCompute | 1010 | 1200 B | 500 us | 19.20 | lidar |
| cameraMirrorR | centralCompute | 1011 | 1200 B | 500 us | 19.20 | mirror camera |
| powertrainECU | centralCompute | 1002 | 100 B | 1 ms | 0.80 | powertrain control |
| **Total** | | | | | **39.2** | 3 flows |

radarFR, ultrasonicFR and headlampECU are silent in the benign profile.

### Zone RL — Rear-Left (very low density, low diversity, slow periodic)

| Source | Dest | Port | Size | Period | Mbps | Role |
|---|---|---|---|---|---|---|
| lidarRL | centralCompute | 1003 | 1200 B | 5 ms | 1.92 | lidar (sparse) |
| radarRL | centralCompute | 1012 | 200 B | 5 ms | 0.32 | radar |
| ultrasonicRL | centralCompute | 1013 | 64 B | 100 ms | 0.005 | ultrasonic |
| **Total** | | | | | **2.2** | 3 flows |

### Zone RR — Rear-Right (medium density, medium diversity, one stochastic flow)

| Source | Dest | Port | Size | Timing | Mbps | Role |
|---|---|---|---|---|---|---|
| lidarRR | centralCompute | 1014 | 1200 B | 1 ms | 9.60 | lidar |
| cameraRear | centralCompute | 1015 | 1200 B | 1 ms | 9.60 | rear camera |
| radarRR | centralCompute | 1016 | 300 B | 2 ms | 1.20 | radar |
| v2xUnit | centralCompute | 1004 | 500 B | exp., mean 4 ms | ~1.00 | V2X (external-facing) |
| **Total** | | | | | **21.4** | 4 flows |

### Zone C — Center/Cabin (low density, high diversity, bursty)

| Source | Dest | Port | Size | Timing | Mbps | Role |
|---|---|---|---|---|---|---|
| infotainmentHU | centralCompute | 1017 | 1200 B | exp., mean 2 ms | ~4.80 | infotainment (bursty) |
| cameraDriverMonitor | centralCompute | 1018 | 800 B | 4 ms | 1.60 | driver-monitor camera |
| audioAmp | centralCompute | 1019 | 188 B | 1 ms | 1.50 | audio |
| instrumentCluster | centralCompute | 1020 | 128 B | 10 ms | 0.10 | cluster/HUD |
| connectivityGateway | centralCompute | 1021 | 256 B | exp., mean 50 ms | ~0.04 | OTA/diagnostics (bursty) |
| gnssReceiver | centralCompute | 1022 | 80 B | 100 ms | 0.006 | GNSS |
| **Total** | | | | | **8.1** | 6 flows |

Zone C traffic stays inside swC and never crosses a zone uplink.

## 3. Summary

| Zone | #flows | distinct (size, period) | distinct sizes | stochastic flows | payload Mbps | Density | Diversity |
|---|---|---|---|---|---|---|---|
| FL | 7 | 6 | 4 | 0 | 80.3 | very high | high |
| FR | 3 | 2 | 2 | 0 | 39.2 | high | low |
| RR | 4 | 3 | 3 | 1 | 21.4 | medium | medium |
| C | 6 | 6 | 6 | 2 | 8.1 | low | high (bursty) |
| RL | 3 | 3 | 3 | 0 | 2.2 | very low | low |

Density spans about 36x (2.2 to 80.3 Mbps). Every zone has a different
density/diversity/timing combination. Maximum leaf-link load is 38.4 Mbps on a
1 Gbps link (cameraFront), and the largest 100 Mbps-link load is 2.4 Mbps, so
no link is saturated and the benign baseline stays clean.

## 4. Expected effect on gPTP features (hypothesis for Task 5)

gPTP Sync and Pdelay frames queue behind application frames, so traffic shape
leaks into the gPTP signals (`pdelay`, `neighborRateRatio`, `gmRateRatio`):

- **FL, FR (heavy):** largest `pdelay` variance and jitter from queuing behind camera/lidar frames.
- **C (bursty):** heavy-tailed `pdelay`, with occasional spikes during bursts.
- **RR:** moderate variance, with some extra irregularity from V2X.
- **RL (sparse):** cleanest, most stable `pdelay` and rate ratios.

Task 5 tests this with per-zone KS / Wasserstein distances on the benign data.

## 5. Implementation notes (Task 4)

- Profiles live in the `FLOWS` list of `gen_topology.py`; `omnetpp.ini` is generated from it.
- Each source gets `source.initialProductionOffset = uniform(0ms, 1ms)` so seeds change traffic phase as well as oscillator drift.
- Existing flows kept: brakeECU (port 1000, unchanged), powertrainECU (1002). Changed: lidarRL (500 us to 5 ms), v2xUnit (periodic 2 ms to stochastic).
- `Frer_DuplicateFlood` overrides `radarFL.app[0]`, which now replaces radarFL's benign flow in that config only.