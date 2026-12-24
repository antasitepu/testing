#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPORT_DIRECTORY="${REPORT_DIRECTORY:-$ROOT/test-results}"
REPORT="$REPORT_DIRECTORY/dependency-audit.txt"
mkdir -p "$REPORT_DIRECTORY"
: >"$REPORT"
audit_status=0

if cargo audit --version >/dev/null 2>&1; then
    set +e
    {
        echo "== cargo audit =="
        cd "$ROOT"
        rtk cargo audit
    } 2>&1 | tee -a "$REPORT"
    cargo_status=${PIPESTATUS[0]}
    set -e
    if [[ "$cargo_status" -ne 0 ]]; then
        audit_status=$cargo_status
    fi
else
    echo "cargo audit: SKIPPED (cargo-audit is not installed)" | tee -a "$REPORT"
fi

set +e
{
    echo
    echo "== npm audit --omit=dev =="
    cd "$ROOT"
    rtk npm --prefix web audit --omit=dev
} 2>&1 | tee -a "$REPORT"
npm_status=${PIPESTATUS[0]}
set -e
if [[ "$npm_status" -ne 0 && "$audit_status" -eq 0 ]]; then
    audit_status=$npm_status
fi

echo "dependency audit report: $REPORT"
exit "$audit_status"
