#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"
require_uv
if [ ! -d .venv ]; then
    bash "$PROJECT_DIR/scripts/install.sh"
fi
# Keep optional GPU dependencies installed by install.sh --extra ...
exec "$UV_BIN" run --no-sync gpr-ui "$@"
