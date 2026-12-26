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

grid_dir="${GOLD_TUNING_GRID_DIR:-test-results/session-clean-tuning}"
output_dir="${GOLD_TUNING_VALIDATION_DIR:-test-results/session-clean-validation}"
max_bars="${GOLD_TUNING_MAX_BARS:-50000}"
mkdir -p "$output_dir"

if lsof -nP -iTCP:3000 -sTCP:LISTEN >/dev/null 2>&1; then
    echo "refusing to validate tuning while the app is listening on port 3000" >&2
    exit 1
fi

top_candidate() {
    local plan="$1"
    local timeframe="$2"
    local log_file="$grid_dir/${plan}-${timeframe}.log"
    [[ -f "$log_file" ]] || return 0
    awk -F, -v timeframe="$timeframe" '
        $1 == "timeframe" && $2 == timeframe && $5 ~ /^[0-9]+$/ {
            print $7 "\t" $4
        }
        ($1 == "ICT" || $1 == "SMC" || $1 == "RSI" ||
         $1 == "QUASIMODO" || $1 == "TREND_BREAKOUT" ||
         $1 == "MEAN_REVERSION" || $1 == "SESSION_BREAKOUT" ||
         $1 == "VOLATILITY_SQUEEZE") && $3 ~ /^[0-9]+$/ {
            print $5 "\t" $2
        }
    ' "$log_file" | sort -t $'\t' -k1,1gr | head -n 1 | cut -f 2-
}

run_candidate() {
    local plan="$1"
    local timeframe="$2"
    local role="$3"
    local candidate="$4"
    local profile="${plan}-${timeframe}-${role}"
    local log_file="$output_dir/${profile}.log"
    local done_file="$output_dir/${profile}.done"
    local temporary_log="$log_file.tmp"

    [[ -f "$done_file" ]] && return 0
    printf 'RUNNING,%s,%s,%s,%s,%s\n' \
        "$plan" "$timeframe" "$role" "$candidate" "$(date -u +%FT%TZ)" \
        > "$output_dir/${profile}.status"
    if GOLD_TUNING_PLAN="$plan" \
        GOLD_TUNING_TIMEFRAME="$timeframe" \
        GOLD_TUNING_CANDIDATE="$candidate" \
        GOLD_TUNING_MAX_BARS="$max_bars" \
        nice -n 10 cargo test --release --lib -p gold-monitoring-server \
            print_selected_candidate_validation_from_database \
            -- --ignored --nocapture > "$temporary_log" 2>&1; then
        mv "$temporary_log" "$log_file"
        touch "$done_file"
        printf 'DONE,%s,%s,%s,%s,%s\n' \
            "$plan" "$timeframe" "$role" "$candidate" "$(date -u +%FT%TZ)" \
            > "$output_dir/${profile}.status"
    else
        local code=$?
        mv "$temporary_log" "$log_file"
        printf 'FAILED,%s,%s,%s,%s,%s,%s\n' \
            "$plan" "$timeframe" "$role" "$candidate" "$code" \
            "$(date -u +%FT%TZ)" > "$output_dir/${profile}.status"
        return "$code"
    fi
}

run_pair() {
    local plan="$1"
    local timeframe="$2"
    local candidate="$3"
    local profile="${plan}-${timeframe}-pair"
    local baseline_done="$output_dir/${plan}-${timeframe}-baseline.done"
    local candidate_done="$output_dir/${plan}-${timeframe}-candidate.done"
    local log_file="$output_dir/${profile}.log"
    local temporary_log="$log_file.tmp"

    if [[ -f "$baseline_done" && -f "$candidate_done" ]]; then
        return 0
    fi
    printf 'RUNNING,%s,%s,pair,%s,%s\n' \
        "$plan" "$timeframe" "$candidate" "$(date -u +%FT%TZ)" \
        > "$output_dir/${profile}.status"
    if GOLD_TUNING_PLAN="$plan" \
        GOLD_TUNING_TIMEFRAME="$timeframe" \
        GOLD_TUNING_CANDIDATE="$candidate" \
        GOLD_TUNING_INCLUDE_BASELINE=1 \
        GOLD_TUNING_MAX_BARS="$max_bars" \
        nice -n 10 cargo test --release --lib -p gold-monitoring-server \
            print_selected_candidate_validation_from_database \
            -- --ignored --nocapture > "$temporary_log" 2>&1; then
        mv "$temporary_log" "$log_file"
        touch "$baseline_done" "$candidate_done"
        printf 'DONE,%s,%s,pair,%s,%s\n' \
            "$plan" "$timeframe" "$candidate" "$(date -u +%FT%TZ)" \
            > "$output_dir/${profile}.status"
    else
        local code=$?
        mv "$temporary_log" "$log_file"
        printf 'FAILED,%s,%s,pair,%s,%s,%s\n' \
            "$plan" "$timeframe" "$candidate" "$code" \
            "$(date -u +%FT%TZ)" > "$output_dir/${profile}.status"
        return "$code"
    fi
}

tuning_plans() {
    local values="${GOLD_TUNING_PLANS:-rsi smc trend ict qm mean}"
    printf '%s\n' $values
}

tuning_timeframes() {
    local values="${GOLD_TUNING_TIMEFRAMES:-1m 5m 15m 30m 1h 4h 1d}"
    printf '%s\n' $values
}

while IFS= read -r plan; do
    while IFS= read -r timeframe; do
        candidate="$(top_candidate "$plan" "$timeframe")"
        if [[ -n "$candidate" ]]; then
            run_pair "$plan" "$timeframe" "$candidate" || exit 1
        else
            run_candidate "$plan" "$timeframe" baseline baseline-current || exit 1
        fi
    done < <(tuning_timeframes)
done < <(tuning_plans)
