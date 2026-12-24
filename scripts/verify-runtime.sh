#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fixture_part_a="9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60d"
fixture_part_b="75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"

usage() {
    cat <<'EOF'
Usage: scripts/verify-runtime.sh

Starts an isolated PostgreSQL database, a local Exness fixture, and the server
on an unused loopback port. Verifies health, API, and SSE contracts across two
clean server starts, then removes only resources created by this script.

Required environment:
  TEST_DATABASE_URL  PostgreSQL URL used only to derive connection credentials.
EOF
}

if [[ "${1:-}" == "--help" ]]; then
    usage
    exit 0
fi
if [[ $# -ne 0 ]]; then
    usage >&2
    exit 2
fi

: "${TEST_DATABASE_URL:?TEST_DATABASE_URL must point to a non-production PostgreSQL database}"
for command in ruby psql createdb dropdb curl rtk; do
    command -v "$command" >/dev/null 2>&1 || {
        echo "missing required command: $command" >&2
        exit 1
    }
done

source_database="$(ruby -ruri -e '
  uri = URI(ARGV.fetch(0))
  abort "TEST_DATABASE_URL must use postgres or postgresql" unless %w[postgres postgresql].include?(uri.scheme)
  name = uri.path.to_s.sub(%r{\A/}, "")
  abort "TEST_DATABASE_URL must include a database name" if name.empty?
  puts name
' "$TEST_DATABASE_URL")"
case "$(printf '%s' "$source_database" | tr '[:upper:]' '[:lower:]')" in
    gold-monitoring|gold_monitoring|postgres|template0|template1)
        echo "refusing unsafe TEST_DATABASE_URL database: $source_database" >&2
        exit 1
        ;;
esac

database_url_for() {
    ruby -ruri -e 'uri = URI(ARGV.fetch(0)); uri.path = "/#{ARGV.fetch(1)}"; puts uri' \
        "$TEST_DATABASE_URL" "$1"
}

unused_port() {
    ruby -rsocket -e 'server = TCPServer.new("127.0.0.1", 0); puts server.addr[1]; server.close'
}

temporary_directory="$(mktemp -d "${TMPDIR:-/tmp}/gold-monitoring-runtime.XXXXXX")"
database_name="gold_monitoring_runtime_$(date +%s)_$$"
database_url="$(database_url_for "$database_name")"
admin_url="$(database_url_for postgres)"
fixture_pid=""
server_pid=""
server_log="$temporary_directory/server.log"

cleanup() {
    local status=$?
    trap - EXIT INT TERM
    if [[ -n "$server_pid" ]] && kill -0 "$server_pid" 2>/dev/null; then
        kill -INT "$server_pid" 2>/dev/null || true
        wait "$server_pid" 2>/dev/null || true
    fi
    if [[ -n "$fixture_pid" ]] && kill -0 "$fixture_pid" 2>/dev/null; then
        kill -TERM "$fixture_pid" 2>/dev/null || true
        wait "$fixture_pid" 2>/dev/null || true
    fi
    dropdb --if-exists --force --maintenance-db="$admin_url" "$database_name" >/dev/null 2>&1 || true
    rm -rf "$temporary_directory"
    exit "$status"
}
trap cleanup EXIT INT TERM

wait_for_http() {
    local url="$1"
    local attempts="${2:-300}"
    while (( attempts > 0 )); do
        if [[ -n "$server_pid" ]] && ! kill -0 "$server_pid" 2>/dev/null; then
            echo "server exited before $url became available" >&2
            tail -100 "$server_log" >&2 || true
            exit 1
        fi
        if curl --fail --silent --show-error --max-time 1 "$url" >/dev/null 2>&1; then
            return
        fi
        attempts=$((attempts - 1))
        sleep 0.2
    done
    echo "timed out waiting for $url" >&2
    tail -100 "$server_log" >&2 || true
    exit 1
}

wait_for_ready() {
    local base_url="$1"
    local attempts=600
    while (( attempts > 0 )); do
        if [[ "$(curl --silent --output "$temporary_directory/ready.json" --write-out '%{http_code}' --max-time 1 "$base_url/health/ready" || true)" == "200" ]] && \
           ruby -rjson -e 'abort unless JSON.parse(File.read(ARGV.fetch(0))).fetch("phase") == "READY"' "$temporary_directory/ready.json"; then
            return
        fi
        attempts=$((attempts - 1))
        sleep 0.2
    done
    echo "runtime did not reach READY" >&2
    cat "$temporary_directory/ready.json" >&2 || true
    psql "$database_url" -X -v ON_ERROR_STOP=1 -c \
        "SELECT interval, status, COUNT(*) AS rows, MIN(close_time) AS oldest, MAX(close_time) AS latest \
         FROM analysis_work_items GROUP BY interval, status ORDER BY interval, status" >&2 || true
    psql "$database_url" -X -v ON_ERROR_STOP=1 -c \
        "SELECT ap.interval, COUNT(*) AS profiles, COUNT(prs.last_evaluated_close_time) AS evaluated, \
                MIN(prs.last_evaluated_close_time) AS oldest_evaluation, \
                MAX(prs.last_evaluated_close_time) AS latest_evaluation \
         FROM analysis_profiles ap \
         JOIN analysis_runtime_state ars ON ars.active_release_id = ap.release_id AND ars.symbol = ap.symbol \
         LEFT JOIN plan_runtime_states prs ON prs.symbol = ap.symbol AND prs.plan = ap.plan \
              AND prs.interval = ap.interval AND prs.release_id = ap.release_id \
         GROUP BY ap.interval ORDER BY ap.interval" >&2 || true
    psql "$database_url" -X -v ON_ERROR_STOP=1 -c \
        "SELECT interval, close_time, attempt_count, last_error \
         FROM analysis_work_items WHERE status = 'FAILED' ORDER BY close_time DESC LIMIT 20" >&2 || true
    tail -100 "$server_log" >&2 || true
    exit 1
}

stop_server() {
    local attempts=100
    local wait_status=0
    [[ -n "$server_pid" ]] || return
    if kill -0 "$server_pid" 2>/dev/null; then
        kill -INT "$server_pid"
        while kill -0 "$server_pid" 2>/dev/null && (( attempts > 0 )); do
            attempts=$((attempts - 1))
            sleep 0.1
        done
        if kill -0 "$server_pid" 2>/dev/null; then
            echo "server $server_pid did not stop cleanly after SIGINT" >&2
            exit 1
        fi
        set +e
        wait "$server_pid" 2>/dev/null
        wait_status=$?
        set -e
        if [[ "$wait_status" -ne 0 ]]; then
            echo "server $server_pid exited with status $wait_status after SIGINT" >&2
            exit 1
        fi
    fi
    server_pid=""
}

rest_port="$(unused_port)"
ruby "$ROOT/scripts/runtime-exness-fixture.rb" "$rest_port" \
    >"$temporary_directory/fixture.log" 2>&1 &
fixture_pid=$!
fixture_url="http://127.0.0.1:$rest_port/"
wait_for_http "${fixture_url}v1/trading/access-point?account_id=123456" 100

createdb --maintenance-db="$admin_url" "$database_name"
DATABASE_URL="$database_url" rtk cargo build -p gold-monitoring-server \
    --bin gold-monitoring-server --example migrate_from_source
"$ROOT/target/debug/examples/migrate_from_source" \
    --database-url "$database_url" --source "$ROOT/migrations"

fixture_time="$(ruby -e 'puts (Time.now.to_f * 1000).to_i')"
onboard_time=$((fixture_time - (201 * 86400000)))
psql "$database_url" -X -v ON_ERROR_STOP=1 \
    -v fixture_time="$fixture_time" -v onboard_time="$onboard_time" <<'SQL'
INSERT INTO markets (symbol, enabled, status, price_tick, onboard_time, session_market)
VALUES ('XAUUSD', TRUE, 'TRADING', 0.001, :'onboard_time'::bigint, 'COMMODITY');

WITH timeframes(interval, step_ms) AS (
    VALUES
        ('1m', 60000::bigint), ('5m', 300000::bigint),
        ('15m', 900000::bigint), ('30m', 1800000::bigint),
        ('1h', 3600000::bigint), ('4h', 14400000::bigint),
        ('1d', 86400000::bigint)
), seeded AS (
    SELECT interval, step_ms,
           ((:'fixture_time'::bigint / step_ms) * step_ms) - (bar_offset * step_ms) AS open_time,
           bar_offset
    FROM timeframes CROSS JOIN generate_series(2, 201) AS bar_offset
)
INSERT INTO candles (symbol, interval, open_time, close_time, open, high, low, close)
SELECT 'XAUUSD', interval, open_time, open_time + step_ms - 1,
       4000 + (bar_offset % 37) * 0.25,
       4000.30 + (bar_offset % 37) * 0.25,
       3999.80 + (bar_offset % 37) * 0.25,
       4000.10 + (bar_offset % 37) * 0.25
FROM seeded;

INSERT INTO sync_states (
    symbol, interval, oldest_synced_time, latest_synced_time,
    full_history_complete, recent_sync_status, backfill_status
)
SELECT 'XAUUSD', interval, MIN(open_time), MAX(open_time), TRUE, 'complete', 'complete'
FROM candles WHERE symbol = 'XAUUSD' GROUP BY interval;
SQL

start_server() {
    local app_port
    app_port="$(unused_port)"
    : >"$server_log"
    DATABASE_URL="$database_url" \
    APP_BIND="127.0.0.1:$app_port" \
    EXN_API_KEY="exnsk-runtime-test" \
    EXN_PRIVATE_KEY="${fixture_part_a}${fixture_part_b}" \
    EXN_ACCOUNT_ID="123456" \
    EXN_DISCOVERY_BASE_URL="$fixture_url" \
    STATIC_DIR="$ROOT/web/dist" \
    MARKET_SESSION_OVERRIDES_PATH="$ROOT/config/commodity-session-overrides.json" \
    RUST_LOG="warn" \
    "$ROOT/target/debug/gold-monitoring-server" >"$server_log" 2>&1 &
    server_pid=$!
    base_url="http://127.0.0.1:$app_port"
    wait_for_http "$base_url/health/live"
}

start_server
wait_for_ready "$base_url"

curl --fail --silent --show-error "$base_url/api/v1/markets" >"$temporary_directory/markets.json"
ruby -rjson -e '
  rows = JSON.parse(File.read(ARGV.fetch(0)))
  abort "market fixture mismatch" unless rows.length == 1 && rows[0]["symbol"] == "XAUUSD"
' "$temporary_directory/markets.json"

curl --fail --silent --show-error "$base_url/api/v1/sync-status?symbol=XAUUSD" >"$temporary_directory/sync.json"
ruby -rjson -e '
  rows = JSON.parse(File.read(ARGV.fetch(0)))
  abort "expected seven sync rows" unless rows.length == 7
  abort "recent sync incomplete" unless rows.all? { |row| row["recentSyncStatus"] == "complete" }
' "$temporary_directory/sync.json"

set +e
curl --silent --no-buffer --max-time 8 \
    "$base_url/api/v1/market-stream?symbol=XAUUSD&interval=1m" \
    >"$temporary_directory/market.sse"
market_curl_status=$?
set -e
if [[ "$market_curl_status" -ne 0 && "$market_curl_status" -ne 28 ]]; then
    echo "market SSE request failed with status $market_curl_status" >&2
    exit 1
fi
grep -q '^event: snapshot' "$temporary_directory/market.sse"
grep -q '^event: forming' "$temporary_directory/market.sse"

set +e
curl --silent --no-buffer --max-time 2 \
    --dump-header "$temporary_directory/monitoring.headers" \
    "$base_url/api/v1/monitoring-stream?after=0" \
    >"$temporary_directory/monitoring.sse"
monitoring_curl_status=$?
set -e
if [[ "$monitoring_curl_status" -ne 0 && "$monitoring_curl_status" -ne 28 ]]; then
    echo "monitoring SSE request failed with status $monitoring_curl_status" >&2
    exit 1
fi
grep -Eiq '^content-type: text/event-stream' "$temporary_directory/monitoring.headers"

stop_server
psql "$database_url" -X -A -t -v ON_ERROR_STOP=1 \
    -c "SELECT version, encode(checksum, 'hex'), success FROM _sqlx_migrations ORDER BY version" \
    >"$temporary_directory/migrations-first.txt"
expected_migrations="$(find "$ROOT/migrations" -maxdepth 1 -name '*.sql' | wc -l | tr -d ' ')"
if [[ "$(psql "$database_url" -X -A -t -v ON_ERROR_STOP=1 -c 'SELECT COUNT(*) FROM _sqlx_migrations')" != "$expected_migrations" ]]; then
    echo "runtime smoke expected exactly $expected_migrations SQLx migrations" >&2
    exit 1
fi

start_server
wait_for_ready "$base_url"
psql "$database_url" -X -A -t -v ON_ERROR_STOP=1 \
    -c "SELECT version, encode(checksum, 'hex'), success FROM _sqlx_migrations ORDER BY version" \
    >"$temporary_directory/migrations-second.txt"
diff -u "$temporary_directory/migrations-first.txt" "$temporary_directory/migrations-second.txt"
stop_server

echo "runtime smoke passed: health, API, market/monitoring SSE, clean shutdown, and stable second startup"
