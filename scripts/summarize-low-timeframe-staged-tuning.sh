#!/usr/bin/env bash
set -euo pipefail

metric_fields() {
    local log_file="$1"
    local stage="$2"
    local label="$3"
    [[ -f "$log_file" && -n "$label" ]] || { printf ',,,,,,'; return; }
    awk -F, -v stage="$stage" -v label="$label" '
        $1 == "STAGED" && $2 == stage && $5 == label {
            printf "%s,%s,%s,%s,%s,%s", $9, $10, $11, $12, $13, $14
        }
    ' "$log_file"
}

main() {
    local root="${1:-test-results/low-timeframe-staged-tuning}"
    printf 'plan,timeframe,decision,candidate,trainTrades,trainWinRate,trainNetR,trainExpectancyR,trainProfitFactor,trainMaxDdR,validationTrades,validationWinRate,validationNetR,validationExpectancyR,validationProfitFactor,validationMaxDdR,testTrades,testWinRate,testNetR,testExpectancyR,testProfitFactor,testMaxDdR,baselineTestTrades,baselineTestWinRate,baselineTestNetR,baselineTestExpectancyR,baselineTestProfitFactor,baselineTestMaxDdR\n'
    local decision_file artifact_dir name plan timeframe decision candidate
    while IFS= read -r decision_file; do
        artifact_dir="$(dirname "$decision_file")"
        name="$(basename "$artifact_dir")"
        plan="${name%%-*}"
        name="${name#*-}"
        timeframe="${name%%-*}"
        decision="$(cat "$decision_file")"
        if [[ -f "$artifact_dir/winner.txt" ]]; then
            candidate="$(cat "$artifact_dir/winner.txt")"
        else
            candidate=""
        fi
        printf '%s,%s,%s,%s,' "$plan" "$timeframe" "$decision" "$candidate"
        metric_fields "$artifact_dir/train.log" TRAIN "$candidate"
        printf ','
        metric_fields "$artifact_dir/validation.log" VALIDATION "$candidate"
        printf ','
        metric_fields "$artifact_dir/test.log" TEST "$candidate"
        printf ','
        metric_fields "$artifact_dir/test.log" TEST baseline-current
        printf '\n'
    done < <(find "$root" -mindepth 2 -maxdepth 2 -name decision.txt | sort)
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
