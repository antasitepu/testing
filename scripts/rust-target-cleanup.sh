#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'USAGE'
Usage:
  scripts/rust-target-cleanup.sh size
  scripts/rust-target-cleanup.sh doctor
  scripts/rust-target-cleanup.sh prune-incremental
  scripts/rust-target-cleanup.sh purge --yes

Modes:
  size               Print the configured Cargo target directory size.
  doctor             Print target location, size, and optional cache status.
  prune-incremental  Remove only Cargo incremental build caches.
  purge --yes        Remove the whole target directory. Requires --yes.

Target directory:
  Uses CARGO_TARGET_DIR when set, otherwise <repo>/target.
USAGE
}

repo_root() {
    git rev-parse --show-toplevel 2>/dev/null || pwd
}

absolute_path() {
    local input="$1"
    local base="$2"
    case "$input" in
        /*) printf '%s\n' "$input" ;;
        *) printf '%s/%s\n' "$base" "$input" ;;
    esac
}

canonical_existing_parent() {
    local path="$1"
    local parent
    parent="$(dirname "$path")"
    mkdir -p "$parent"
    (cd "$parent" && printf '%s/%s\n' "$(pwd -P)" "$(basename "$path")")
}

target_dir() {
    local root configured
    root="$(repo_root)"
    configured="${CARGO_TARGET_DIR:-$root/target}"
    canonical_existing_parent "$(absolute_path "$configured" "$root")"
}

ensure_safe_target_dir() {
    local dir="$1"
    local root home base
    root="$(repo_root)"
    home="${HOME:-}"
    base="$(basename "$dir")"
    if [[ -z "$dir" || "$dir" == "/" || "$dir" == "$root" || "$dir" == "$home" ]]; then
        echo "Refusing unsafe target directory: $dir" >&2
        exit 2
    fi
    if [[ "${ALLOW_NON_TARGET_DIR:-0}" != "1" && "$base" != *target* ]]; then
        echo "Refusing directory whose basename does not contain 'target': $dir" >&2
        echo "Set ALLOW_NON_TARGET_DIR=1 only if you know this is a Cargo target dir." >&2
        exit 2
    fi
}

print_size() {
    local dir="$1"
    if [[ -d "$dir" ]]; then
        du -sh "$dir"
    else
        echo "0B $dir (missing)"
    fi
}

doctor() {
    local dir="$1"
    echo "targetDir=$dir"
    print_size "$dir"
    if command -v sccache >/dev/null 2>&1; then
        echo "sccache=installed"
    else
        echo "sccache=not-installed"
    fi
    if command -v cargo-sweep >/dev/null 2>&1; then
        echo "cargo-sweep=installed"
    else
        echo "cargo-sweep=not-installed"
    fi
}

prune_incremental() {
    local dir="$1"
    if [[ ! -d "$dir" ]]; then
        echo "target directory does not exist: $dir"
        return 0
    fi
    local removed=0
    for profile in debug release; do
        if [[ -d "$dir/$profile/incremental" ]]; then
            rm -rf "$dir/$profile/incremental"
            removed=$((removed + 1))
            echo "removed $dir/$profile/incremental"
        fi
    done
    if [[ "$removed" -eq 0 ]]; then
        echo "no incremental cache directories found"
    fi
}

purge() {
    local dir="$1"
    local confirm="${2:-}"
    if [[ "$confirm" != "--yes" ]]; then
        echo "Refusing to purge without explicit --yes: $dir" >&2
        exit 2
    fi
    rm -rf "$dir"
    echo "removed $dir"
}

main() {
    local command="${1:-}"
    local dir
    dir="$(target_dir)"
    ensure_safe_target_dir "$dir"
    case "$command" in
        size) print_size "$dir" ;;
        doctor) doctor "$dir" ;;
        prune-incremental) prune_incremental "$dir" ;;
        purge) purge "$dir" "${2:-}" ;;
        -h|--help|help|"") usage ;;
        *)
            echo "Unknown command: $command" >&2
            usage >&2
            exit 2
            ;;
    esac
}

main "$@"
