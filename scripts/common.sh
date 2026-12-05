#!/usr/bin/env bash
# Shared uv discovery; also works with the macOS system Bash.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

find_uv() {
    if command -v uv >/dev/null 2>&1; then
        UV_BIN="$(command -v uv)"
        return 0
    fi
    local candidate
    for candidate in "${UV_INSTALL_DIR:-${XDG_BIN_HOME:-$HOME/.local/bin}}/uv" \
                     "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
        if [ -x "$candidate" ]; then
            UV_BIN="$candidate"
            return 0
        fi
    done
    return 1
}

require_uv() {
    if find_uv; then
        return
    fi
    if [ "${1:-}" != "install" ]; then
        printf '%s\n' 'Run bash scripts/install.sh first.' >&2
        exit 1
    fi
    local installer
    installer="$(mktemp "${TMPDIR:-/tmp}/gpr-uv-install.XXXXXX")"
    if ! curl --fail --location --silent --show-error \
        https://astral.sh/uv/install.sh --output "$installer"; then
        rm -f "$installer"
        return 1
    fi
    if ! sh "$installer"; then
        rm -f "$installer"
        return 1
    fi
    rm -f "$installer"
    if ! find_uv; then
        printf '%s\n' 'uv installed but was not found. Add its directory to PATH and retry.' >&2
        exit 1
    fi
}
