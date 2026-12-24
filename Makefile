.PHONY: check test web-build web-test run app app-clean start migration-rehearsal verify-fast verify-full runtime-smoke dependency-audit code-graph-refresh code-graph-test code-graph-validate code-graph-context-benchmark code-graph-usage-report target-size target-doctor target-prune target-purge

# One-command local app. Default reuses fresh artifacts: no cleanup, skips
# frontend build when web/dist is up to date, and uses CARGO_INCREMENTAL=0 so
# repeated runs do not grow storage or rebuild unchanged code.
#   make app              # reuse builds + run server (default)
#   make start            # alias of make app
#   make app-clean        # explicit prune + rebuild (needs disk/time)
#   make app APP_CLEAN=1  # same as app-clean
# Ctrl+C stops the server and frees APP_BIND (see scripts/run-app.sh).
APP_CLEAN ?= 0

check:
	rtk cargo fmt --all -- --check
	rtk cargo clippy --workspace --all-targets -- -D warnings

test:
	rtk cargo test --workspace

web-build:
	rtk npm --prefix web run build

web-test:
	rtk npm --prefix web test

run: app

app:
	APP_CLEAN=$(APP_CLEAN) rtk bash scripts/run-app.sh

app-clean:
	rtk bash scripts/run-app.sh --clean

start: app

migration-rehearsal:
	rtk bash scripts/migration-rehearsal.sh

verify-fast:
	rtk cargo fmt --all -- --check
	rtk cargo clippy --workspace --all-targets -- -A clippy::large-enum-variant -D warnings
	rtk cargo test --workspace -- --test-threads=1
	rtk bash scripts/tests/verification-gates.test.sh
	rtk npm --prefix web test
	rtk npm --prefix web run build
	rtk make code-graph-test
	rtk git diff --check

runtime-smoke:
	rtk bash scripts/verify-runtime.sh

verify-full: verify-fast migration-rehearsal
	rtk npm --prefix web run test:e2e
	rtk make runtime-smoke

dependency-audit:
	rtk bash scripts/dependency-audit.sh

code-graph-refresh:
	rtk python3 -m scripts.code_graph.cli refresh

code-graph-test:
	rtk python3 -m unittest discover -s scripts/tests/code_graph -p 'test_*.py' -v

code-graph-validate:
	rtk python3 -m scripts.code_graph.cli validate

code-graph-context-benchmark:
	rtk python3 -m scripts.code_graph.context_benchmark

code-graph-usage-report:
	rtk python3 -m scripts.code_graph.cli usage-report --json

target-size:
	rtk bash scripts/rust-target-cleanup.sh size

target-doctor:
	rtk bash scripts/rust-target-cleanup.sh doctor

target-prune:
	rtk bash scripts/rust-target-cleanup.sh prune-incremental

target-purge:
	rtk bash scripts/rust-target-cleanup.sh purge --yes
