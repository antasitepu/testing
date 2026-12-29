#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
source "$repo_root/scripts/run-session-clean-tuning.sh"

fixture="$(mktemp -d)"
trap 'rm -rf "$fixture"' EXIT

bin_dir="$fixture/bin"
mkdir -p "$bin_dir"
cat > "$bin_dir/cargo" <<'EOF'
#!/usr/bin/env bash
printf 'RUN %s\n' "$GOLD_TUNING_CANDIDATE"
exit "${FAKE_CARGO_EXIT:-0}"
EOF
chmod +x "$bin_dir/cargo"
export PATH="$bin_dir:$PATH"

output_dir="$fixture/out-clean"
max_bars=123
mkdir -p "$output_dir"

mean_candidate_labels() {
    printf 'cand-a\ncand-b\ncand-c\n'
}

GOLD_TUNING_MEAN_WORKERS=1
[[ "$(mean_worker_count)" == "1" ]]
unset GOLD_TUNING_MEAN_WORKERS

run_mean_profile 15m
[[ -f "$output_dir/mean-15m.done" ]]
[[ "$(cat "$output_dir/mean-15m.log")" == $'RUN cand-a\nRUN cand-b\nRUN cand-c' ]]
grep -q '^DONE,mean,15m,' "$output_dir/mean-15m.status"

output_dir="$fixture/out-shard"
mkdir -p "$output_dir"
export GOLD_TUNING_SHARD_INDEX=1
export GOLD_TUNING_SHARD_COUNT=2
run_mean_profile 5m
unset GOLD_TUNING_SHARD_INDEX GOLD_TUNING_SHARD_COUNT
[[ -f "$output_dir/mean-5m.done" ]]
[[ "$(cat "$output_dir/mean-5m.log")" == "RUN cand-b" ]]

output_dir="$fixture/out-failed"
mkdir -p "$output_dir"
export FAKE_CARGO_EXIT=7
set +e
run_mean_profile 30m
code=$?
set -e
unset FAKE_CARGO_EXIT
[[ "$code" == "7" ]]
[[ ! -f "$output_dir/mean-30m.done" ]]
grep -q '^FAILED,mean,30m,7,' "$output_dir/mean-30m.status"

echo "session clean tuning parallel shell tests passed"
