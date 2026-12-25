#!/usr/bin/env bash
set -euo pipefail

artifact_key() {
    printf '%s' "$1" | shasum -a 256 | awk '{print $1}'
}

artifact_payload_with_salt() {
    local payload="$1"
    if [[ -n "${GOLD_TUNING_DEPENDENCY_SALT:-}" ]]; then
        printf '%s|dependencySalt=%s\n' "$payload" "$GOLD_TUNING_DEPENDENCY_SALT"
    else
        printf '%s\n' "$payload"
    fi
}

shortlist_from_log() {
    awk -F, '
        $1 == "STAGED" && $2 == "TRAIN" && $9 >= 30 &&
        $11 > 0 && $12 > 0 && $13 > 1 {
            print $11 "\t" $12 "\t" $9 "\t" $5
        }
    ' "$1" \
        | sort -t $'\t' -k1,1gr -k2,2gr -k3,3gr -k4,4 \
        | head -n 5 | cut -f 4 | paste -sd, -
}

train_classification() {
    local shortlist
    shortlist="$(shortlist_from_log "$1")"
    if [[ -n "$shortlist" ]]; then
        echo SHORTLIST
        return
    fi
    local maximum_trades
    maximum_trades="$(awk -F, '$1 == "STAGED" && $2 == "TRAIN" {if ($9 > max) max=$9} END {print max+0}' "$1")"
    if (( maximum_trades < 30 )); then
        echo INSUFFICIENT_SAMPLE
    else
        echo KEPT_BASELINE
    fi
}

validation_winner_from_log() {
    awk -F, '
        $1 == "STAGED" && $2 == "VALIDATION" && $9 >= 30 &&
        $11 > 0 && $12 > 0 && $13 > 1 {
            print $11 "\t" $12 "\t" $9 "\t" $5
        }
    ' "$1" \
        | sort -t $'\t' -k1,1gr -k2,2gr -k3,3gr -k4,4 \
        | head -n 1 | cut -f 4
}

metrics_json() {
    local log_file="$1"
    local stage="$2"
    local label="$3"
    awk -F, -v stage="$stage" -v label="$label" '
        $1 == "STAGED" && $2 == stage && $5 == label {
            printf "{\"totalTrades\":%s,\"winRate\":\"%s\",\"netR\":\"%s\",\"expectancyR\":\"%s\",\"profitFactor\":\"%s\",\"maxDrawdownR\":\"%s\"}",
                $9, $10, $11, $12, $13, $14
        }
    ' "$log_file"
}

typed_promotion_decision() {
    local validation_log="$1"
    local test_log="$2"
    local winner="$3"
    local evidence
    evidence="{\"baselineTest\":$(metrics_json "$test_log" TEST baseline-current),\"candidateValidation\":$(metrics_json "$validation_log" VALIDATION "$winner"),\"candidateTest\":$(metrics_json "$test_log" TEST "$winner")}" 
    GOLD_TUNING_EVIDENCE_JSON="$evidence" \
        cargo test --release --lib -p gold-monitoring-server \
            print_low_timeframe_promotion_decision -- --ignored --nocapture 2>&1 \
        | awk -F, '$1 == "DECISION" && !printed {print $2; printed = 1}'
}

source_hash() {
    local repo_root="$1"
    # runtime.rs was split into apps/server/src/runtime/; hash the module tree.
    find \
        "$repo_root/apps/server/src/runtime" \
        "$repo_root/apps/server/src/runtime_profiles.rs" \
        "$repo_root/apps/server/src/tuning_protocol.rs" \
        "$repo_root/crates/analysis-core/src" \
        "$repo_root/crates/analysis-plans/src" \
        "$repo_root/crates/backtest-engine/src" \
        -type f -print0 \
        | sort -z \
        | xargs -0 shasum -a 256 \
        | shasum -a 256 \
        | awk '{print $1}'
}

tuning_plans() {
    local values="${GOLD_TUNING_PLANS:-rsi smc trend ict qm mean}"
    printf '%s\n' $values
}

tuning_timeframes() {
    local values="${GOLD_TUNING_TIMEFRAMES:-1m 5m 15m}"
    printf '%s\n' $values
}

run_stage() {
    local stage="$1"
    local plan="$2"
    local timeframe="$3"
    local artifact_dir="$4"
    local candidates="${5:-}"
    local winner="${6:-}"
    local log_file="$artifact_dir/${stage}.log"
    local done_file="$artifact_dir/${stage}.done"
    [[ -f "$done_file" ]] && return

    printf 'RUNNING,%s,%s,%s,%s\n' "$stage" "$plan" "$timeframe" "$(date -u +%FT%TZ)" \
        > "$artifact_dir/${stage}.status"
    local temporary_log="$log_file.tmp"
    GOLD_TUNING_STAGE="$stage" \
        GOLD_TUNING_PLAN="$plan" \
        GOLD_TUNING_TIMEFRAME="$timeframe" \
        GOLD_TUNING_CANDIDATES="$candidates" \
        GOLD_TUNING_CANDIDATE="$winner" \
        GOLD_TUNING_MAX_BARS="${GOLD_TUNING_MAX_BARS:-50000}" \
        nice -n 10 cargo test --release --lib -p gold-monitoring-server \
            print_low_timeframe_staged_tuning_from_database \
            -- --ignored --nocapture > "$temporary_log" 2>&1
    mv "$temporary_log" "$log_file"
    touch "$done_file"
    printf 'DONE,%s,%s,%s,%s\n' "$stage" "$plan" "$timeframe" "$(date -u +%FT%TZ)" \
        > "$artifact_dir/${stage}.status"
}

main() {
    local repo_root
    repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
    cd "$repo_root"
    if [[ -f .env ]]; then
        set -a
        source .env
        set +a
    fi
    : "${DATABASE_URL:?DATABASE_URL is required}"

    export GOLD_TUNING_SYMBOL="${GOLD_TUNING_SYMBOL:-XAUUSD}"
export GOLD_TUNING_SPREAD_PRICE="${GOLD_TUNING_SPREAD_PRICE:-0.20}"
export GOLD_TUNING_CANDLE_REFERENCE="${GOLD_TUNING_CANDLE_REFERENCE:-BID}"

    if lsof -nP -iTCP:3000 -sTCP:LISTEN >/dev/null 2>&1; then
        echo "refusing to tune while the app is listening on port 3000" >&2
        exit 1
    fi

    local output_root="${GOLD_STAGED_TUNING_DIR:-test-results/low-timeframe-staged-tuning}"
    mkdir -p "$output_root"
    local audit_log="$output_root/dataset-audit.log"
    cargo test --release --lib -p gold-monitoring-server \
        print_session_clean_dataset_audit_from_database \
        -- --ignored --nocapture > "$audit_log.tmp" 2>&1
    mv "$audit_log.tmp" "$audit_log"

    local code_hash
    code_hash="$(source_hash "$repo_root")"
    local plan timeframe dataset_line dataset_hash payload key artifact_dir classification shortlist winner
    while IFS= read -r plan; do
        while IFS= read -r timeframe; do
            dataset_line="$(awk -F, -v tf="$timeframe" '$1 == "DATASET" && $3 == tf {print; exit}' "$audit_log")"
            [[ -n "$dataset_line" ]] || { echo "missing dataset identity for $timeframe" >&2; exit 1; }
            dataset_hash="$(awk -F, '{print $11}' <<< "$dataset_line")"
            payload="symbol=${GOLD_TUNING_SYMBOL}|dataset=${dataset_hash}|policy=$(awk -F, '{print $9}' <<< "$dataset_line")|override=$(awk -F, '{print $10}' <<< "$dataset_line")|plan=${plan}|timeframe=${timeframe}|source=${code_hash}|grid=low-tf-grid-v1|execution=ohlc-conservative-v1|maxBars=${GOLD_TUNING_MAX_BARS:-50000}|spread=${GOLD_TUNING_SPREAD_PRICE:-0.20}|reference=${GOLD_TUNING_CANDLE_REFERENCE:-BID}"
            payload="$(artifact_payload_with_salt "$payload")"
            key="$(artifact_key "$payload")"
            artifact_dir="$output_root/$plan-$timeframe-$key"
            mkdir -p "$artifact_dir"
            printf '%s\n' "$payload" > "$artifact_dir/manifest.txt"
            printf '%s\n' "$dataset_line" >> "$artifact_dir/manifest.txt"

            run_stage train "$plan" "$timeframe" "$artifact_dir"
            classification="$(train_classification "$artifact_dir/train.log")"
            printf '%s\n' "$classification" > "$artifact_dir/train.decision"
            if [[ "$classification" != SHORTLIST ]]; then
                printf '%s\n' "$classification" > "$artifact_dir/decision.txt"
                continue
            fi
            shortlist="$(shortlist_from_log "$artifact_dir/train.log")"
            printf '%s\n' "$shortlist" > "$artifact_dir/shortlist.txt"

            run_stage validation "$plan" "$timeframe" "$artifact_dir" "$shortlist"
            winner="$(validation_winner_from_log "$artifact_dir/validation.log")"
            if [[ -z "$winner" ]]; then
                maximum_trades="$(awk -F, '$1 == "STAGED" && $2 == "VALIDATION" {if ($9 > max) max=$9} END {print max+0}' "$artifact_dir/validation.log")"
                if (( maximum_trades < 30 )); then
                    echo INSUFFICIENT_SAMPLE > "$artifact_dir/decision.txt"
                else
                    echo KEPT_BASELINE > "$artifact_dir/decision.txt"
                fi
                continue
            fi
            printf '%s\n' "$winner" > "$artifact_dir/winner.txt"
            run_stage test "$plan" "$timeframe" "$artifact_dir" "" "$winner"
            typed_promotion_decision \
                "$artifact_dir/validation.log" \
                "$artifact_dir/test.log" \
                "$winner" > "$artifact_dir/decision.txt"
        done < <(tuning_timeframes)
    done < <(tuning_plans)
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
