#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="$ROOT_DIR/scripts/rust-target-cleanup.sh"
TMP_DIR="$(mktemp -d)"

cleanup() {
    rm -rf "$TMP_DIR"
}
trap cleanup EXIT

fail() {
    echo "FAIL: $*" >&2
    exit 1
}

assert_exists() {
    [[ -e "$1" ]] || fail "expected path to exist: $1"
}

assert_missing() {
    [[ ! -e "$1" ]] || fail "expected path to be removed: $1"
}

TARGET_DIR="$TMP_DIR/target"
mkdir -p "$TARGET_DIR/debug/incremental/stale" "$TARGET_DIR/debug/deps"
printf 'stale\n' > "$TARGET_DIR/debug/incremental/stale/cache.bin"
printf 'keep\n' > "$TARGET_DIR/debug/deps/libkeep.rlib"
printf 'outside\n' > "$TMP_DIR/outside.txt"

CARGO_TARGET_DIR="$TARGET_DIR" bash "$SCRIPT" prune-incremental

assert_missing "$TARGET_DIR/debug/incremental"
assert_exists "$TARGET_DIR/debug/deps/libkeep.rlib"
assert_exists "$TMP_DIR/outside.txt"

mkdir -p "$TARGET_DIR/debug/incremental"
if CARGO_TARGET_DIR="$TARGET_DIR" bash "$SCRIPT" purge >/dev/null 2>&1; then
    fail "purge without --yes should fail"
fi
assert_exists "$TARGET_DIR/debug/incremental"

CARGO_TARGET_DIR="$TARGET_DIR" bash "$SCRIPT" purge --yes
assert_missing "$TARGET_DIR"

echo "rust-target-cleanup tests passed"
