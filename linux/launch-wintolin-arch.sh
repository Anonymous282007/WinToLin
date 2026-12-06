#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

if [[ -f "$SCRIPT_DIR/wintolin_gui.py" ]]; then
    GUI_SCRIPT="$SCRIPT_DIR/wintolin_gui.py"
elif [[ -f "$SCRIPT_DIR/../app/wintolin_gui.py" ]]; then
    GUI_SCRIPT="$SCRIPT_DIR/../app/wintolin_gui.py"
else
    echo "Error: wintolin_gui.py not found." >&2
    exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo "Installing python..."
    sudo pacman -S --needed python
fi

if ! python3 -c "import tkinter" >/dev/null 2>&1; then
    echo "Installing tk (required for the WinToLin GUI on Arch Linux)..."
    sudo pacman -S --needed tk
fi

exec python3 "$GUI_SCRIPT" "$@"
