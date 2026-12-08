#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

mkdir -p "$HOME/.local/bin" \
         "$HOME/.local/share/applications" \
         "$HOME/.local/share/icons/hicolor/scalable/apps"

chmod +x "$REPO_DIR/app.py" "$REPO_DIR/server.py" "$REPO_DIR/bin/mc"

# Symlink CLI launcher
ln -sfn "$REPO_DIR/bin/mc" "$HOME/.local/bin/mc"

# Symlink icon
ln -sfn "$REPO_DIR/assets/mission-control.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/mission-control.svg"

# Install desktop entry pointing directly to this repo
sed "s|/home/zayn/Projects/mission-control|$REPO_DIR|g" \
  "$REPO_DIR/assets/mission-control.desktop" > "$HOME/.local/share/applications/mission-control.desktop"

# Point ~/.local/share/mission-control symlink to this repo for backwards compatibility
if [ -d "$HOME/.local/share/mission-control" ] && [ ! -L "$HOME/.local/share/mission-control" ]; then
  rm -rf "$HOME/.local/share/mission-control"
fi
ln -sfn "$REPO_DIR" "$HOME/.local/share/mission-control"

update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
gtk-update-icon-cache -f "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

echo "Installed Mission Control from: $REPO_DIR"
echo "  CLI:     $HOME/.local/bin/mc -> $REPO_DIR/bin/mc"
echo "  Desktop: $HOME/.local/share/applications/mission-control.desktop"
