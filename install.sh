#!/usr/bin/env bash
# Adds SysDash to the app menu for the current user (no sudo needed).
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/.local/share/applications"
mkdir -p "$DEST"
chmod +x "$DIR/sysdash.py"
sed "s|%INSTALL_DIR%|$DIR|" "$DIR/sysdash.desktop" > "$DEST/sysdash.desktop"
update-desktop-database "$DEST" 2>/dev/null || true
echo "Installed: $DEST/sysdash.desktop — search 'SysDash' in Activities."
