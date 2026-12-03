#!/usr/bin/env python3
"""
Behavioural check for a benign (Baseline) run with the DEF-02 profiles.

Usage:
    python3 check_benign.py results/Baseline-#0.sca [omnetpp.ini]

For every UdpSink app on centralCompute it compares the packets received
against what the matching source should have sent, using the generated
omnetpp.ini (sink index -> source name, port) and the FLOWS timing strings.

PASS criteria:
  1. every flow delivered > 0 packets
  2. periodic flows: count within max(3%, 2 packets) of sim_time / period
  3. stochastic (exponential) flows: count within 4 sigma of sim_time / mean
  4. the .vec file contains gPTP vectors (pdelay / rate ratios)
Exit code 0 = all pass, 1 = failure.
"""
import re, sys, math, os

sca = sys.argv[1] if len(sys.argv) > 1 else "results/Baseline-#0.sca"
ini = sys.argv[2] if len(sys.argv) > 2 else "omnetpp.ini"

UNITS = {"us": 1e-6, "ms": 1e-3, "s": 1.0, "ns": 1e-9}

def to_seconds(txt):
    m = re.match(r"\s*([\d.]+)\s*(ns|us|ms|s)\s*$", txt)
    return float(m.group(1)) * UNITS[m.group(2)]

text = open(ini).read()
sim_time = to_seconds(re.search(r"sim-time-limit\s*=\s*(\S+)", text).group(1))

# sink index on centralCompute -> (port, source name)
sinks = {}
for m in re.finditer(r"\*\.centralCompute\.app\[(\d+)\]\.io\.localPort\s*=\s*(\d+)", text):
    sinks[int(m.group(1))] = {"port": int(m.group(2))}
for m in re.finditer(r"\*\.centralCompute\.app\[(\d+)\]\.typename.*#\s*<-\s*(\w+)", text):
    sinks[int(m.group(1))]["src"] = m.group(2)

# source name -> interval string (first source app of that node that targets this port)
src_interval = {}
for m in re.finditer(r"\*\.(\w+)\.app\[(\d+)\]\.io\.destPort\s*=\s*(\d+)", text):
    node, idx, port = m.group(1), m.group(2), int(m.group(3))
    im = re.search(rf"\*\.{node}\.app\[{idx}\]\.source\.productionInterval\s*=\s*(.+)", text)
    if im:
        src_interval[(node, port)] = im.group(1).strip()

# received counts from .sca (take max per app index in case io and sink both record)
recv = {}
for line in open(sca, errors="ignore"):
    m = re.match(r"scalar\s+\S*centralCompute\.app\[(\d+)\]\S*\s+packetReceived:count\s+(\S+)", line)
    if m:
        i, v = int(m.group(1)), float(m.group(2))
        recv[i] = max(recv.get(i, 0), v)

fails = 0
print(f"sim time = {sim_time:g} s, sinks on centralCompute = {len(sinks)}")
print(f"{'src':22s}{'port':>6s}{'interval':>20s}{'expected':>10s}{'got':>8s}  result")
for i in sorted(sinks):
    s = sinks[i]
    src, port = s.get("src", "?"), s["port"]
    interval = src_interval.get((src, port), "?")
    got = recv.get(i)
    if interval == "?" or got is None:
        print(f"{src:22s}{port:6d}{interval:>20s}{'-':>10s}{str(got):>8s}  FAIL (missing data)")
        fails += 1
        continue
    em = re.match(r"exponential\((.+)\)", interval)
    if em:
        mean = to_seconds(em.group(1))
        exp = sim_time / mean
        tol = 4 * math.sqrt(exp)
    else:
        exp = sim_time / to_seconds(interval)
        tol = max(0.03 * exp, 2)
    ok = got > 0 and abs(got - exp) <= tol
    fails += 0 if ok else 1
    print(f"{src:22s}{port:6d}{interval:>20s}{exp:10.0f}{got:8.0f}  {'ok' if ok else 'FAIL'}")

# gPTP vectors present?
vec = sca.replace(".sca", ".vec")
if os.path.exists(vec):
    names = set()
    for line in open(vec, errors="ignore"):
        if line.startswith("vector "):
            if "gptp" in line:
                for key in ("pdelay", "gmRateRatio", "neighborRateRatio"):
                    if key in line:
                        names.add(key)
    missing = {"pdelay", "gmRateRatio", "neighborRateRatio"} - names
    print("gPTP vectors found:", sorted(names), "-> " + ("ok" if not missing else f"FAIL missing {sorted(missing)}"))
    fails += 1 if missing else 0
else:
    print(f"{vec} not found -> FAIL")
    fails += 1

print("\nRESULT:", "PASS" if fails == 0 else f"FAIL ({fails} problem(s))")
sys.exit(0 if fails == 0 else 1)
