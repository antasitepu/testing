#!/usr/bin/env bash
set -uo pipefail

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

output_dir="${GOLD_TUNING_OUTPUT_DIR:-test-results/session-clean-tuning}"
max_bars="${GOLD_TUNING_MAX_BARS:-50000}"
mkdir -p "$output_dir"

if lsof -nP -iTCP:3000 -sTCP:LISTEN >/dev/null 2>&1; then
    echo "refusing to tune while the app is listening on port 3000" >&2
    exit 1
fi

test_name_for_plan() {
    case "$1" in
        ict | smc) echo print_ict_smc_grid_from_database ;;
        rsi | qm) echo print_rsi_qm_grid_from_database ;;
        trend | mean | orb | squeeze) echo print_trend_mean_grid_from_database ;;
        *) return 1 ;;
    esac
}

mean_candidate_labels() {
    local zscore adx bandwidth rr atr
    for zscore in 1.5 2; do
        for adx in 20 25; do
            for bandwidth in 0.05 0.08; do
                for rr in 0.8 1 1.2; do
                    for atr in 0.05 0.1 0.2; do
                        printf 'mean-z%s-adx%s-bw%s-rr%s-atr%s\n' \
                            "$zscore" "$adx" "$bandwidth" "$rr" "$atr"
                    done
                done
            done
        done
    done
}

run_mean_profile() {
    local timeframe="$1"
    local profile="mean-${timeframe}"
    local done_file="$output_dir/${profile}.done"
    local log_file="$output_dir/${profile}.log"
    local temporary_log="$log_file.tmp"
    local candidate_dir="$output_dir/.candidates/$profile"
    local candidate_count=72
    local candidate_index=0
    local candidate

    [[ -f "$done_file" ]] && return 0
    mkdir -p "$candidate_dir"
    : > "$temporary_log"

    while IFS= read -r candidate; do
        candidate_index=$((candidate_index + 1))
        local candidate_log="$candidate_dir/${candidate}.log"
        local candidate_done="$candidate_dir/${candidate}.done"
        if [[ ! -f "$candidate_done" ]]; then
            printf 'RUNNING,mean,%s,%s,candidate=%s/%s,%s\n' \
                "$timeframe" "$(date -u +%FT%TZ)" "$candidate_index" \
                "$candidate_count" "$candidate" > "$output_dir/${profile}.status"
            local candidate_tmp="$candidate_log.tmp"
            if GOLD_TUNING_PLAN=mean \
                GOLD_TUNING_TIMEFRAME="$timeframe" \
                GOLD_TUNING_CANDIDATE="$candidate" \
                GOLD_TUNING_MAX_BARS="$max_bars" \
                nice -n 10 cargo test --release --lib -p gold-monitoring-server \
                    print_trend_mean_grid_from_database \
                    -- --ignored --nocapture > "$candidate_tmp" 2>&1; then
                mv "$candidate_tmp" "$candidate_log"
                touch "$candidate_done"
            else
                local code=$?
                mv "$candidate_tmp" "$candidate_log"
                printf 'FAILED,mean,%s,%s,%s,candidate=%s/%s,%s\n' \
                    "$timeframe" "$code" "$(date -u +%FT%TZ)" \
                    "$candidate_index" "$candidate_count" "$candidate" \
                    > "$output_dir/${profile}.status"
                return "$code"
            fi
        fi
        cat "$candidate_log" >> "$temporary_log"
    done < <(mean_candidate_labels)

    mv "$temporary_log" "$log_file"
    touch "$done_file"
    printf 'DONE,mean,%s,%s\n' "$timeframe" "$(date -u +%FT%TZ)" \
        > "$output_dir/${profile}.status"
}

tuning_plans() {
    local values="${GOLD_TUNING_PLANS:-rsi smc trend ict qm mean}"
    printf '%s\n' $values
}

tuning_timeframes() {
    local values="${GOLD_TUNING_TIMEFRAMES:-1m 5m 15m 30m 1h 4h 1d}"
    printf '%s\n' $values
}

run_plan() {
    local plan="$1"
    local test_name
    test_name="$(test_name_for_plan "$plan")"
    local timeframe
    for timeframe in $(tuning_timeframes); do
        if [[ "$plan" == "mean" ]]; then
            run_mean_profile "$timeframe" || return $?
            continue
        fi
        local profile="${plan}-${timeframe}"
        local done_file="$output_dir/${profile}.done"
        local log_file="$output_dir/${profile}.log"
        local temporary_log="$log_file.tmp"
        if [[ -f "$done_file" ]]; then
            continue
        fi
        printf 'RUNNING,%s,%s,%s\n' "$plan" "$timeframe" "$(date -u +%FT%TZ)" \
            > "$output_dir/${profile}.status"
        if GOLD_TUNING_PLAN="$plan" \
            GOLD_TUNING_TIMEFRAME="$timeframe" \
            GOLD_TUNING_MAX_BARS="$max_bars" \
            nice -n 10 cargo test --release --lib -p gold-monitoring-server "$test_name" \
                -- --ignored --nocapture > "$temporary_log" 2>&1; then
            mv "$temporary_log" "$log_file"
            touch "$done_file"
            printf 'DONE,%s,%s,%s\n' "$plan" "$timeframe" "$(date -u +%FT%TZ)" \
                > "$output_dir/${profile}.status"
        else
            local code=$?
            mv "$temporary_log" "$log_file"
            printf 'FAILED,%s,%s,%s,%s\n' "$plan" "$timeframe" "$code" \
                "$(date -u +%FT%TZ)" > "$output_dir/${profile}.status"
            return "$code"
        fi
    done
}

while IFS= read -r plan; do
    if ! run_plan "$plan"; then
        exit 1
    fi
done < <(tuning_plans)
