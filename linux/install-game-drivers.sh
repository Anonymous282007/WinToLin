#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PY_SCRIPT="$SCRIPT_DIR/install_game_drivers.py"

if [[ ! -f "$PY_SCRIPT" ]]; then
    echo "Error: install_game_drivers.py not found next to install-game-drivers.sh ($SCRIPT_DIR)" >&2
    exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is required. On Arch Linux, install it with: sudo pacman -S python" >&2
    exit 1
fi

exec python3 "$PY_SCRIPT" "$@"
