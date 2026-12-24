#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fixture_part_a="9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60d"
fixture_part_b="75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
: "${TEST_DATABASE_URL:?TEST_DATABASE_URL must point to a non-production PostgreSQL database}"

for command in ruby psql createdb dropdb curl rtk; do
    command -v "$command" >/dev/null 2>&1 || {
        echo "missing required command: $command" >&2
        exit 1
    }
done

source_database="$(
    ruby -ruri -e '
      uri = URI(ARGV.fetch(0))
      abort "TEST_DATABASE_URL must use postgres or postgresql" unless %w[postgres postgresql].include?(uri.scheme)
      name = uri.path.to_s.sub(%r{\A/}, "")
      abort "TEST_DATABASE_URL must include a database name" if name.empty?
      puts name
    ' "$TEST_DATABASE_URL"
)"

source_database_lower="$(printf '%s' "$source_database" | tr '[:upper:]' '[:lower:]')"
case "$source_database_lower" in
    gold-monitoring|gold_monitoring|postgres|template0|template1)
        echo "refusing unsafe TEST_DATABASE_URL database: $source_database" >&2
        exit 1
        ;;
esac

database_url_for() {
    ruby -ruri -e '
      uri = URI(ARGV.fetch(0))
      uri.path = "/#{ARGV.fetch(1)}"
      puts uri
    ' "$TEST_DATABASE_URL" "$1"
}

admin_url="$(database_url_for postgres)"
suffix="$(date +%s)_$$"
rehearsal_database="gold_monitoring_rehearsal_${suffix}"
fresh_database="gold_monitoring_fresh_${suffix}"
rehearsal_url="$(database_url_for "$rehearsal_database")"
fresh_url="$(database_url_for "$fresh_database")"
temporary_directory="$(mktemp -d "${TMPDIR:-/tmp}/gold-monitoring-migration.XXXXXX")"
subset_directory="$temporary_directory/migrations-1-10"
mock_log="$temporary_directory/exness-fixture.log"
server_log="$temporary_directory/server.log"
mock_pid=""
server_pid=""

cleanup() {
    local status=$?
    trap - EXIT INT TERM
    if [[ -n "$server_pid" ]] && kill -0 "$server_pid" 2>/dev/null; then
        kill -INT "$server_pid" 2>/dev/null || true
        wait "$server_pid" 2>/dev/null || true
    fi
    if [[ -n "$mock_pid" ]] && kill -0 "$mock_pid" 2>/dev/null; then
        kill "$mock_pid" 2>/dev/null || true
        wait "$mock_pid" 2>/dev/null || true
    fi
    dropdb --if-exists --force --maintenance-db="$admin_url" "$fresh_database" >/dev/null 2>&1 || true
    dropdb --if-exists --force --maintenance-db="$admin_url" "$rehearsal_database" >/dev/null 2>&1 || true
    rm -rf "$temporary_directory"
    exit "$status"
}
trap cleanup EXIT INT TERM

assert_equal() {
    local expected="$1"
    local actual="$2"
    local label="$3"
    if [[ "$actual" != "$expected" ]]; then
        echo "$label: expected '$expected', got '$actual'" >&2
        exit 1
    fi
}

query_scalar() {
    local database_url="$1"
    local sql="$2"
    psql "$database_url" -X -A -t -v ON_ERROR_STOP=1 -c "$sql"
}

wait_for_http() {
    local url="$1"
    local pid="$2"
    local attempts=100
    while (( attempts > 0 )); do
        if ! kill -0 "$pid" 2>/dev/null; then
            echo "process $pid exited before $url became ready" >&2
            tail -80 "$server_log" >&2 || true
            exit 1
        fi
        if curl --fail --silent --show-error "$url" >/dev/null 2>&1; then
            return
        fi
        attempts=$((attempts - 1))
        sleep 0.1
    done
    echo "timed out waiting for $url" >&2
    tail -80 "$server_log" >&2 || true
    exit 1
}

stop_server() {
    if [[ -n "$server_pid" ]] && kill -0 "$server_pid" 2>/dev/null; then
        kill -INT "$server_pid"
        wait "$server_pid"
    fi
    server_pid=""
}

unused_port() {
    ruby -rsocket -e 'server = TCPServer.new("127.0.0.1", 0); puts server.addr[1]; server.close'
}

mkdir -p "$subset_directory"
for migration in "$ROOT"/migrations/*.sql; do
    version="${migration##*/}"
    version="${version%%_*}"
    if (( 10#$version <= 10 )); then
        cp "$migration" "$subset_directory/"
    fi
done

mock_port="$(unused_port)"
ruby "$ROOT/scripts/runtime-exness-fixture.rb" "$mock_port" >"$mock_log" 2>&1 &
mock_pid=$!
mock_url="http://127.0.0.1:$mock_port/"

createdb --maintenance-db="$admin_url" "$rehearsal_database"
createdb --maintenance-db="$admin_url" "$fresh_database"

DATABASE_URL="$rehearsal_url" rtk cargo build -p gold-monitoring-server \
    --example migrate_from_source \
    --example deployment_rollover

"$ROOT/target/debug/examples/migrate_from_source" \
    --database-url "$rehearsal_url" \
    --source "$subset_directory"
psql "$rehearsal_url" -X -v ON_ERROR_STOP=1 \
    -f "$ROOT/scripts/fixtures/migration-rehearsal-seed.sql"

dry_report="$temporary_directory/rollover-dry.json"
DATABASE_URL="$rehearsal_url" \
EXN_API_KEY="exnsk-rehearsal" \
EXN_PRIVATE_KEY="${fixture_part_a}${fixture_part_b}" \
EXN_ACCOUNT_ID="123456" \
EXN_DISCOVERY_BASE_URL="$mock_url" \
"$ROOT/target/debug/examples/deployment_rollover" \
    --symbol XAUUSD >"$dry_report"
ruby -rjson -e '
  report = JSON.parse(File.read(ARGV.fetch(0)))
  abort "dry-run unexpectedly applied changes" unless report.fetch("applied") == false
  %w[syncedM1Candles naturallyClosed rolledOver].each do |key|
    abort "dry-run changed #{key}" unless report.fetch(key) == 0
  end
  abort "dry-run changed open count" unless report.fetch("initialOpen") == 1 && report.fetch("remainingOpen") == 1
' "$dry_report"
assert_equal "1" "$(query_scalar "$rehearsal_url" "SELECT COUNT(*) FROM virtual_trades WHERE trade_state = 'OPEN'")" "dry-run open trades"
assert_equal "0" "$(query_scalar "$rehearsal_url" "SELECT COUNT(*) FROM trade_management_directives")" "dry-run directives"
assert_equal "0" "$(query_scalar "$rehearsal_url" "SELECT COUNT(*) FROM virtual_trade_events")" "dry-run events"
assert_equal "0" "$(query_scalar "$rehearsal_url" "SELECT COUNT(*) FROM plan_feedback")" "dry-run feedback"
assert_equal "0" "$(query_scalar "$rehearsal_url" "SELECT COUNT(*) FROM monitoring_events")" "dry-run monitoring"

apply_report="$temporary_directory/rollover-apply.json"
DATABASE_URL="$rehearsal_url" \
EXN_API_KEY="exnsk-rehearsal" \
EXN_PRIVATE_KEY="${fixture_part_a}${fixture_part_b}" \
EXN_ACCOUNT_ID="123456" \
EXN_DISCOVERY_BASE_URL="$mock_url" \
"$ROOT/target/debug/examples/deployment_rollover" \
    --symbol XAUUSD --apply >"$apply_report"
ruby -rjson -e '
  report = JSON.parse(File.read(ARGV.fetch(0)))
  abort "rollover was not applied" unless report.fetch("applied") == true
  abort "rollover did not close the seeded trade" unless report.fetch("initialOpen") == 1 && report.fetch("rolledOver") == 1
  abort "rollover left an open trade" unless report.fetch("remainingOpen") == 0
' "$apply_report"

assert_equal "0" "$(query_scalar "$rehearsal_url" "SELECT COUNT(*) FROM virtual_trades WHERE trade_state = 'OPEN'")" "applied open trades"
assert_equal "1" "$(query_scalar "$rehearsal_url" "SELECT COUNT(*) FROM trade_management_directives WHERE kind = 'SUGGEST_CLOSE' AND consumed_at IS NOT NULL AND payload->>'reason' = 'DEPLOYMENT_VERSION_ROLLOVER'")" "rollover directive"
assert_equal "1" "$(query_scalar "$rehearsal_url" "SELECT COUNT(*) FROM virtual_trade_events WHERE event_type = 'CLOSED' AND payload->>'reason' = 'DEPLOYMENT_VERSION_ROLLOVER'")" "rollover trade event"
assert_equal "1" "$(query_scalar "$rehearsal_url" "SELECT COUNT(*) FROM plan_feedback WHERE feedback_type = 'TRADE_CLOSED' AND payload->>'reason' = 'DEPLOYMENT_VERSION_ROLLOVER'")" "rollover feedback"
assert_equal "1" "$(query_scalar "$rehearsal_url" "SELECT COUNT(*) FROM monitoring_events WHERE event_type = 'VIRTUAL_TRADE_CLOSED' AND payload->>'managementAction' = 'SUGGEST_CLOSE'")" "rollover monitoring event"
assert_equal "42" "$(query_scalar "$rehearsal_url" "SELECT last_processed_agg_trade_id FROM market_event_cursors WHERE symbol = 'XAUUSD'")" "preserved market cursor"

"$ROOT/target/debug/examples/migrate_from_source" \
    --database-url "$rehearsal_url" \
    --source "$ROOT/migrations"
"$ROOT/target/debug/examples/migrate_from_source" \
    --database-url "$fresh_url" \
    --source "$ROOT/migrations"

expected_migration_versions="$(
    find "$ROOT/migrations" -maxdepth 1 -name '*.sql' -exec basename {} \; |
        sed -E 's/^0*([0-9]+)_.*/\1/' | sort -n | paste -sd, -
)"
expected_migration_count="$(printf '%s' "$expected_migration_versions" | tr ',' '\n' | grep -c .)"
assert_equal "$expected_migration_count" "$(query_scalar "$rehearsal_url" "SELECT COUNT(*) FROM _sqlx_migrations")" "migration count"
assert_equal "$expected_migration_versions" "$(query_scalar "$rehearsal_url" "SELECT string_agg(version::text, ',' ORDER BY version) FROM _sqlx_migrations")" "migration versions"
assert_equal "t" "$(query_scalar "$rehearsal_url" "SELECT bool_and(success) FROM _sqlx_migrations")" "migration success flags"

psql "$rehearsal_url" -X -A -t -v ON_ERROR_STOP=1 \
    -c "SELECT version, encode(checksum, 'hex'), success FROM _sqlx_migrations ORDER BY version" \
    >"$temporary_directory/rehearsal-checksums.txt"
psql "$fresh_url" -X -A -t -v ON_ERROR_STOP=1 \
    -c "SELECT version, encode(checksum, 'hex'), success FROM _sqlx_migrations ORDER BY version" \
    >"$temporary_directory/fresh-checksums.txt"
diff -u "$temporary_directory/fresh-checksums.txt" "$temporary_directory/rehearsal-checksums.txt"

DATABASE_URL="$rehearsal_url" rtk cargo build -p gold-monitoring-server
for restart in 1 2; do
    app_port="$(unused_port)"
    DATABASE_URL="$rehearsal_url" \
    APP_BIND="127.0.0.1:$app_port" \
    EXN_API_KEY="exnsk-rehearsal" \
    EXN_PRIVATE_KEY="${fixture_part_a}${fixture_part_b}" \
    EXN_ACCOUNT_ID="123456" \
    EXN_DISCOVERY_BASE_URL="$mock_url" \
    STATIC_DIR="$ROOT/web/dist" \
    MARKET_SESSION_OVERRIDES_PATH="$ROOT/config/commodity-session-overrides.json" \
    "$ROOT/target/debug/gold-monitoring-server" >"$server_log" 2>&1 &
    server_pid=$!
    wait_for_http "http://127.0.0.1:$app_port/health/live" "$server_pid"
    stop_server
    echo "restart $restart passed"
done

echo "migration rehearsal passed for schema 10 -> $expected_migration_count and two restarts"
