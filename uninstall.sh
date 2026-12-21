#!/usr/bin/env bash
ICONS="$HOME/.local/share/icons/hicolor/scalable/apps"
rm -f "$HOME/.local/share/applications/sysdash.desktop" \
      "$HOME/.config/autostart/sysdash.desktop" \
      "$ICONS/com.local.SysDash.svg" "$ICONS/com.local.SysDash-symbolic.svg"
echo "Removed SysDash menu entry, start-at-login entry and icons (settings kept in ~/.config/sysdash)."
