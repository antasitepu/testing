#!/usr/bin/env bash
set -uo pipefail

setup_environment() {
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

    output_dir="${GOLD_TUNING_OUTPUT_DIR:-test-results/session-clean-tuning}"
    max_bars="${GOLD_TUNING_MAX_BARS:-50000}"
    mkdir -p "$output_dir"

    if lsof -nP -iTCP:3000 -sTCP:LISTEN >/dev/null 2>&1; then
        echo "refusing to tune while the app is listening on port 3000" >&2
        exit 1
    fi
}

mean_shard_index() {
    local value="${GOLD_TUNING_SHARD_INDEX:-0}"
    if [[ ! "$value" =~ ^[0-9]+$ ]]; then
        value=0
    fi
    printf '%s\n' "$value"
}

mean_shard_count() {
    local value="${GOLD_TUNING_SHARD_COUNT:-1}"
    if [[ ! "$value" =~ ^[0-9]+$ ]] || (( value < 1 )); then
        value=1
    fi
    printf '%s\n' "$value"
}

mean_worker_count() {
    local workers="${GOLD_TUNING_MEAN_WORKERS:-4}"
    if [[ ! "$workers" =~ ^[0-9]+$ ]] || (( workers < 1 )); then
        workers=4
    fi
    local cpus
    cpus="$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)"
    if [[ "$cpus" =~ ^[0-9]+$ ]] && (( workers > cpus )); then
        workers="$cpus"
    fi
    printf '%s\n' "$workers"
}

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

run_mean_candidate() {
    local timeframe="$1"
    local candidate="$2"
    local candidate_dir="$3"
    local candidate_log="$candidate_dir/${candidate}.log"
    local candidate_done="$candidate_dir/${candidate}.done"
    local candidate_tmp="$candidate_log.tmp"
    local candidate_exit="$candidate_dir/${candidate}.exit"
    local code=0

    rm -f "$candidate_exit"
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
        code=$?
        mv "$candidate_tmp" "$candidate_log"
    fi
    printf '%s\n' "$code" > "$candidate_exit"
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
    local candidate workers running shard_index shard_count
    local failed=0 failed_code=0 failed_index=0 failed_candidate=""

    [[ -f "$done_file" ]] && return 0
    mkdir -p "$candidate_dir"
    : > "$temporary_log"
    workers="$(mean_worker_count)"
    shard_index="$(mean_shard_index)"
    shard_count="$(mean_shard_count)"
    if (( shard_index >= shard_count )); then
        echo "mean shard index must be less than shard count" >&2
        return 1
    fi

    while IFS= read -r candidate; do
        candidate_index=$((candidate_index + 1))
        if (( (candidate_index - 1) % shard_count != shard_index )); then
            continue
        fi
        local candidate_done="$candidate_dir/${candidate}.done"
        if [[ -f "$candidate_done" ]]; then
            continue
        fi
        printf 'RUNNING,mean,%s,%s,candidate=%s/%s,%s\n' \
            "$timeframe" "$(date -u +%FT%TZ)" "$candidate_index" \
            "$candidate_count" "$candidate" > "$output_dir/${profile}.status"
        while true; do
            running="$(jobs -rp | wc -l | tr -d '[:space:]')"
            (( running < workers )) && break
            sleep 1
        done
        run_mean_candidate "$timeframe" "$candidate" "$candidate_dir" &
    done < <(mean_candidate_labels)
    wait

    candidate_index=0
    while IFS= read -r candidate; do
        candidate_index=$((candidate_index + 1))
        if (( (candidate_index - 1) % shard_count != shard_index )); then
            continue
        fi
        local candidate_log="$candidate_dir/${candidate}.log"
        local candidate_done="$candidate_dir/${candidate}.done"
        local candidate_exit="$candidate_dir/${candidate}.exit"
        local code=0
        [[ -f "$candidate_log" ]] && cat "$candidate_log" >> "$temporary_log"
        if [[ -f "$candidate_exit" ]]; then
            IFS= read -r code < "$candidate_exit" || code=1
        elif [[ ! -f "$candidate_done" ]]; then
            code=1
        fi
        if [[ "$code" != "0" && "$failed" -eq 0 ]]; then
            failed=1
            failed_code="$code"
            failed_index="$candidate_index"
            failed_candidate="$candidate"
        fi
    done < <(mean_candidate_labels)

    if (( failed )); then
        printf 'FAILED,mean,%s,%s,%s,candidate=%s/%s,%s\n' \
            "$timeframe" "$failed_code" "$(date -u +%FT%TZ)" \
            "$failed_index" "$candidate_count" "$failed_candidate" \
            > "$output_dir/${profile}.status"
        return "$failed_code"
    fi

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

main() {
    setup_environment
    local plan
    while IFS= read -r plan; do
        if ! run_plan "$plan"; then
            exit 1
        fi
    done < <(tuning_plans)
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
