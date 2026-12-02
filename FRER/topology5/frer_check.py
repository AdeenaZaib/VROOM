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
  With a bit error rate (BER, step 5 D) frames are lost on the links. FRER protects only the
  REDUNDANT section (split switch -> merge switch); the first hop (talker -> split switch)
  and the last hop (merge switch -> listener) are single links. So losses are split into:
     lost on a path        one copy lost inside the redundant section (FRER masks it)
     lost on first hop     frame never reached the merge switch (or both copies lost)
     lost on last hop      accepted at the merge switch but not delivered
  and each is compared with what the BER predicts (expected + 4 sigma + 2) instead of 0.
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


def ber_of(cfg, rep):
    """Evaluate the BER of this run from the stored config line (a ?: chain on the repetition)."""
    expr = cfg.get("**.channel.ber")
    if expr is None:
        return 0.0
    expr = expr.strip('"').replace("${repetition}", str(rep))
    num = r"[-+]?[0-9.]+(?:[eE][-+]?[0-9]+)?"
    pat = re.compile(rf"\(\s*({num})\s*==\s*({num})\s*\?\s*({num})\s*:\s*({num})\s*\)")
    while True:   # innermost (a == b ? x : y) -> x or y, until a plain number is left
        new = pat.sub(lambda m: m.group(3) if float(m.group(1)) == float(m.group(2)) else m.group(4), expr)
        if new == expr:
            break
        expr = new
    try:
        return float(expr.strip().strip("()"))
    except ValueError:
        return 0.0


def loss_bound(n, ber, bits, links):
    """Allowed number of losses among n frames: expected + 4 sigma + 2 (Poisson)."""
    p = 1 - (1 - ber) ** (bits * links)
    e = n * p
    return e + 4 * e ** 0.5 + 2, e


def read_log(stem):
    """FrerProbeMerger CSV -> {member: {"accepted": n, "discarded": n}} (None if no log)."""
    p = Path(f"{stem}.frer.csv")
    if not p.exists():
        return None
    out, seen = {}, set()
    with open(p) as f:
        next(f)
        for line in f:
            _, node, stream, member, _, seq, event = line.rstrip("\n").split(",")
            d = out.setdefault(member, {"accepted": 0, "discarded": 0, "suppressed": 0, "delayed": 0})
            d[event] = d.get(event, 0) + 1
            if event == "accepted":
                if (stream, seq) in seen:   # the same frame accepted twice = duplicate delivered
                    k = "_accepted_twice_" + stream.replace("frer", "")
                    out[k] = out.get(k, 0) + 1
                seen.add((stream, seq))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run", help='FRER-on run stem, e.g. "results/Frer_Ring-#0"')
    ap.add_argument("--ref", help="FRER-off run stem (enables check 4)")
    ap.add_argument("--gptp-tol-ns", type=float, default=50.0)
    ap.add_argument("--max-loss", type=float, default=1e-3,
                    help="allowed fraction of copies lost on the links per path / of ordinary frames (BER)")
    ap.add_argument("--linkcut", action="store_true",
                    help="link-cut demo: expect zero loss but FEWER duplicates in the zones that lost a path")
    a = ap.parse_args()

    meta = json.loads((HERE / "frer_streams.json").read_text())
    scal, cfg = read_sca(a.run)
    log = read_log(a.run)
    rep = 0
    for line in open(f"{a.run}.sca"):
        if line.startswith("attr repetition "):
            rep = int(line.split()[2]); break
    # BER actually applied: the per-link values recorded in the .sca ("par ... channel ber X");
    # fall back to evaluating the config line if the links were not recorded
    link_ber = [float(l.split()[-1]) for l in open(f"{a.run}.sca")
                if l.startswith("par ") and ".channel " in l and l.split()[2] == "ber"]
    ber = max(link_ber) if link_ber else ber_of(cfg, rep)
    FRAME_BITS = 8 * 160     # 100 B payload + UDP/IP/Q/R-tag/FCS/preamble, roughly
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

    print(f"== {a.run}   (sim-time-limit {cfg.get('sim-time-limit', '?')}, seed {rep}, BER {ber:g})")
    print("-- checks 1-3, per replicated stream (sent may be 1 higher: last frame still in flight)")
    for zone, m in meta.items():
        sent, recv = sent_recv(m["talker"], m["listener"], m["port"])
        dropped = int(scal.get((f'{m["merge"]}.bridging.streamRelay.merger', "droppedPackets:count"), -1))
        if ber == 0 or log is None:
            report(sent > 0 and sent - 1 <= recv <= sent,
                   f"zone {zone:2s} [1] zero loss          sent={sent} received={recv}")
        else:
            acc = sum(log.get(mm, {}).get("accepted", 0) for mm in m["members"])
            first, ef = loss_bound(sent, ber, FRAME_BITS, 1)      # first hop (+ both paths, ~0)
            last, el = loss_bound(acc, ber, FRAME_BITS, 1)        # last hop
            report(sent - acc <= first and acc - recv <= last and recv <= acc,
                   f"zone {zone:2s} [1] FRER delivery      sent={sent} reached merge={acc} received={recv}: "
                   f"lost on first hop/both paths {sent - acc} (BER expects ~{ef:.1f}), "
                   f"on last hop {acc - recv} (~{el:.1f}); no loss caused inside the redundant section")
        if a.linkcut:
            if log is not None:
                for member, role in m["members"].items():
                    c = log.get(member, {"accepted": 0, "discarded": 0})
                    print(f"        zone {zone:2s} {role:5s} path {member:13s} carried {c['accepted'] + c['discarded']} frames")
            print(f"        zone {zone:2s} duplicates dropped at {m['merge']}: {dropped} "
                  f"(= frames whose second copy survived; {recv - dropped} frames came over one path only)")
        else:
            if log is None:
                report(dropped == recv, f"zone {zone:2s} [2] elimination exact  dropped at {m['merge']}={dropped} == delivered {recv}")
                report(dropped == recv, f"zone {zone:2s} [3] both directions    every delivered frame also arrived over the other path (inferred, no .frer.csv)")
                continue
            # from the log: every frame that reached the merge switch was accepted once; it has a
            # duplicate unless its other copy was suppressed (attack) or lost on a link (bit error)
            acc = sum(log.get(mm, {}).get("accepted", 0) for mm in m["members"])
            supp = sum(log.get(mm, {}).get("suppressed", 0) for mm in m["members"])
            dups = sum(log.get(mm, {}).get("discarded", 0) for mm in m["members"])
            carried = {mm: log.get(mm, {}).get("accepted", 0) + log.get(mm, {}).get("discarded", 0) for mm in m["members"]}
            lost = {mm: acc - carried[mm] - log.get(mm, {}).get("suppressed", 0) for mm in m["members"]}
            twice = log.get("_accepted_twice_" + zone, 0)
            report(twice == 0 and recv <= acc and acc - dups == supp + sum(lost.values()),
                   f"zone {zone:2s} [2] elimination exact  every frame accepted once ({acc}), duplicates eliminated={dups},"
                   f" single-copy frames {acc - dups} = lost on a path {sum(lost.values())}"
                   + (f" + suppressed {supp}" if supp else ""))
            for member, role in m["members"].items():
                c = log.get(member, {"accepted": 0, "discarded": 0, "suppressed": 0})
                links = len(m[role]) - 1
                bound, exp = loss_bound(acc, ber, FRAME_BITS, links)
                if c.get("delayed"):
                    print(f"  ATTK  zone {zone:2s} [attack] {role:5s} path {member:13s} {c['delayed']} copies delayed "
                          f"(all still carried; first to arrive {c['accepted']}x)")
                if c.get("suppressed"):
                    print(f"  ATTK  zone {zone:2s} [attack] {role:5s} path {member:13s} {c['suppressed']} copies suppressed "
                          f"(carried {carried[member]}, lost on the path {lost[member]})")
                    continue
                report(lost[member] <= (bound if ber else 0),
                       f"zone {zone:2s} [3] {role:5s} path {member:13s} carried {carried[member]}/{acc} frames, "
                       f"lost on the path {lost[member]}" + (f" (BER expects ~{exp:.1f})" if ber else "")
                       + f", first to arrive {c['accepted']}x")

    print("-- ordinary (non-replicated) flows")
    frer_ports = {m["port"] for m in meta.values()}
    for (node, i), v in sorted(counts.items()):
        p = ports.get((node, i))
        if v.get("packetReceived", 0) and not v.get("packetSent", 0) and p not in frer_ports:
            sent = sum(w.get("packetSent", 0) for k, w in counts.items() if ports.get(k) == p)
            loss = sent - v["packetReceived"]
            # generous bound: frame up to 1450 B incl. headers, up to 4 links (talker..listener)
            bound, exp = loss_bound(sent, ber, 8 * 1450, 4)
            report(loss <= (bound if ber else max(1, a.max_loss * sent)),
                   f"{node}.app[{i}] port {p}: sent={sent} received={v['packetReceived']} (lost {loss}, {100 * loss / max(sent, 1):.3f} %"
                   + (f", BER bound {100 * bound / max(sent, 1):.2f} %)" if ber else ")"))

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
