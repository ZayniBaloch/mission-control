#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required but was not found in PATH." >&2
  exit 1
fi
if ! python3 -c "import aiohttp" >/dev/null 2>&1; then
  echo "Warning: Python package 'aiohttp' is missing. Install it, then run 'mc doctor'." >&2
fi

mkdir -p "$HOME/.local/bin" \
         "$HOME/.local/share/applications" \
         "$HOME/.local/share/icons/hicolor/scalable/apps"

chmod +x "$REPO_DIR/app.py" "$REPO_DIR/server.py" "$REPO_DIR/bin/mc" "$REPO_DIR/tui/mc-tui"

# Symlink CLI launcher and optional tmux fallback
ln -sfn "$REPO_DIR/bin/mc" "$HOME/.local/bin/mc"
ln -sfn "$REPO_DIR/tui/mc-tui" "$HOME/.local/bin/mc-tui"

# Symlink icon under both short name and Wayland application_id so GNOME Dock always matches it
ln -sfn "$REPO_DIR/assets/mission-control.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/mission-control.svg"
ln -sfn "$REPO_DIR/assets/mission-control.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/dev.zayn.MissionControl.svg"

# Install desktop entry named after application_id (required by GNOME Wayland for dock icon matching)
sed "s|/home/zayn/Projects/mission-control|$REPO_DIR|g" \
  "$REPO_DIR/assets/mission-control.desktop" > "$HOME/.local/share/applications/dev.zayn.MissionControl.desktop"
rm -f "$HOME/.local/share/applications/mission-control.desktop"

# Point ~/.local/share/mission-control symlink to this repo for backwards compatibility
if [ -d "$HOME/.local/share/mission-control" ] && [ ! -L "$HOME/.local/share/mission-control" ]; then
  rm -rf "$HOME/.local/share/mission-control"
fi
ln -sfn "$REPO_DIR" "$HOME/.local/share/mission-control"

update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

echo "Installed Mission Control from: $REPO_DIR"
echo "  CLI:     $HOME/.local/bin/mc -> $REPO_DIR/bin/mc"
echo "  TUI:     $HOME/.local/bin/mc-tui -> $REPO_DIR/tui/mc-tui (optional)"
echo "  Desktop: $HOME/.local/share/applications/dev.zayn.MissionControl.desktop"
echo
echo "Run 'mc doctor' to verify dependencies."
