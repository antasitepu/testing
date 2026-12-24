#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
fixture_root="$(mktemp -d)"
trap 'rm -rf "$fixture_root"' EXIT

without_winner="$fixture_root/ict-1m-hash"
mkdir -p "$without_winner"
printf 'KEPT_BASELINE\n' > "$without_winner/decision.txt"
cat > "$without_winner/train.log" <<'EOF'
STAGED,TRAIN,1m,ICT,train-only,0,59,60,50,0.4,-1,-0.02,0.9,4,0
EOF

with_winner="$fixture_root/qm-5m-hash"
mkdir -p "$with_winner"
printf 'CHANGED\n' > "$with_winner/decision.txt"
printf 'candidate-winner\n' > "$with_winner/winner.txt"
cat > "$with_winner/train.log" <<'EOF'
STAGED,TRAIN,5m,QUASIMODO,candidate-winner,0,59,60,40,0.5,8,0.2,1.4,3,0
EOF

summary="$(bash "$repo_root/scripts/summarize-low-timeframe-staged-tuning.sh" "$fixture_root")"

without_winner_candidate="$(awk -F, '$1 == "ict" && $2 == "1m" {print $4}' <<< "$summary")"
if [[ -n "$without_winner_candidate" ]]; then
    echo "expected no candidate without winner.txt, got $without_winner_candidate" >&2
    exit 1
fi

with_winner_candidate="$(awk -F, '$1 == "qm" && $2 == "5m" {print $4}' <<< "$summary")"
if [[ "$with_winner_candidate" != "candidate-winner" ]]; then
    echo "expected winner candidate, got $with_winner_candidate" >&2
    exit 1
fi

echo "low-timeframe staged tuning summary tests passed"
