#!/usr/bin/env python3
"""
parity_test.py -- Task 35: one table, every parity check, every run in a folder.

Per run (a <run>.live_frer_features.csv marks a collector run):
  inputs FRER / gPTP   check_raw.py      collector inputs == .frer.csv / .vec of the same run
  FRER features (25)   compare_frer.py   == frer_extract + zone_norm (22 frer_* + dev/ewma/sum8)
  gPTP features (36)   compare_gptp.py   == extract_features_v2 + add_gptp_crosszone_residuals
  campaign             .frer.csv byte-identical to the campaign run (collector changes nothing)

Writes <results>/parity_summary.md and exits 0 only if everything is SAME.

Usage (in fyp_live/, after `source setenv`):
  python3 parity_test.py --results results_parity --campaign ../fyp/results
"""
import argparse, filecmp, re, subprocess, sys
from pathlib import Path


def run_script(args):
    p = subprocess.run([sys.executable] + args, capture_output=True, text=True)
    return p.stdout + p.stderr


def per_run(output):
    """split a check script's output into {run: text} at its '== <run>' headers"""
    blocks, cur = {}, None
    for line in output.splitlines():
        m = re.match(r"^== (.+)$", line)
        if m:
            cur = m.group(1).strip(); blocks[cur] = []
        elif cur:
            blocks[cur].append(line)
    return {k: "\n".join(v) for k, v in blocks.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="results_parity")
    ap.add_argument("--campaign", default="../fyp/results")
    ap.add_argument("--frer-dir", default="frer")
    ap.add_argument("--zone-norm", default="zone_norm.py")
    ap.add_argument("--extractor", default="extract_features_v2.py")
    ap.add_argument("--combined", default="extract_combined.py")
    a = ap.parse_args()
    rd = Path(a.results)
    runs = sorted(p.name[:-len(".live_frer_features.csv")] for p in rd.glob("*.live_frer_features.csv"))
    if not runs:
        sys.exit(f"no collector runs (*.live_frer_features.csv) in {rd}")

    print(f"{len(runs)} runs in {rd}; running the checks ...")
    raw = per_run(run_script(["check_raw.py", "--results", str(rd)]))
    frer = per_run(run_script(["compare_frer.py", "--results", str(rd), "--frer-dir", a.frer_dir,
                               "--zone-norm", a.zone_norm]))
    gptp = per_run(run_script(["compare_gptp.py", "--results", str(rd), "--extractor", a.extractor,
                               "--combined", a.combined]))

    def verdict(text, same_pattern):
        if text is None:
            return "MISSING"
        return "SAME" if re.search(same_pattern, text) and "DIFF" not in text and "only on one side" not in text else "DIFF"

    header = ["run", "inputs FRER", "inputs gPTP", "FRER features (25)", "gPTP features (36)", "campaign .frer.csv"]
    rows, details, ok = [], [], True
    for r in runs:
        t = raw.get(r)
        in_frer = "SAME" if t and "FRER: SAME" in t else ("MISSING" if t is None else "DIFF")
        in_gptp = "SAME" if t and "gPTP: SAME" in t else ("MISSING" if t is None else "DIFF")
        f = verdict(frer.get(r), r"all 25 columns SAME")
        g = verdict(gptp.get(r), r"all 36 columns SAME")
        camp = Path(a.campaign) / f"{r}.frer.csv"
        c = ("SAME" if filecmp.cmp(rd / f"{r}.frer.csv", camp, shallow=False) else "DIFF") if camp.exists() else "no campaign file"
        row = [r, in_frer, in_gptp, f, g, c]
        rows.append(row)
        if any(v != "SAME" for v in row[1:]):
            ok = False
            details.append(f"### {r}\n```\n{t or ''}\n{frer.get(r, '')}\n{gptp.get(r, '')}\n```")

    md = ["# Live collector parity test (Task 35)", "",
          f"Results: `{rd}`; campaign: `{a.campaign}`.", "",
          "| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    md += ["| " + " | ".join(row) + " |" for row in rows]
    md += ["", f"**{'PASS' if ok else 'FAIL'}**: {sum(all(v == 'SAME' for v in r[1:]) for r in rows)} of {len(rows)} runs SAME in every check."]
    if details:
        md += ["", "## Details of the failing runs", ""] + details
    out = rd / "parity_summary.md"
    out.write_text("\n".join(md) + "\n")

    w = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(header)]
    w[0] = min(w[0], 60)
    print()
    print("  ".join(h.ljust(w[i]) for i, h in enumerate(header)))
    for r in rows:
        print("  ".join((v if i else v[:60]).ljust(w[i]) for i, v in enumerate(r)))
    print(f"\n{'PASS' if ok else 'FAIL'}  (table written to {out})")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
