#!/usr/bin/env bash
# Adds SysDash and its icons to the app menu for the current user (no sudo needed).
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
APPS="$HOME/.local/share/applications"
ICONS="$HOME/.local/share/icons/hicolor"
mkdir -p "$APPS" "$ICONS/scalable/apps"
chmod +x "$DIR/sysdash.py"
cp "$DIR/icons/com.local.SysDash.svg" "$DIR/icons/com.local.SysDash-symbolic.svg" "$ICONS/scalable/apps/"
# Refresh the icon cache only if one exists (a stale cache would hide new icons)
if [ -f "$ICONS/icon-theme.cache" ]; then
  gtk-update-icon-cache -f -t "$ICONS" >/dev/null 2>&1 || true
fi
sed "s|%INSTALL_DIR%|$DIR|" "$DIR/sysdash.desktop" > "$APPS/sysdash.desktop"
update-desktop-database "$APPS" 2>/dev/null || true
echo "Installed: $APPS/sysdash.desktop and icons — search 'SysDash' in Activities."
