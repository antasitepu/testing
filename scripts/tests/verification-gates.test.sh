#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
temporary_directory="$(mktemp -d "${TMPDIR:-/tmp}/gold-monitoring-verification-test.XXXXXX")"
trap 'rm -rf "$temporary_directory"' EXIT
mkdir -p "$temporary_directory/bin" "$temporary_directory/report"

cat >"$temporary_directory/bin/cargo" <<'EOF'
#!/usr/bin/env bash
[[ "$*" == "audit --version" ]]
EOF

cat >"$temporary_directory/bin/rtk" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$AUDIT_CALL_LOG"
if [[ "$*" == "cargo audit" ]]; then
    exit 7
fi
exit 0
EOF
chmod +x "$temporary_directory/bin/cargo" "$temporary_directory/bin/rtk"

set +e
PATH="$temporary_directory/bin:$PATH" \
AUDIT_CALL_LOG="$temporary_directory/calls.log" \
REPORT_DIRECTORY="$temporary_directory/report" \
bash "$ROOT/scripts/dependency-audit.sh" >/dev/null 2>&1
status=$?
set -e

[[ "$status" -ne 0 ]]
grep -qx 'cargo audit' "$temporary_directory/calls.log"
grep -qx 'npm --prefix web audit --omit=dev' "$temporary_directory/calls.log"
grep -q '== cargo audit ==' "$temporary_directory/report/dependency-audit.txt"
grep -q '== npm audit --omit=dev ==' "$temporary_directory/report/dependency-audit.txt"

bash "$ROOT/scripts/verify-runtime.sh" --help >/dev/null
rtk make -C "$ROOT" -n verify-fast >/dev/null
rtk make -C "$ROOT" -n verify-full >/dev/null
rtk make -C "$ROOT" -n runtime-smoke >/dev/null
rtk make -C "$ROOT" -n dependency-audit >/dev/null
rtk make -C "$ROOT" -n code-graph-refresh >/dev/null
rtk make -C "$ROOT" -n code-graph-test >/dev/null
rtk make -C "$ROOT" -n code-graph-validate >/dev/null
rtk make -C "$ROOT" -n code-graph-usage-report >/dev/null

echo "verification gate shell contracts passed"
