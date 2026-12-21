#!/usr/bin/env bash
# Adds SysDash and its icons to the app menu for the current user (no sudo needed).
set -euo pipefail
ID=io.github.mahmudsiddekyswapnil.SysDash
DIR="$(cd "$(dirname "$0")" && pwd)"
APPS="$HOME/.local/share/applications"
ICONS="$HOME/.local/share/icons/hicolor"
mkdir -p "$APPS" "$ICONS/scalable/apps"
chmod +x "$DIR/sysdash.py"
# Remove entries from versions before the app ID change (1.0–1.3)
rm -f "$APPS/sysdash.desktop" "$ICONS/scalable/apps/com.local.SysDash.svg" \
      "$ICONS/scalable/apps/com.local.SysDash-symbolic.svg"
cp "$DIR/icons/$ID.svg" "$DIR/icons/$ID-symbolic.svg" "$ICONS/scalable/apps/"
# Refresh the icon cache only if one exists (a stale cache would hide new icons)
if [ -f "$ICONS/icon-theme.cache" ]; then
  gtk-update-icon-cache -f -t "$ICONS" >/dev/null 2>&1 || true
fi
# Desktop file name = app ID, so GNOME can match the window and its notifications
sed "s|%INSTALL_DIR%|$DIR|" "$DIR/$ID.desktop" > "$APPS/$ID.desktop"
update-desktop-database "$APPS" 2>/dev/null || true
echo "Installed: $APPS/$ID.desktop and icons — search 'SysDash' in Activities."
