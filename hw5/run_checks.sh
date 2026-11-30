#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p results
: > results/summary.txt
printf 'HW5 Spin verification summary\n' | tee -a results/summary.txt

run_variant() {
    variant=$1
    shift
    spin "$@" -a request_response.pml > "results/${variant}_generation.log" 2>&1
    cc -O2 -o pan pan.c
    for property in ack_has_request idle_is_clear no_error request_gets_ack eventual_ack; do
        log="results/${variant}_${property}.log"
        : > "$log"
        set +e
        ./pan -a -N "$property" > "$log" 2>&1
        result=$?
        set -e
        errors=$(sed -n 's/.*errors: \([0-9][0-9]*\).*/\1/p' "$log" | tail -n 1)
        if [ -f request_response.pml.trail ]; then
            cp request_response.pml.trail "results/${variant}_${property}.trail"
            rm -f request_response.pml.trail
        fi
        printf 'verifier_exit=%s\n' "$result" >> "$log"
        if [ "$errors" = 0 ]; then
            status=PASS
        else
            status="COUNTEREXAMPLE ($errors errors)"
        fi
        printf '%-8s %-20s %s\n' "$variant" "$property" "$status" | tee -a results/summary.txt
    done
    rm -f pan pan.[chmpt] pan.b
}

# Original P09 graph includes the nondeterministic s1 -> s1 transition.
run_variant original -DRETRY_LOOP

# P09 exercise: remove s1 -> s1; the only req transition now leads to ack.
run_variant fixed

# Replay and preserve the shortest response counterexample from the original graph.
cp results/original_request_gets_ack.trail request_response.pml.trail
spin -DRETRY_LOOP -t -p -g request_response.pml > results/original_response_counterexample.log 2>&1
rm -f request_response.pml.trail

rm -f _spin_nvr.tmp
