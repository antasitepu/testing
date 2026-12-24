#!/usr/bin/env bash
# Downloads a backtest run's encrypted results, decrypts them on this machine and
# records the run in the experiment ledger. Decrypted logs stay out of git.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
REPO="${PUBLIC_REPO:-antasitepu/testing}"
KEY="${GOLD_RESULTS_AGE_KEY:-$HOME/.config/gold-monitoring/results-age-key.txt}"
LEDGER="$ROOT/research/ledger.jsonl"

run_id="${1:-}"
if [[ ! "$run_id" =~ ^[0-9]+$ ]]; then
    echo "usage: $0 <run-id>" >&2
    exit 2
fi
for command in gh age tar jq shasum; do
    command -v "$command" >/dev/null 2>&1 || {
        echo "missing required command: $command" >&2
        exit 1
    }
done
[[ -f "$KEY" ]] || {
    echo "missing age key: $KEY" >&2
    exit 1
}

out="$ROOT/research/runs/$run_id"
if [[ -e "$out" ]]; then
    echo "already fetched: $out" >&2
    exit 1
fi
mkdir -p "$out"
gh run download "$run_id" --repo "$REPO" --dir "$out/encrypted"
shopt -s nullglob
archives=("$out"/encrypted/*/*.tar.age)
if ((${#archives[@]} == 0)); then
    echo "run $run_id has no encrypted results" >&2
    exit 1
fi
for archive in "${archives[@]}"; do
    age --decrypt --identity "$KEY" "$archive" | tar -x -C "$out"
done
rm -rf "$out/encrypted"
gzip -9 "$out"/baseline-*.log

# Results now live here, so free the GitHub artifact storage.
for artifact in $(gh api "repos/$REPO/actions/runs/$run_id/artifacts" --jq '.artifacts[].id'); do
    gh api -X DELETE "repos/$REPO/actions/artifacts/$artifact" >/dev/null
done

conclusion="$(gh run view "$run_id" --repo "$REPO" --json conclusion --jq .conclusion)"
logs="$(cd "$out" && shasum -a 256 baseline-*.log.gz | jq -R 'split("  ") | {sha256: .[0], name: .[1]}' | jq -s .)"
info="$(jq -s . "$out"/run-info-*.json)"
mkdir -p "$(dirname "$LEDGER")"
jq -cn --arg at "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" --arg run "$run_id" --arg conclusion "$conclusion" \
    --argjson logs "$logs" --argjson info "$info" \
    '{event: "run", at: $at, runId: $run, conclusion: $conclusion, runInfo: $info, logs: $logs}' >>"$LEDGER"
echo "decrypted run $run_id ($conclusion) into $out"
