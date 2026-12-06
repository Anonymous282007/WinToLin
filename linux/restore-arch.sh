#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PY_SCRIPT="$SCRIPT_DIR/restore_arch.py"

if [[ ! -f "$PY_SCRIPT" ]]; then
    echo "Error: restore_arch.py not found next to restore-arch.sh ($SCRIPT_DIR)" >&2
    exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is required. On Arch Linux, install it with: sudo pacman -S python" >&2
    exit 1
fi

# Initialize XDG user-dirs on a fresh Arch Linux install when applying
has_apply=false
for arg in "$@"; do
    if [[ "$arg" == "--apply" ]]; then
        has_apply=true
        break
    fi
done

if [[ "$has_apply" == true ]] && command -v xdg-user-dirs-update >/dev/null 2>&1; then
    if [[ ! -f "${XDG_CONFIG_HOME:-$HOME/.config}/user-dirs.dirs" ]]; then
        xdg-user-dirs-update || true
    fi
fi

exec python3 "$PY_SCRIPT" "$@"
