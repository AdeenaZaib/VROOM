#!/bin/bash
# Task 35: parity runs. One run per config family, spread over the 7 conditions (repetition =
# BER/load: r0-4 BER 1e-10 .. 5e-7 at mid load, r5 high load, r6 low load), with the collector
# (--network=LiveRing), then the parity test against the offline extractors and the campaign.
#
# Usage (in fyp_live/, after `source setenv` in OMNeT++ and `source env.sh`):
#   bash run_parity.sh
set -u
OUT=results_parity
JOBS=4
mkdir -p "$OUT"

sim() {   # sim <config> <run number>
    ./fyp_live -u Cmdenv -n ".:$INET/src" -l "$INET/src/INET" --cmdenv-express-mode=true \
        --cmdenv-log-level=warn --network=LiveRing --result-dir="$OUT" -f combined.ini \
        -c "$1" -r "$2" > "$OUT/log_$1_r$2.txt" 2>&1 \
        && echo "  done    $1 -r $2" || echo "  FAILED  $1 -r $2 (see $OUT/log_$1_r$2.txt)"
}

runno() { # runno <config> <iteration text, e.g. p=0.01,> <repetition> -> run number
    ./fyp_live -n ".:$INET/src" -l "$INET/src/INET" -f combined.ini -c "$1" -q runs 2>/dev/null \
        | grep -- "$2" | grep -E "repetition=$3\$" | head -1 | sed -E 's/^Run ([0-9]+):.*/\1/'
}

SUP_P001=$(runno Combined_FrerSuppress 'p=0.01,' 4)    # weak suppression, highest BER
SUP_P1=$(runno Combined_FrerSuppress 'p=1,' 3)
[ -z "$SUP_P1" ] && SUP_P1=$(runno Combined_FrerSuppress 'p=1.0,' 3)
DEL_2US=$(runno Combined_FrerDelay 'delay=2,' 5)        # strongest FRER delay, high load
for v in SUP_P001 SUP_P1 DEL_2US; do
    [ -z "${!v}" ] && { echo "could not find the run number for $v (check: ./fyp_live ... -q runs)"; exit 1; }
done

RUNS=(
  "Combined_Benign 5"            # high load
  "Combined_Benign 4"            # highest BER
  "Combined_Drift_100 2"         # weakest drift
  "Combined_Delay_200ns 4"       # weakest gPTP delay, highest BER
  "Combined_Delay_20000ns 0"     # strongest gPTP delay
  "Combined_Starve_250ms 6"      # shortest starvation, low load
  "Combined_Starve_4000ms 1"     # longest starvation
  "Combined_FrerSuppress $SUP_P001"
  "Combined_FrerSuppress $SUP_P1"
  "Combined_FrerDelay $DEL_2US"
)

echo "Parity runs: ${#RUNS[@]} simulations, $JOBS at a time -> $OUT/"
i=0
for r in "${RUNS[@]}"; do
    set -- $r
    sim "$1" "$2" &
    i=$((i + 1))
    [ $((i % JOBS)) -eq 0 ] && wait
done
wait

echo
python3 parity_test.py --results "$OUT" --campaign ../fyp/results
