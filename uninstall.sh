#!/usr/bin/env bash
ID=io.github.mahmudsiddekyswapnil.SysDash
ICONS="$HOME/.local/share/icons/hicolor/scalable/apps"
APPS="$HOME/.local/share/applications"
rm -f "$APPS/$ID.desktop" "$APPS/sysdash.desktop" \
      "$HOME/.config/autostart/sysdash.desktop" \
      "$ICONS/$ID.svg" "$ICONS/$ID-symbolic.svg" \
      "$ICONS/com.local.SysDash.svg" "$ICONS/com.local.SysDash-symbolic.svg"
echo "Removed SysDash menu entry, start-at-login entry and icons (settings kept in ~/.config/sysdash)."
