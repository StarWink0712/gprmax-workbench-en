#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"
require_uv install
"$UV_BIN" sync --locked "$@"
"$UV_BIN" run --no-sync gpr-workbench doctor
printf '%s\n' 'Installed. Start with: bash scripts/start.sh'
