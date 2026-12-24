#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
source "$repo_root/scripts/run-low-timeframe-staged-tuning.sh"

first="$(artifact_key 'dataset=a|plan=ICT|timeframe=1m|code=v1')"
second="$(artifact_key 'dataset=a|plan=ICT|timeframe=1m|code=v1')"
changed="$(artifact_key 'dataset=b|plan=ICT|timeframe=1m|code=v1')"
[[ "$first" == "$second" ]]
[[ "$first" != "$changed" ]]

unset GOLD_TUNING_DEPENDENCY_SALT || true
if [[ "$(artifact_payload_with_salt 'dataset=a')" != "dataset=a" ]]; then
    echo "empty dependency salt changed artifact payload" >&2
    exit 1
fi
GOLD_TUNING_DEPENDENCY_SALT="dependency-v2"
if [[ "$(artifact_payload_with_salt 'dataset=a')" != "dataset=a|dependencySalt=dependency-v2" ]]; then
    echo "dependency salt missing from artifact payload" >&2
    exit 1
fi
unset GOLD_TUNING_DEPENDENCY_SALT

fixture="$(mktemp)"
trap 'rm -f "$fixture"' EXIT
cat > "$fixture" <<'EOF'
STAGED,TRAIN,1m,ICT,candidate-low-sample,0,59,60,29,0.8,20,0.69,3,2,0
STAGED,TRAIN,1m,ICT,candidate-negative,0,59,60,50,0.4,-1,-0.02,0.9,4,0
STAGED,TRAIN,1m,ICT,candidate-second,0,59,60,40,0.5,8,0.2,1.4,3,0
STAGED,TRAIN,1m,ICT,candidate-first,0,59,60,45,0.5,10,0.22,1.5,4,0
EOF

[[ "$(shortlist_from_log "$fixture")" == "candidate-first,candidate-second" ]]
[[ "$(train_classification "$fixture")" == "SHORTLIST" ]]

cat > "$fixture" <<'EOF'
STAGED,TRAIN,1m,ICT,candidate-low-sample,0,59,60,29,0.8,20,0.69,3,2,0
EOF
[[ "$(train_classification "$fixture")" == "INSUFFICIENT_SAMPLE" ]]

cat > "$fixture" <<'EOF'
STAGED,TRAIN,1m,ICT,candidate-negative,0,59,60,50,0.4,-1,-0.02,0.9,4,0
EOF
[[ "$(train_classification "$fixture")" == "KEPT_BASELINE" ]]

cat > "$fixture" <<'EOF'
STAGED,TEST,1m,ICT,winner,0,59,60,40,0.5,8,0.2,1.4,3,0
EOF
[[ "$(metrics_json "$fixture" TEST winner)" == '{"totalTrades":40,"winRate":"0.5","netR":"8","expectancyR":"0.2","profitFactor":"1.4","maxDrawdownR":"3"}' ]]

GOLD_TUNING_PLANS="ict qm"
if [[ "$(tuning_plans | paste -sd, -)" != "ict,qm" ]]; then
    echo "plan filter mismatch" >&2
    exit 1
fi
GOLD_TUNING_TIMEFRAMES="1m 15m"
if [[ "$(tuning_timeframes | paste -sd, -)" != "1m,15m" ]]; then
    echo "timeframe filter mismatch" >&2
    exit 1
fi

echo "low-timeframe staged tuning shell tests passed"
