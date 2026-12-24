#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
source "$repo_root/scripts/run-low-timeframe-walk-forward.sh"

[[ "$(walk_forward_action 200 200 dependency-a dependency-a)" == "SKIP" ]]
[[ "$(walk_forward_action 200 199 dependency-a dependency-a)" == "SKIP" ]]
[[ "$(walk_forward_action 200 201 dependency-a dependency-a)" == "SELECTIVE_RECALIBRATION" ]]
[[ "$(walk_forward_action 200 200 dependency-a dependency-b)" == "FULL_RECALIBRATION" ]]
[[ "$(walk_forward_action '' 200 '' dependency-a)" == "FULL_RECALIBRATION" ]]

dependencies="$(walk_forward_dependency_files "$repo_root")"
for required in \
    "$repo_root/apps/server/src/tuning_dataset.rs" \
    "$repo_root/crates/market-service/src/session_policy.rs" \
    "$repo_root/config/commodity-session-overrides.json"; do
    if ! grep -Fqx "$required" <<< "$dependencies"; then
        echo "missing walk-forward dependency: $required" >&2
        exit 1
    fi
done

echo "low-timeframe walk-forward shell tests passed"
