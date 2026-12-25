#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$script_dir/run-low-timeframe-staged-tuning.sh"

walk_forward_action() {
    local previous_last_close="$1"
    local current_last_close="$2"
    local previous_dependency="$3"
    local current_dependency="$4"
    if [[ -z "$previous_last_close" || -z "$previous_dependency" || "$previous_dependency" != "$current_dependency" ]]; then
        echo FULL_RECALIBRATION
    elif (( current_last_close > previous_last_close )); then
        echo SELECTIVE_RECALIBRATION
    else
        echo SKIP
    fi
}

walk_forward_dependency_files() {
    local repo_root="$1"
    printf '%s\n' \
        "$repo_root/apps/server/src/tuning_dataset.rs" \
        "$repo_root/crates/market-service/src/session_policy.rs" \
        "$repo_root/config/commodity-session-overrides.json"
}

walk_forward_dependency_key() {
    local repo_root="$1"
    local dataset_line="$2"
    local payload extended_source_hash
    extended_source_hash="$({
        source_hash "$repo_root"
        while IFS= read -r dependency; do
            shasum -a 256 "$dependency"
        done < <(walk_forward_dependency_files "$repo_root")
    } | shasum -a 256 | awk '{print $1}')"
    payload="symbol=${GOLD_TUNING_SYMBOL:-XAUUSD}|policy=$(awk -F, '{print $9}' <<< "$dataset_line")|override=$(awk -F, '{print $10}' <<< "$dataset_line")|source=${extended_source_hash}|grid=low-tf-grid-v1|execution=ohlc-conservative-v1|maxBars=${GOLD_TUNING_MAX_BARS:-50000}|spread=${GOLD_TUNING_SPREAD_PRICE:-0.20}|reference=${GOLD_TUNING_CANDLE_REFERENCE:-BID}"
    artifact_key "$payload"
}

state_value() {
    local state_file="$1"
    local timeframe="$2"
    local column="$3"
    [[ -f "$state_file" ]] || return 0
    awk -F, -v timeframe="$timeframe" -v column="$column" '$1 == timeframe {print $column; exit}' "$state_file"
}

main() {
    local repo_root
    repo_root="$(cd "$script_dir/.." && pwd)"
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
        echo "refusing walk-forward while the app is listening on port 3000" >&2
        exit 1
    fi

    local staged_root="${GOLD_STAGED_TUNING_DIR:-test-results/low-timeframe-staged-tuning}"
    local walk_root="${GOLD_WALK_FORWARD_DIR:-test-results/low-timeframe-walk-forward}"
    local state_file="$walk_root/state.csv"
    local audit_log="$walk_root/current-dataset-audit.log"
    mkdir -p "$walk_root"

    nice -n 10 cargo test --release --lib -p gold-monitoring-server \
        print_session_clean_dataset_audit_from_database \
        -- --ignored --nocapture > "$audit_log.tmp" 2>&1
    mv "$audit_log.tmp" "$audit_log"

    local dependency_key=""
    local timeframe dataset_line current_last_close previous_last_close previous_dependency action
    local full_recalibration=0
    local changed_timeframes=()
    for timeframe in 1m 5m 15m; do
        dataset_line="$(awk -F, -v timeframe="$timeframe" '$1 == "DATASET" && $3 == timeframe {print; exit}' "$audit_log")"
        [[ -n "$dataset_line" ]] || { echo "missing dataset identity for $timeframe" >&2; exit 1; }
        [[ -n "$dependency_key" ]] || dependency_key="$(walk_forward_dependency_key "$repo_root" "$dataset_line")"
        current_last_close="$(awk -F, '{print $5}' <<< "$dataset_line")"
        previous_last_close="$(state_value "$state_file" "$timeframe" 2)"
        previous_dependency="$(state_value "$state_file" "$timeframe" 4)"
        action="$(walk_forward_action "$previous_last_close" "$current_last_close" "$previous_dependency" "$dependency_key")"
        printf 'WALK_FORWARD,%s,%s,previous=%s,current=%s\n' \
            "$timeframe" "$action" "${previous_last_close:-none}" "$current_last_close"
        if [[ "$action" == FULL_RECALIBRATION ]]; then
            full_recalibration=1
        elif [[ "$action" == SELECTIVE_RECALIBRATION ]]; then
            changed_timeframes+=("$timeframe")
        fi
    done

    if (( full_recalibration )); then
        GOLD_STAGED_TUNING_DIR="$staged_root" \
            GOLD_TUNING_DEPENDENCY_SALT="$dependency_key" \
            bash "$script_dir/run-low-timeframe-staged-tuning.sh"
    elif (( ${#changed_timeframes[@]} > 0 )); then
        GOLD_STAGED_TUNING_DIR="$staged_root" \
            GOLD_TUNING_TIMEFRAMES="${changed_timeframes[*]}" \
            GOLD_TUNING_DEPENDENCY_SALT="$dependency_key" \
            bash "$script_dir/run-low-timeframe-staged-tuning.sh"
    else
        echo "WALK_FORWARD,SKIP,no new tradable candles"
        return
    fi

    local temporary_state="$state_file.tmp"
    printf 'timeframe,lastClose,datasetHash,dependencyKey\n' > "$temporary_state"
    for timeframe in 1m 5m 15m; do
        dataset_line="$(awk -F, -v timeframe="$timeframe" '$1 == "DATASET" && $3 == timeframe {print; exit}' "$audit_log")"
        printf '%s,%s,%s,%s\n' \
            "$timeframe" \
            "$(awk -F, '{print $5}' <<< "$dataset_line")" \
            "$(awk -F, '{print $11}' <<< "$dataset_line")" \
            "$dependency_key" >> "$temporary_state"
    done
    mv "$temporary_state" "$state_file"
    echo "WALK_FORWARD,DONE,state=$state_file"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
