#!/usr/bin/env python3
"""
Single source of truth for the 5-zone TSN ring topology (OMNeT++ / INET).
Edit ZONES / RING_LINKS / FLOWS below, run `python3 gen_topology.py`, and it
re-validates the topology and regenerates ZonalRingTopology.ned + omnetpp.ini.

omnetpp.ini now contains the benign baseline: topology + gPTP + application
traffic + result recording + a scenarioManager module. Attack scenarios live
in attacks.ini, which `include`s omnetpp.ini and layers [Config ...] on top.
"""
import math, sys
from collections import deque, defaultdict

# ---------------------------------------------------------------- inventory
# (device name, link speed in Mbps, link length in metres [assumed, editable])
ZONES = {
    "FL": [("lidarFL", 1000, 1.5), ("radarFL", 100, 1.0), ("cameraFront", 1000, 2.0),
           ("cameraMirrorL", 1000, 1.5), ("steeringECU", 100, 1.5), ("brakeECU", 100, 1.5),
           ("ultrasonicFront", 100, 1.0), ("zcFL", 1000, 0.5)],
    "FR": [("lidarFR", 1000, 1.5), ("radarFR", 100, 1.0), ("cameraMirrorR", 1000, 1.5),
           ("powertrainECU", 100, 2.0), ("ultrasonicFR", 100, 1.0), ("headlampECU", 100, 1.0),
           ("zcFR", 1000, 0.5)],
    "RL": [("lidarRL", 1000, 1.5), ("radarRL", 100, 1.0), ("ultrasonicRL", 100, 1.0),
           ("zcRL", 1000, 0.5)],
    "RR": [("lidarRR", 1000, 1.5), ("radarRR", 100, 1.0), ("cameraRear", 1000, 1.5),
           ("v2xUnit", 100, 1.5), ("zcRR", 1000, 0.5)],
    "C":  [("infotainmentHU", 1000, 1.0), ("instrumentCluster", 100, 1.0),
           ("cameraDriverMonitor", 1000, 1.0), ("audioAmp", 100, 1.5),
           ("gnssReceiver", 100, 2.0), ("centralCompute", 1000, 1.0),
           ("connectivityGateway", 100, 1.5), ("zcC", 1000, 0.5)],
}
MASTER_CLOCK = ("masterClock", 100, 1.0, "C")      # gPTP grandmaster, attached to swC
NON_ECU = {"zcFL", "zcFR", "zcRL", "zcRR", "zcC", "centralCompute",
           "connectivityGateway", "masterClock"}   # not counted in the 25 endpoint ECUs

# switch <-> switch links: (a, b, speed Mbps, length m).  Ring + cabin dual-homing.
RING_LINKS = [("swFL", "swFR", 1000, 1.5), ("swFR", "swRR", 1000, 3.5),
              ("swRR", "swRL", 1000, 1.5), ("swRL", "swFL", 1000, 3.5),
              ("swC", "swFL", 1000, 2.0),  ("swC", "swFR", 1000, 2.0)]

# ---------------------------------------------------------------- benign traffic
# One UDP flow per row. These generate the baseline application traffic so every
# zonal controller (federated client) sees real packets through its switch.
# (src, dst, port, packetLength, productionInterval, note)
FLOWS = [
    ("brakeECU",     "centralCompute", 1000, "100B",  "1ms",   "FL safety control (FRER-protected)"),
    ("cameraFront",  "centralCompute", 1001, "1200B", "250us", "FL front camera (high rate)"),
    ("powertrainECU","centralCompute", 1002, "100B",  "1ms",   "FR powertrain control"),
    ("lidarRL",      "centralCompute", 1003, "1200B", "500us", "RL lidar"),
    ("v2xUnit",      "centralCompute", 1004, "500B",  "2ms",   "RR V2X (external-facing)"),
]

# ---------------------------------------------------------------- FRER (802.1CB) streams  [Iteration 03c]
# One replicated stream RECEIVED by every zone, so each zone has FRER siblings for
# cross-zone residuals. All five are 100 B @ 1 ms control traffic. Paths are pinned
# (pinned paths): "short" = shortest switch path from the split switch to
# the merge switch, "long" = shortest path edge-disjoint from it. On this ring every
# zone ends up with exactly a 1-hop difference, so arrival skews are comparable.
# The corner-zone flows below will exist ONLY in the FRER configs (step 2), so the
# Baseline used by the gPTP datasets (03b) is unchanged.
# (stream name, talker, listener, udp port, packetLength, interval)
FRER_STREAMS = [
    ("frerC",  "brakeECU",       "centralCompute", 1000, "100B", "1ms"),   # existing FLOWS row, merged at swC
    ("frerFL", "centralCompute", "zcFL",           2001, "100B", "1ms"),
    ("frerFR", "centralCompute", "zcFR",           2002, "100B", "1ms"),
    ("frerRL", "centralCompute", "zcRL",           2003, "100B", "1ms"),
    ("frerRR", "centralCompute", "zcRR",           2004, "100B", "1ms"),
]
# With FRER on, switch forwarding is fully static: MAC learning is switched off and every
# non-replicated flow is pinned to its shortest path as a single-path stream. REQUIRED:
# centralCompute is both a FRER talker (zones FL/FR/RL/RR) and the FRER listener of zone C.
# With learning on, its own outgoing copies teach swFL "centralCompute is on eth2 / VLAN 1",
# overriding the configured entry, so both brake copies leave swFL toward swC and the long
# member never exists (seen in the first 03c test run).
FRER_PIN_ALL_FLOWS = True
# Benign variability for the FRER configs  [03c step 5]. 03b's Baseline is untouched.
# Without it the benign FRER skew is exactly constant (std 0 in every zone, step 5 part 1):
# all flows are strictly periodic, all start at t=0, and the corner streams share no links
# with other traffic. Then any suppression or delay is trivially visible within one zone and
# every seed gives identical FRER data. With this on:
#   A. every app starts at a random phase in [0, 1 ms)
#   B. random best-effort cross traffic on the FRER paths: one DOWNLINK flow per corner zone
#      (centralCompute -> zone controller) and two UPLINK flows on zone C's two paths
#      (mirror cameras -> infotainmentHU); 200-1400 B, exponential inter-arrival
#   C. LOAD: mean inter-arrival of those best-effort flows (a run-level factor shared by all zones)
#   D. BER: bit error rate on every link. A frame hit by a bit error fails its FCS and is
#      dropped by the receiving port, so benign windows contain occasional single-path frames.
# C and D are SEPARATE factors (decision A3, 4 Dec), laid out as a "cross" grid: the repetition
# number selects one CONDITION = (BER, load). Conditions 0-4 vary BER at mid load, 5-6 vary
# load at mid BER, so each effect is measured on its own with one shared middle point.
# Every run also gets its own random streams (seed-set, see SEED_OFFSET), so runs never share
# background traffic. Edit CONDITIONS to change the grid; every attack config repeats over it.
FRER_VARIABILITY = True
#              BER     load = mean BE inter-arrival (us; 300 ~21, 150 ~43, 75 ~85 Mbit/s per flow)
CONDITIONS = [(1e-10, 150), (1e-9, 150), (1e-8, 150), (1e-7, 150), (5e-7, 150),
              (1e-8, 300), (1e-8, 75)]
N_COND = len(CONDITIONS)

def by_condition(values, unit=""):
    """?: chain on ${repetition} selecting values[repetition] (last value for any higher index)."""
    expr = f"{values[-1]}{unit}"
    for i in range(len(values) - 2, -1, -1):
        expr = f"(${{repetition}} == {i} ? {values[i]}{unit} : {expr})"
    return expr

BER_EXPR = by_condition([b for b, _ in CONDITIONS])
BE_LOAD = f"exponential({by_condition([l for _, l in CONDITIONS], 'us')})"
# seed-set = ${runnumber} + offset: every config gets its own range, so no two runs in the whole
# campaign (FRER configs here, Combined_* configs in combined.ini) share random streams.
SEED_OFFSET = {"Frer_Ring": 0, "Frer_Suppress": 1000, "Frer_Delay": 2000}
BE_SIZE = "1B * intuniform(200, 1400)"
BE_FLOWS = [("centralCompute", f"zc{z}", 3000 + i, BE_SIZE, BE_LOAD, f"{z} downlink best-effort")
            for i, z in enumerate(["FL", "FR", "RL", "RR"], start=1)]
BE_FLOWS += [("cameraMirrorL", "infotainmentHU", 3005, BE_SIZE, BE_LOAD, "C uplink best-effort (via swFL->swC)"),
             ("cameraMirrorR", "infotainmentHU", 3006, BE_SIZE, BE_LOAD, "C uplink best-effort (via swFR->swC)")]

# Ring link cut for the optional zero-loss demo (Frer_Ring_LinkCut). swFL-swFR carries no gPTP
# (not in the sync tree), so only the long members of zones FL, FR and C lose their path.
FRER_CUT_LINK = ("swFL", "swFR")
FRER_CUT_WINDOW = ("1s", "1.5s")
# Suppression attack [03c step 6]: clean, attacked, clean again within one run.
ATTACK_WINDOW = ("4s", "6s")
# Delay attack [03c step 8]: hold back every copy of one member by a few us, chosen from the
# measured benign skew envelope (std 1-7 us; p1..p99 about +-8 us in FL/FR, +-16 us in RL/RR,
# +-6 us in C). BUT features are per 100 ms window (~100 frames averaged) and the short copy
# normally leads by only 1.319 us: a delay > 1.3 us reverses arrival order and is obvious
# within one zone (2 us: long_first_frac AUC 0.98, MLP recall 0.93). Subtle = below the 1.3 us
# lead and near the spread of the window-mean skew (~0.1-0.7 us): 0.25 / 0.5 / 1 us;
# 2 us is kept as the "visible" reference.
DELAY_VALUES_US = [0.25, 0.5, 1, 2]

SW_POS = {"swFL": (300, 300), "swFR": (800, 300), "swRL": (300, 900),
          "swRR": (800, 900), "swC": (550, 600)}
OUTWARD = {"FL": (-1, -1), "FR": (1, -1), "RL": (-1, 1), "RR": (1, 1), "C": None}

# ---------------------------------------------------------------- build graph
links = []            # (nodeA, nodeB, speed, length)
for a, b, s, l in RING_LINKS:
    links.append((a, b, s, l))
for z, devs in ZONES.items():
    for name, s, l in devs:
        links.append((f"sw{z}", name, s, l))
m, s, l, z = MASTER_CLOCK
links.append((f"sw{z}", m, s, l))

# per-node port numbering = order of connection creation (ethg++ order in NED)
port_of = {}          # (node, other) -> eth index
nports = {}
for a, b, _, _ in links:
    for n, o in ((a, b), (b, a)):
        port_of[(n, o)] = nports.get(n, 0)
        nports[n] = nports.get(n, 0) + 1

adj = {}
for a, b, _, _ in links:
    adj.setdefault(a, set()).add(b); adj.setdefault(b, set()).add(a)

# ---------------------------------------------------------------- validation
def reach(src, banned=None):
    seen, q = {src}, deque([src])
    while q:
        u = q.popleft()
        for v in adj[u]:
            if banned and {u, v} == set(banned): continue
            if v not in seen: seen.add(v); q.append(v)
    return seen

errors = []
all_nodes = set(adj)
if reach("swC") != all_nodes: errors.append("graph not connected")
# every non-switch node has exactly one port
for n in all_nodes:
    if not n.startswith("sw") and nports[n] != 1: errors.append(f"{n} has {nports[n]} ports")
# single-link-failure survivability of every switch-switch link
for a, b, _, _ in RING_LINKS:
    if reach("swC", banned=(a, b)) != all_nodes: errors.append(f"cutting {a}-{b} partitions the net")
# every zone switch has two edge-disjoint routes to swC (so FRER can use disjoint paths)
for sw in ("swFL", "swFR", "swRL", "swRR"):
    first = {v for v in adj[sw] if v.startswith("sw")}
    ok = False
    for a, b, _, _ in RING_LINKS:                       # remove each link, still reach swC
        pass
    # edge-disjoint check: max-flow of 2 via two removals -> simple: no single switch-link cut isolates sw
    for a, b, _, _ in RING_LINKS:
        if sw in reach("swC", banned=(a, b)): ok = True
        else: ok = False; break
    if not ok: errors.append(f"{sw} lacks redundancy to swC")
for a, b, s, l in links:
    if l >= 15: errors.append(f"link {a}-{b} is {l} m (>= 15 m)")
# every FLOW endpoint must be a real node (protects traffic when ZONES is edited)
flow_nodes = {n for f in FLOWS for n in (f[0], f[1])}
missing = flow_nodes - all_nodes
if missing: errors.append(f"FLOWS reference unknown nodes: {sorted(missing)}")
ecu_count = sum(1 for z in ZONES for n, _, _ in ZONES[z] if n not in NON_ECU)
# ---- FRER stream validation + path computation
zone_of = {n: z for z, devs in ZONES.items() for n, _, _ in devs}
zone_of[MASTER_CLOCK[0]] = MASTER_CLOCK[3]
sw_adj = defaultdict(set)
for a, b, _, _ in RING_LINKS:
    sw_adj[a].add(b); sw_adj[b].add(a)

def sw_path(src, dst, banned_edges=frozenset()):
    """BFS shortest switch path, ties broken alphabetically (deterministic)."""
    prev, q = {src: None}, deque([src])
    while q:
        u = q.popleft()
        if u == dst: break
        for v in sorted(sw_adj[u]):
            if frozenset((u, v)) in banned_edges or v in prev: continue
            prev[v] = u; q.append(v)
    if dst not in prev: return None
    p, n = [], dst
    while n is not None: p.append(n); n = prev[n]
    return p[::-1]

frer = []   # dicts: name, talker, listener, port, plen, interval, zone, split, merge, short, long
frer_ports = set()
flow_ports = {f[2] for f in FLOWS}
for name, talker, listener, port, plen, interval in FRER_STREAMS:
    if talker not in all_nodes or listener not in all_nodes:
        errors.append(f"FRER {name}: unknown endpoint"); continue
    split, merge = f"sw{zone_of[talker]}", f"sw{zone_of[listener]}"
    if split == merge:
        errors.append(f"FRER {name}: talker and listener in the same zone"); continue
    short = sw_path(split, merge)
    long_ = sw_path(split, merge, {frozenset(e) for e in zip(short, short[1:])})
    if long_ is None:
        errors.append(f"FRER {name}: no edge-disjoint second path {split}->{merge}"); continue
    if port in frer_ports: errors.append(f"FRER {name}: duplicate port {port}")
    frer_ports.add(port)
    existing = [f for f in FLOWS if f[2] == port]
    if existing and (existing[0][0], existing[0][1]) != (talker, listener):
        errors.append(f"FRER {name}: port {port} already used by another flow")
    frer.append(dict(name=name, talker=talker, listener=listener, port=port, plen=plen,
                     interval=interval, zone=zone_of[listener], split=split, merge=merge,
                     short=short, long=long_, in_flows=bool(existing)))
missing_zones = set(ZONES) - {s["zone"] for s in frer}
if missing_zones:
    errors.append(f"zones with no received FRER stream (no siblings for residuals): {sorted(missing_zones)}")
if errors:
    print("VALIDATION FAILED:"); [print(" -", e) for e in errors]; sys.exit(1)

# ---------------------------------------------------------------- gPTP tree (static, rooted at masterClock)
parent, order = {"masterClock": None}, deque(["masterClock"])
# prefer the direct cabin uplinks, then the longitudinal ring links, so the tree is deterministic
while order:
    u = order.popleft()
    for v in sorted(adj[u]):
        if v not in parent: parent[v] = u; order.append(v)
children = {}
for v, p in parent.items():
    if p: children.setdefault(p, []).append(v)

# ---------------------------------------------------------------- positions
pos = dict(SW_POS)
pos["masterClock"] = (550, 450)
for z, devs in ZONES.items():
    sx, sy = SW_POS[f"sw{z}"]
    devs = [d for d in devs]
    n = len(devs)
    for i, (name, _, _) in enumerate(devs):
        if z == "C":
            ang = 2 * math.pi * i / n + math.pi / 2
        else:
            ox, oy = OUTWARD[z]; base = math.atan2(oy, ox)
            ang = base + (i - (n - 1) / 2) * (math.pi * 0.8 / max(n - 1, 1))
        r = 230 if z != "C" else 170
        pos[name] = (int(sx + r * math.cos(ang)), int(sy + r * math.sin(ang)))

# ---------------------------------------------------------------- emit NED
ned = []
ned.append("// Generated by gen_topology.py - edit the script, not this file.\n"
           "// 5-zone TSN zonal ring (4 corner zones + cabin/centre zone).\n"
           "// Requires OMNeT++ 6.x and INET 4.5+/master (TsnClock, TsnSwitch, TsnDevice).\n"
           "import inet.networks.base.TsnNetworkBase;\n"
           "import inet.node.ethernet.EthernetLink;\n"
           "import inet.node.tsn.TsnClock;\n"
           "import inet.node.tsn.TsnDevice;\n"
           "import inet.node.tsn.TsnSwitch;\n"
           "import inet.common.scenario.ScenarioManager;\n\n"
           "network ZonalRingTopology extends TsnNetworkBase\n{\n"
           '    @display("bgb=1100,1150");\n    submodules:')
for sw, (x, y) in SW_POS.items():
    ned.append(f'        {sw}: TsnSwitch {{ @display("p={x},{y}"); }}')
ned.append(f'        {MASTER_CLOCK[0]}: TsnClock {{ @display("p={pos["masterClock"][0]},{pos["masterClock"][1]}"); }}')
# ScenarioManager drives timed attacks (node crash / startup, timed param changes)
ned.append('        scenarioManager: ScenarioManager { @display("p=1000,80"); }')
for z, devs in ZONES.items():
    ned.append(f"        // ---- zone {z}")
    for name, _, _ in devs:
        x, y = pos[name]
        ned.append(f'        {name}: TsnDevice {{ @display("p={x},{y}"); }}')
ned.append("    connections:")
ned.append("        // ---- ring + cabin dual-homing (1 Gbps)")
for a, b, _, l in links[:len(RING_LINKS)]:
    ned.append(f"        {a}.ethg++ <--> EthernetLink {{ length = {l}m; }} <--> {b}.ethg++;")
for z, devs in ZONES.items():
    ned.append(f"        // ---- zone {z} access links")
    for name, _, l in devs:
        ned.append(f"        sw{z}.ethg++ <--> EthernetLink {{ length = {l}m; }} <--> {name}.ethg++;")
ned.append("        // ---- gPTP grandmaster")
ned.append(f"        sw{MASTER_CLOCK[3]}.ethg++ <--> EthernetLink {{ length = {MASTER_CLOCK[2]}m; }} <--> {MASTER_CLOCK[0]}.ethg++;")
ned.append("}\n")
open("ZonalRingTopology.ned", "w").write("\n".join(ned))

# ---------------------------------------------------------------- emit INI
ini = []
ini.append("""# Generated by gen_topology.py - edit the script, not this file.
[General]
network = ZonalRingTopology
sim-time-limit = 10s
simtime-resolution = fs
description = "5-zone TSN zonal ring: topology + gPTP + benign traffic (attacks in attacks.ini)"

**.transmitter.typename = "StreamingTransmitter"
**.receiver.typename = "DestreamingReceiver"

# gPTP / local clocks in every node (same pattern as the INET gPTP showcase)
*.*.hasTimeSynchronization = true
**.masterClock.clock.oscillator.typename = "RandomDriftOscillator"
**.oscillator.nominalTickLength = 10ns
**.oscillator.changeInterval = 12.5ms
**.oscillator.driftRate = uniform(-100ppm, 100ppm)
**.oscillator.driftRateChange = uniform(-1ppm, 1ppm)
**.oscillator.driftRateChangeUpperLimit = 100ppm
**.oscillator.driftRateChangeLowerLimit = -100ppm
**.referenceClock = "masterClock.clock"

# ---- result recording (needed for both baseline and attack analysis) ----
**.scalar-recording = true
**.vector-recording = true
# Clock signals: the SYNCHRONIZED clock and the uncorrected UNDERLYING oscillator.
# A constant-drift attack is largely absorbed by the gPTP servo, so the corrected
# clock barely moves -- the attack fingerprint lives in the underlying clock and,
# above all, in the correction-effort signals below.
**.clock.timeChanged:vector.vector-recording = true
**.clock.underlyingClock.timeChanged:vector.vector-recording = true
# gPTP correction-effort signals -- the real detection features for drift attacks:
# the rate ratios the servo applies and the measured peer (link) delay.
# The wildcard turns on every gptp vector statistic (robust across INET versions);
# the named lines document the three that matter. Harmless if a name differs --
# verify with:  opp_scavetool export -f 'module =~ "*gptp*"' -o /dev/stdout results/<run>.vec
**.gptp.*:vector.vector-recording = true
**.gptp.gmRateRatio:vector.vector-recording = true
**.gptp.neighborRateRatio:vector.vector-recording = true
**.gptp.pdelay:vector.vector-recording = true
# FRER / delivery metrics: what sinks receive
**.app[*].packetReceived:count.scalar-recording = true

# visualisation (optional, GUI only)
*.visualizer.typename = "IntegratedMultiCanvasVisualizer"
*.visualizer.dataLinkVisualizer[0].displayLinks = true
*.visualizer.dataLinkVisualizer[0].activityLevel = "protocol"
*.visualizer.dataLinkVisualizer[0].packetFilter = "GptpSync"
*.visualizer.dataLinkVisualizer[0].lineColor = "blue2"
""")
ini.append("# ---- per-interface bit rates (derived from the link table)")
rate = {}
for a, b, s, _ in links:
    rate[(a, port_of[(a, b)])] = s; rate[(b, port_of[(b, a)])] = s
for (n, p), s in sorted(rate.items()):
    val = "1Gbps" if s == 1000 else f"{s}Mbps"
    ini.append(f"*.{n}.eth[{p}].bitrate = {val}")

# ---- benign application traffic (generated from FLOWS) ----
# A node can be both a source and a sink; collect every app per node, then emit
# a single numApps with sources first, sinks after, in a deterministic order.
node_apps = defaultdict(list)
for src, dst, port, plen, interval, note in FLOWS:
    node_apps[src].append(("source", dst, port, plen, interval, note))
for src, dst, port, plen, interval, note in FLOWS:
    node_apps[dst].append(("sink", port, src, note))
ini.append("\n# ---- benign application traffic (generated from FLOWS) ----")
for node in sorted(node_apps):
    apps = node_apps[node]
    ini.append(f"*.{node}.numApps = {len(apps)}")
    for i, a in enumerate(apps):
        if a[0] == "source":
            _, dst, port, plen, interval, note = a
            ini.append(f'*.{node}.app[{i}].typename = "UdpSourceApp"            # {note}')
            ini.append(f'*.{node}.app[{i}].io.destAddress = "{dst}"')
            ini.append(f'*.{node}.app[{i}].io.destPort = {port}')
            ini.append(f'*.{node}.app[{i}].source.packetLength = {plen}')
            ini.append(f'*.{node}.app[{i}].source.productionInterval = {interval}')
        else:
            _, port, src, note = a
            ini.append(f'*.{node}.app[{i}].typename = "UdpSinkApp"              # <- {src}')
            ini.append(f'*.{node}.app[{i}].io.localPort = {port}')

ini.append("\n# ---- static gPTP tree rooted at masterClock -> swC -> {swFL, swFR} -> {swRL, swRR} -> devices")
ini.append("# (ring links FL-FR and RL-RR stay unused for sync; INET gPTP has no BMCA, ports are static)")
ini.append(f'*.masterClock.gptp.masterPorts = ["eth{port_of[("masterClock","swC")]}"]')
for n in sorted(adj):
    if not n.startswith("sw"): continue
    p = parent[n]
    ini.append(f'*.{n}.gptp.slavePort = "eth{port_of[(n, p)]}"')
    ch = ", ".join(f'"eth{port_of[(n, c)]}"' for c in children.get(n, []))
    ini.append(f"*.{n}.gptp.masterPorts = [{ch}]")
open("omnetpp.ini", "w").write("\n".join(ini) + "\n")

# ---------------------------------------------------------------- emit frer.ini  [03c step 2]
def tree(s, path):
    return "[[" + ", ".join(f'"{n}"' for n in [s["talker"], *path, s["listener"]]) + "]]"

fr = ["""# Generated by gen_topology.py - edit FRER_STREAMS in the script, not this file.
# Iteration 03c: five replicated streams, one received per zone. Included by attacks.ini.
#   FrerOff_Traffic : the same traffic with FRER OFF (reference for the gPTP check)
#   Frer_Ring       : benign FRER-on baseline for 03c
"""]
extra = defaultdict(list)
for s in frer:
    if s["in_flows"]: continue
    extra[s["talker"]].append(("source", s))
    extra[s["listener"]].append(("sink", s))
if FRER_VARIABILITY:
    for src, dst, port, plen, interval, note in BE_FLOWS:
        d = dict(name=note, talker=src, listener=dst, port=port, plen=plen, interval=interval)
        extra[src].append(("source", d)); extra[dst].append(("sink", d))
VEC = ["# record only the vectors the gPTP features use (recording everything is ~1 GB per 10 s run)",
       "**.clock.timeChanged:vector.vector-recording = true",
       "**.clock.underlyingClock.timeChanged:vector.vector-recording = true",
       "**.gptp.*:vector.vector-recording = true",
       "**.vector-recording = false"]
fr.append("[Config FrerOff_Traffic]")
fr.append('description = "03c traffic (5 control streams, one per zone) with FRER OFF"')
fr += VEC
fr.append("# INET Gptp crashes when a gPTP message is lost (BER); RobustGptp ignores incomplete exchanges")
fr.append('**.gptp.typename = "RobustGptp"   # RobustGptp.ned/.cc, needs ./ring built')
if FRER_VARIABILITY:
    fr.append("# benign variability A: random start phase of every app (see FRER_VARIABILITY)")
    fr.append("**.app[*].source.initialProductionOffset = uniform(0us, 1ms)")
    fr.append("# benign variability D: bit error rate on every link; condition = repetition (see CONDITIONS)")
    fr.append(f"**.channel.ber = {BER_EXPR}")
for node in sorted(extra):
    base = len(node_apps.get(node, []))
    fr.append(f"*.{node}.numApps = {base + len(extra[node])}")
    for i, (kind, s) in enumerate(extra[node], start=base):
        if kind == "source":
            fr.append(f'*.{node}.app[{i}].typename = "UdpSourceApp"            # {s["name"]} -> {s["listener"]}')
            fr.append(f'*.{node}.app[{i}].io.destAddress = "{s["listener"]}"')
            fr.append(f'*.{node}.app[{i}].io.destPort = {s["port"]}')
            fr.append(f'*.{node}.app[{i}].source.packetLength = {s["plen"]}')
            fr.append(f'*.{node}.app[{i}].source.productionInterval = {s["interval"]}')
        else:
            fr.append(f'*.{node}.app[{i}].typename = "UdpSinkApp"              # <- {s["name"]}')
            fr.append(f'*.{node}.app[{i}].io.localPort = {s["port"]}')

entries = []
for s in frer:
    entries.append(f'{{name: "{s["name"]}", packetFilter: expr(has(udp) && udp.destPort == {s["port"]}), '
                   f'source: "{s["talker"]}", destination: "{s["listener"]}", '
                   f'trees: [{tree(s, s["short"])}, {tree(s, s["long"])}]}}')
if FRER_PIN_ALL_FLOWS:
    for src, dst, port, *_ in FLOWS + (BE_FLOWS if FRER_VARIABILITY else []):
        if port in frer_ports: continue
        p = sw_path(f"sw{zone_of[src]}", f"sw{zone_of[dst]}") if zone_of[src] != zone_of[dst] else [f"sw{zone_of[src]}"]
        entries.append(f'{{name: "pin{port}", packetFilter: expr(has(udp) && udp.destPort == {port}), '
                       f'source: "{src}", destination: "{dst}", trees: [{tree(dict(talker=src, listener=dst), p)}]}}')
fr.append("\n[Config Frer_Ring]")
fr.append("extends = FrerOff_Traffic")
fr.append('description = "03c benign: 802.1CB on, 5 replicated streams (one received per zone)"')
fr.append("*.*.hasStreamRedundancy = true")
fr.append("# FRER uses its own VLAN/stream forwarding (as in the INET framereplication showcases)")
fr.append('*.macForwardingTableConfigurator.typename = ""')
if FRER_PIN_ALL_FLOWS:
    fr.append("# static forwarding only: no MAC learning (see FRER_PIN_ALL_FLOWS in gen_topology.py)")
    fr.append('*.sw*.bridging.interfaceRelay.learner.typename = "OmittedPacketFlow"')
fr.append('*.streamRedundancyConfigurator.typename = "StreamRedundancyConfigurator"')
fr.append("# explicit (pinned) paths: two trees per replicated stream, one per ordinary flow")
fr.append("*.streamRedundancyConfigurator.configuration = [" + ",\n    ".join(entries) + "]")
fr.append("**.streamRelay.merger.bufferSize = 64   # elimination window (seq numbers); INET default 10")
fr.append("# step 4: per-member-copy log at every merge point (FrerProbeMerger.ned/.cc, needs ./ring built)")
fr.append('**.streamRelay.merger.typename = "FrerProbeMerger"')
fr.append('**.streamRelay.merger.logFile = "${resultdir}/${configname}-${iterationvarsf}#${repetition}.frer.csv"')
a, b = FRER_CUT_LINK
fr.append("\n[Config Frer_Ring_LinkCut]")
fr.append("extends = Frer_Ring")
fr.append(f'description = "03c demo: ring link {a}-{b} down {FRER_CUT_WINDOW[0]}..{FRER_CUT_WINDOW[1]}; FRER must deliver with zero loss"')
fr.append('*.scenarioManager.script = xml("<script>\\')
for t, v in ((FRER_CUT_WINDOW[0], "true"), (FRER_CUT_WINDOW[1], "false")):
    fr.append(f"    <at t='{t}'>\\")
    fr.append(f"      <set-channel-param src-module='{a}' src-gate='ethg$o[{port_of[(a, b)]}]' par='disabled' value='{v}'/>\\")
    fr.append(f"      <set-channel-param src-module='{b}' src-gate='ethg$o[{port_of[(b, a)]}]' par='disabled' value='{v}'/>\\")
    fr.append("    </at>\\")
fr.append('  </script>")')

# ---- 03c step 6: suppression attack (one member = one ring direction, in one zone)
members = {f'{s["name"]}_{p[-2]}': (s["zone"], role) for s in frer for p, role in ((s["short"], "short"), (s["long"], "long"))}
q = lambda ms: ", ".join(f'"{m}"' for m in ms)
fr.append(f"""
# ---------------------------------------------------------------- 03c step 6: suppression attack
# Clean 0..{ATTACK_WINDOW[0]}, attack {ATTACK_WINDOW[0]}..{ATTACK_WINDOW[1]}, clean again afterwards. Labels come from the
# 'suppressed' rows of the .frer.csv log (ground truth). Member names: frer_streams.json.
[Config Frer_Suppress_Demo]
extends = Frer_Ring
description = "03c attack demo: drop every copy of zone RR's long-path member, {ATTACK_WINDOW[0]}..{ATTACK_WINDOW[1]}"
**.streamRelay.merger.attackEnabled = true
**.streamRelay.merger.attackMember = "frerRR_swRL"
**.streamRelay.merger.attackStart = {ATTACK_WINDOW[0]}
**.streamRelay.merger.attackStop = {ATTACK_WINDOW[1]}

[Config Frer_Suppress]
extends = Frer_Ring
description = "03c attack: drop one member (one ring direction) in one zone, {ATTACK_WINDOW[0]}..{ATTACK_WINDOW[1]}; all 10 members x 3 strengths x {N_COND} conditions"
**.streamRelay.merger.attackEnabled = true
**.streamRelay.merger.attackMember = ${{member={q(members)}}}
**.streamRelay.merger.attackProbability = ${{p=1.0, 0.2, 0.01}}
repeat = {N_COND}   # repetition = condition (BER, load), see CONDITIONS in gen_topology.py
seed-set = ${{runnumber}} + {SEED_OFFSET["Frer_Suppress"]}
**.streamRelay.merger.attackStart = {ATTACK_WINDOW[0]}
**.streamRelay.merger.attackStop = {ATTACK_WINDOW[1]}

# ---------------------------------------------------------------- 03c step 8: delay attack
# Nothing is lost: every copy of the zone's SHORT-path member is held back by $delay, then
# eliminated as usual. Only arrival skew, cadence and which copy arrives first change.
# Delays of the SHORT member below 1.3 us keep the arrival order (subtle); 2 us reverses it.
# Delaying the LONG member never reverses the order: skew just grows (review point 1, 4 Dec).
# Labels come from the 'delayed' rows of the .frer.csv log (ground truth).
[Config Frer_Delay_Demo]
extends = Frer_Ring
description = "03c attack demo: delay zone RR's short-path copies by 5us, {ATTACK_WINDOW[0]}..{ATTACK_WINDOW[1]}"
**.streamRelay.merger.attackEnabled = true
**.streamRelay.merger.attackMode = "delay"
**.streamRelay.merger.attackMember = "frerRR_swFR"
**.streamRelay.merger.attackDelay = 5us
**.streamRelay.merger.attackStart = {ATTACK_WINDOW[0]}
**.streamRelay.merger.attackStop = {ATTACK_WINDOW[1]}

[Config Frer_Delay]
extends = Frer_Ring
description = "03c attack: delay one member (short or long path) of one zone by {'/'.join(map(str, DELAY_VALUES_US))} us, {ATTACK_WINDOW[0]}..{ATTACK_WINDOW[1]}; 10 members x {len(DELAY_VALUES_US)} delays x {N_COND} conditions"
**.streamRelay.merger.attackEnabled = true
**.streamRelay.merger.attackMode = "delay"
**.streamRelay.merger.attackMember = ${{member={q(list(members))}}}
**.streamRelay.merger.attackDelay = ${{delay={", ".join(map(str, DELAY_VALUES_US))}}}us
repeat = {N_COND}   # repetition = condition (BER, load), see CONDITIONS in gen_topology.py
seed-set = ${{runnumber}} + {SEED_OFFSET["Frer_Delay"]}
**.streamRelay.merger.attackStart = {ATTACK_WINDOW[0]}
**.streamRelay.merger.attackStop = {ATTACK_WINDOW[1]}""")
open("frer.ini", "w").write("\n".join(fr) + "\n")

# ---------------------------------------------------------------- emit frer_streams.json  [03c step 1]
# Per zone: the replicated stream it receives and which member (copy named
# <stream>_<upstream switch> at the merge switch) is the short / long ring direction.
import json
meta = {}
for s in frer:
    meta[s["zone"]] = dict(stream=s["name"], talker=s["talker"], listener=s["listener"], port=s["port"],
                           interval=s["interval"], split=s["split"], merge=s["merge"],
                           short=s["short"], long=s["long"],
                           members={f'{s["name"]}_{s["short"][-2]}': "short", f'{s["name"]}_{s["long"][-2]}': "long"})
open("frer_streams.json", "w").write(json.dumps(meta, indent=2) + "\n")

print(f"OK  switches=5  endpoint ECUs (excl. zone controllers/central nodes)={ecu_count}  "
      f"nodes={len(all_nodes)}  links={len(links)}  flows={len(FLOWS)}")
for sw in sorted(k for k in nports if k.startswith('sw')):
    print(f"  {sw}: {nports[sw]} ports")
print("  gPTP children:", {k: v for k, v in children.items() if k.startswith('sw') or k == 'masterClock'})
print("  FRER streams (zone: short | long):")
for s in frer:
    print(f"    {s['zone']:2s} {s['name']:7s} {'->'.join(s['short']):22s} | {'->'.join(s['long'])}"
          f"  (hop diff {len(s['long']) - len(s['short'])})")
