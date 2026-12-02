#!/usr/bin/env python3
"""
frer_check.py -- 03c step 3: the four benign FRER behavioural checks (report section 5.5.6).

Works on the standard OMNeT++ result files, no extra C++ needed:
  <run>.sca   counts (apps, stream merger)
  <run>.vec   synchronised clock per node (only for check 4)
  frer_streams.json  (written by gen_topology.py: stream, talker, listener, port, merge switch)

  1. zero loss          : per replicated stream, frames received at the listener == frames sent
  2. elimination exact  : duplicates dropped at the zone's merge switch == frames delivered
  3. both directions    : every frame arrived twice at the merge switch (one copy per ring
                          direction). If <run>.frer.csv exists (FrerProbeMerger, step 4) this
                          is counted per path (short / long member) from the log; otherwise
                          it is inferred from dropped duplicates == delivered frames.
  4. gPTP unchanged     : clock offset to the grandmaster (masterClock) with FRER on == FRER off
  +  ordinary flows     : the non-replicated flows are still delivered in full

Usage (run stems without .sca/.vec):
  python3 frer_check.py "results/Frer_Ring-#0" --ref "results/FrerOff_Traffic-#0"
  python3 frer_check.py "results/Frer_Ring_LinkCut-#0" --ref "results/Frer_Ring-#0" --linkcut
"""
import argparse, json, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WARMUP = 0.5   # s, ignored for the gPTP comparison (convergence)


def read_sca(stem):
    scal, cfg = {}, {}
    for line in open(f"{stem}.sca"):
        m = re.match(r'scalar ZonalRingTopology\.(\S+) ("[^"]*"|\S+) (\S+)', line)
        if m:
            scal[(m.group(1), m.group(2).strip('"'))] = float(m.group(3))
        elif line.startswith("config "):
            k, _, v = line[7:].strip().partition(" ")
            cfg.setdefault(k, v)
    return scal, cfg


def app_ports(cfg):
    """(node, app index) -> port, from the config lines stored in the .sca."""
    out = {}
    for k, v in cfg.items():
        m = re.match(r"\*\.(\w+)\.app\[(\d+)\]\.io\.(?:destPort|localPort)$", k)
        if m:
            out[(m.group(1), int(m.group(2)))] = int(v)
    return out


def app_counts(scal):
    out = {}
    for (mod, name), v in scal.items():
        m = re.match(r"(\w+)\.app\[(\d+)\]\.io$", mod)
        if m and name in ("packetSent:count", "packetReceived:count"):
            out.setdefault((m.group(1), int(m.group(2))), {})[name.split(":")[0]] = int(v)
    return out


def clock_offsets(stem):
    """node -> max |synchronised clock - grandmaster clock| after warm-up (clock.timeChanged).

    Measured against masterClock, NOT against simulation time: the grandmaster itself
    free-runs (RandomDriftOscillator) and drifts away from simtime by tens of us over 10 s.
    That drift is shared by every synchronised node, so it is not a gPTP error."""
    import bisect
    ids, data = {}, {}
    with open(f"{stem}.vec") as f:
        for line in f:
            if line.startswith("vector "):
                p = line.split()
                if p[2].endswith(".clock") and p[3].startswith("timeChanged"):
                    ids[p[1]] = p[2].split(".")[-2]
            elif line[:1].isdigit():
                p = line.split("\t")
                n = ids.get(p[0])
                if n:
                    data.setdefault(n, []).append((float(p[2]), float(p[3])))
    gm = data.pop("masterClock")
    gt = [t for t, _ in gm]

    def gm_at(t):
        i = max(bisect.bisect_right(gt, t) - 1, 0)
        t0, x0 = gm[i]
        t1, x1 = gm[min(i + 1, len(gm) - 1)]
        return x0 if t1 == t0 else x0 + (x1 - x0) * (t - t0) / (t1 - t0)

    return {n: max((abs(x - gm_at(t)) for t, x in v if t >= WARMUP), default=0.0) for n, v in data.items()}


def read_log(stem):
    """FrerProbeMerger CSV -> {member: {"accepted": n, "discarded": n}} (None if no log)."""
    p = Path(f"{stem}.frer.csv")
    if not p.exists():
        return None
    out = {}
    with open(p) as f:
        next(f)
        for line in f:
            _, _, _, member, _, _, event = line.rstrip("\n").split(",")
            d = out.setdefault(member, {"accepted": 0, "discarded": 0, "suppressed": 0})
            d[event] = d.get(event, 0) + 1
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run", help='FRER-on run stem, e.g. "results/Frer_Ring-#0"')
    ap.add_argument("--ref", help="FRER-off run stem (enables check 4)")
    ap.add_argument("--gptp-tol-ns", type=float, default=50.0)
    ap.add_argument("--linkcut", action="store_true",
                    help="link-cut demo: expect zero loss but FEWER duplicates in the zones that lost a path")
    a = ap.parse_args()

    meta = json.loads((HERE / "frer_streams.json").read_text())
    scal, cfg = read_sca(a.run)
    log = read_log(a.run)
    ports, counts = app_ports(cfg), app_counts(scal)
    ok_all = True

    def report(ok, text):
        nonlocal ok_all
        ok_all &= ok
        print(("  PASS  " if ok else "  FAIL  ") + text)

    def sent_recv(talker, listener, port):
        sent = sum(v.get("packetSent", 0) for k, v in counts.items() if k[0] == talker and ports.get(k) == port)
        recv = sum(v.get("packetReceived", 0) for k, v in counts.items() if k[0] == listener and ports.get(k) == port)
        return sent, recv

    print(f"== {a.run}   (sim-time-limit {cfg.get('sim-time-limit', '?')})")
    print("-- checks 1-3, per replicated stream (sent may be 1 higher: last frame still in flight)")
    for zone, m in meta.items():
        sent, recv = sent_recv(m["talker"], m["listener"], m["port"])
        dropped = int(scal.get((f'{m["merge"]}.bridging.streamRelay.merger', "droppedPackets:count"), -1))
        report(sent > 0 and sent - 1 <= recv <= sent,
               f"zone {zone:2s} [1] zero loss          sent={sent} received={recv}")
        if a.linkcut:
            if log is not None:
                for member, role in m["members"].items():
                    c = log.get(member, {"accepted": 0, "discarded": 0})
                    print(f"        zone {zone:2s} {role:5s} path {member:13s} carried {c['accepted'] + c['discarded']} frames")
            print(f"        zone {zone:2s} duplicates dropped at {m['merge']}: {dropped} "
                  f"(= frames whose second copy survived; {recv - dropped} frames came over one path only)")
        else:
            supp = sum(log.get(mm, {}).get("suppressed", 0) for mm in m["members"]) if log else 0
            if supp:
                # the merger's drop counter also counts the attack's suppressed copies,
                # so count the eliminated duplicates from the log instead
                dups = sum(log.get(mm, {}).get("discarded", 0) for mm in m["members"])
                report(dups == recv - supp, f"zone {zone:2s} [2] elimination exact  duplicates eliminated={dups} == "
                                            f"delivered {recv} - frames whose other copy was suppressed {supp}")
            else:
                report(dropped == recv, f"zone {zone:2s} [2] elimination exact  dropped at {m['merge']}={dropped} == delivered {recv}")
            if log is None:
                report(dropped == recv, f"zone {zone:2s} [3] both directions    every delivered frame also arrived over the other path (inferred, no .frer.csv)")
            else:
                for member, role in m["members"].items():
                    c = log.get(member, {"accepted": 0, "discarded": 0, "suppressed": 0})
                    n = c["accepted"] + c["discarded"]
                    if c["suppressed"]:
                        print(f"  ATTK  zone {zone:2s} [attack] {role:5s} path {member:13s} {c['suppressed']} copies suppressed "
                              f"(carried {n}, + suppressed = {n + c['suppressed']} / {recv})")
                        continue
                    report(n == recv, f"zone {zone:2s} [3] {role:5s} path {member:13s} carried {n}/{recv} frames "
                                      f"(first to arrive {c['accepted']}x)")

    print("-- ordinary (non-replicated) flows")
    frer_ports = {m["port"] for m in meta.values()}
    for (node, i), v in sorted(counts.items()):
        p = ports.get((node, i))
        if v.get("packetReceived", 0) and not v.get("packetSent", 0) and p not in frer_ports:
            sent = sum(w.get("packetSent", 0) for k, w in counts.items() if ports.get(k) == p)
            report(sent - 1 <= v["packetReceived"] <= sent, f"{node}.app[{i}] port {p}: sent={sent} received={v['packetReceived']}")

    if a.ref:
        print(f"-- check 4: gPTP offset to the grandmaster vs {a.ref} (after {WARMUP}s warm-up)")
        on, off = clock_offsets(a.run), clock_offsets(a.ref)
        common = sorted(set(on) & set(off))
        diff = max(((on[n] - off[n]) * 1e9, n) for n in common)
        report(diff[0] <= a.gptp_tol_ns,
               f"[4] {len(common)} clocks; largest increase of max|offset|: {diff[0]:.1f} ns at {diff[1]} (tol {a.gptp_tol_ns} ns)")
        print(f"        worst max|offset|: reference {max(off.values())*1e9:.1f} ns, this run {max(on.values())*1e9:.1f} ns")

    print("RESULT:", "ALL CHECKS PASS" if ok_all else "SOME CHECKS FAILED")
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
