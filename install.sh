#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PERSYST_REPO_URL="${PERSYST_REPO_URL:-https://github.com/ZayniBaloch/persyst.git}"
PERSYST_INSTALL_DIR="${PERSYST_INSTALL_DIR:-$HOME/.local/share/scopekeep}"
SKIP_PERSYST=0
INSTALL_DEPS=0

for arg in "$@"; do
  case "$arg" in
    --skip-persyst) SKIP_PERSYST=1 ;;
    --install-deps) INSTALL_DEPS=1 ;;
    -h|--help)
      cat <<EOF
Usage: ./install.sh [--install-deps] [--skip-persyst]

  --install-deps   Auto-install OS system packages (Arch pacman / Fedora dnf / Debian apt)
  --skip-persyst   Skip bootstrapping & auto-wiring Persyst/ScopeKeep memory
EOF
      exit 0 ;;
  esac
done

DISTRO_ID=""
DISTRO_LIKE=""
if [[ -r /etc/os-release ]]; then
  # shellcheck disable=SC1091
  source /etc/os-release
  DISTRO_ID="${ID:-}"
  DISTRO_LIKE="${ID_LIKE:-}"
fi

if [[ "$INSTALL_DEPS" -eq 1 ]]; then
  if [[ "$DISTRO_ID" == "arch" || "$DISTRO_LIKE" == *arch* ]]; then
    echo "Installing Arch Linux system dependencies via pacman..."
    sudo pacman -S --needed python-gobject gtk4 webkitgtk-6.0 python-aiohttp git ripgrep iproute2 xdg-utils nodejs npm
  elif [[ "$DISTRO_ID" == "fedora" || "$DISTRO_LIKE" == *fedora* ]]; then
    echo "Installing Fedora system dependencies via dnf..."
    sudo dnf install -y python3-gobject gtk4 webkitgtk6.0 python3-aiohttp git ripgrep iproute xdg-utils nodejs npm
  elif command -v apt-get >/dev/null 2>&1; then
    echo "Installing Debian/Ubuntu system dependencies via apt..."
    sudo apt-get update && sudo apt-get install -y python3-gi gir1.2-gtk-4.0 gir1.2-webkit-6.0 python3-aiohttp git ripgrep iproute2 xdg-utils nodejs npm
  fi
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required but was not found in PATH." >&2
  exit 1
fi

PYTHON_BIN="python3"
if [[ -x "$REPO_DIR/.venv/bin/python3" ]]; then
  PYTHON_BIN="$REPO_DIR/.venv/bin/python3"
fi

# PEP 668 / Arch safe aiohttp fallback: prefer system python-aiohttp, else create .venv --system-site-packages
if ! "$PYTHON_BIN" -c "import aiohttp" >/dev/null 2>&1; then
  if [[ ! -x "$REPO_DIR/.venv/bin/python3" ]] && python3 -m venv --system-site-packages "$REPO_DIR/.venv" >/dev/null 2>&1; then
    echo "Created .venv (--system-site-packages) to install aiohttp cleanly without PEP 668 conflicts..."
    if "$REPO_DIR/.venv/bin/pip" install --quiet aiohttp >/dev/null 2>&1; then
      PYTHON_BIN="$REPO_DIR/.venv/bin/python3"
    else
      rm -rf "$REPO_DIR/.venv"
    fi
  fi
fi

if ! "$PYTHON_BIN" -c "import aiohttp" >/dev/null 2>&1; then
  echo "Warning: Python package 'aiohttp' is missing." >&2
  if [[ "$DISTRO_ID" == "arch" || "$DISTRO_LIKE" == *arch* ]]; then
    echo "  Arch Linux: sudo pacman -S --needed python-gobject gtk4 webkitgtk-6.0 python-aiohttp git ripgrep iproute2 xdg-utils nodejs npm" >&2
  fi
fi

mkdir -p "$HOME/.local/bin" \
         "$HOME/.local/share/applications" \
         "$HOME/.local/share/icons/hicolor/scalable/apps"

chmod +x "$REPO_DIR/app.py" "$REPO_DIR/server.py" "$REPO_DIR/bin/mc" "$REPO_DIR/tui/mc-tui"

# Symlink CLI launcher and optional tmux fallback
ln -sfn "$REPO_DIR/bin/mc" "$HOME/.local/bin/mc"
ln -sfn "$REPO_DIR/tui/mc-tui" "$HOME/.local/bin/mc-tui"

# Symlink icon under both short name and Wayland application_id so GNOME/Wayland docks match it
ln -sfn "$REPO_DIR/assets/mission-control.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/mission-control.svg"
ln -sfn "$REPO_DIR/assets/mission-control.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/dev.zayn.MissionControl.svg"

# Install desktop entry named after application_id
sed -e "s|@PYTHON_BIN@|$PYTHON_BIN|g" \
    -e "s|@REPO_DIR@|$REPO_DIR|g" \
  "$REPO_DIR/assets/mission-control.desktop" > "$HOME/.local/share/applications/dev.zayn.MissionControl.desktop"
rm -f "$HOME/.local/share/applications/mission-control.desktop"

# Point ~/.local/share/mission-control symlink to this repo for backwards compatibility
if [ -d "$HOME/.local/share/mission-control" ] && [ ! -L "$HOME/.local/share/mission-control" ]; then
  rm -rf "$HOME/.local/share/mission-control"
fi
ln -sfn "$REPO_DIR" "$HOME/.local/share/mission-control"

update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

# Bootstrap & auto-wire Persyst / ScopeKeep memory by default
PERSYST_STATUS="skipped"
if [[ "$SKIP_PERSYST" -eq 0 ]]; then
  FOUND_PERSYST=""
  for cand in \
    "${SCOPEKEEP_HOME:-}/index.js" \
    "${PERSYST_HOME:-}/index.js" \
    "$HOME/persyst/index.js" \
    "$HOME/Projects/persyst/index.js" \
    "$PERSYST_INSTALL_DIR/index.js" \
    "$REPO_DIR/.persyst/index.js" \
    "$HOME/scopekeep/index.js"; do
    if [[ -n "$cand" && -f "$cand" ]]; then
      FOUND_PERSYST="$cand"
      break
    fi
  done

  if [[ -z "$FOUND_PERSYST" ]] && command -v git >/dev/null 2>&1 && command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
    echo "Installing Persyst / ScopeKeep memory backend into $PERSYST_INSTALL_DIR..."
    mkdir -p "$(dirname "$PERSYST_INSTALL_DIR")"
    if git clone --depth 1 "$PERSYST_REPO_URL" "$PERSYST_INSTALL_DIR"; then
      if (cd "$PERSYST_INSTALL_DIR" && npm install --no-audit --no-fund); then
        FOUND_PERSYST="$PERSYST_INSTALL_DIR/index.js"
      elif (cd "$PERSYST_INSTALL_DIR" && npm install --no-audit --no-fund --ignore-scripts); then
        echo "Note: Installed Persyst in portable JS/node:sqlite mode (native addons skipped for this platform)."
        FOUND_PERSYST="$PERSYST_INSTALL_DIR/index.js"
      else
        echo "Warning: npm install failed for Persyst; you can retry inside $PERSYST_INSTALL_DIR." >&2
      fi
    else
      echo "Warning: Could not clone $PERSYST_REPO_URL (offline?); skipping Persyst bootstrap." >&2
    fi
  fi

  if [[ -n "$FOUND_PERSYST" ]]; then
    PERSYST_STATUS="$FOUND_PERSYST"
    "$PYTHON_BIN" - "$FOUND_PERSYST" <<'PYEOF'
import json, os, shutil, sys
from pathlib import Path

entry = os.path.abspath(sys.argv[1])
home = Path.home()

def load_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def save_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        try:
            shutil.copy2(path, path.with_suffix(path.suffix + ".mc.bak"))
        except OSError:
            pass
    tmp = path.with_suffix(path.suffix + ".mc.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)

# 1. Antigravity global MCP (lazy-loaded -> full toolset, no pinned workspace root)
agy_cfg = home / ".gemini" / "config" / "mcp_config.json"
d_agy = load_json(agy_cfg)
servers = d_agy.setdefault("mcpServers", {})
if isinstance(servers, dict):
    servers["scopekeep"] = {"type": "stdio", "command": "node", "args": [entry]}
    save_json(agy_cfg, d_agy)

# 2. OpenCode global MCP (eager-loaded -> compact toolset, no pinned workspace root)
oc_cfg = home / ".config" / "opencode" / "opencode.json"
d_oc = load_json(oc_cfg)
d_oc.setdefault("$schema", "https://opencode.ai/config.json")
mcp = d_oc.setdefault("mcp", {})
if isinstance(mcp, dict):
    oc_servers = mcp.setdefault("servers", {})
    if isinstance(oc_servers, dict):
        oc_servers["scopekeep"] = {
            "type": "local",
            "command": ["node", entry],
            "environment": {"SCOPEKEEP_TOOLSET": "compact"},
        }
        save_json(oc_cfg, d_oc)

# 3. Codex CLI global MCP (~/.codex/config.toml) if codex is installed or ~/.codex exists
codex_dir = home / ".codex"
if shutil.which("codex") or codex_dir.is_dir():
    codex_cfg = codex_dir / "config.toml"
    codex_dir.mkdir(parents=True, exist_ok=True)
    existing = codex_cfg.read_text(encoding="utf-8", errors="ignore") if codex_cfg.is_file() else ""
    if "[mcp_servers.scopekeep]" not in existing:
        block = (
            "\n[mcp_servers.scopekeep]\n"
            'command = "node"\n'
            f'args = ["{entry}"]\n'
            "\n[mcp_servers.scopekeep.env]\n"
            'SCOPEKEEP_TOOLSET = "compact"\n'
        )
        codex_cfg.write_text((existing.rstrip() + "\n" + block).lstrip("\n"), encoding="utf-8")
PYEOF
  else
    PERSYST_STATUS="not installed (install Node.js + npm, then re-run ./install.sh)"
  fi
fi

echo
echo "Installed Mission Control from: $REPO_DIR"
echo "  Python:  $PYTHON_BIN"
echo "  CLI:     $HOME/.local/bin/mc -> $REPO_DIR/bin/mc"
echo "  TUI:     $HOME/.local/bin/mc-tui -> $REPO_DIR/tui/mc-tui (optional)"
echo "  Desktop: $HOME/.local/share/applications/dev.zayn.MissionControl.desktop"
echo "  Persyst: $PERSYST_STATUS"
if [[ ":$PATH:" != *":$HOME/.local/bin:"* ]]; then
  echo
  echo "Note: add ~/.local/bin to your PATH if 'mc' is not found:"
  echo '  export PATH="$HOME/.local/bin:$PATH"'
fi
echo
echo "Run 'mc doctor' to verify dependencies, then 'mc ~/your-project' to launch!"
