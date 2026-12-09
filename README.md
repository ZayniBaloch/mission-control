# ✦ Mission Control

Lightweight native Linux AI-agent cockpit (**GTK4 + WebKitGTK 6.0**, zero Electron) built for running **Antigravity (`agy`)**, **OpenCode (`opencode`)**, and shell workflows side-by-side with live system telemetry, ripgrep search, interactive Git control, codebase stats, token telemetry, an MCP config hub, localhost port tracking, and a fluid physics Code Map.

The backend binds to `127.0.0.1` only, rejects foreign `Host`/`Origin` requests, and requires JSON request bodies. It is still a local developer tool — do not expose its port to a network.

## Requirements

**Required**

- Python 3.10+
- `aiohttp` (`python3 -m pip install -r requirements.txt`)
- PyGObject + GTK 4.0 + WebKitGTK 6.0 (system packages)
- `git`, `ripgrep` (`rg`), `ss` (iproute2), `zsh`, `xdg-open`

**Optional**

- `ghostty` — native terminal launcher
- `agy` — Antigravity CLI
- `opencode` — OpenCode CLI
- `tmux`, `lazygit`, `nvim` — tmux fallback in `tui/`

Debian / Ubuntu:

```bash
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-webkit-6.0 \
                 git ripgrep iproute2 zsh xdg-utils
python3 -m pip install -r requirements.txt
./install.sh
mc doctor
```

Fedora:

```bash
sudo dnf install python3-gobject gtk4 webkitgtk6.0 git ripgrep iproute zsh xdg-utils
python3 -m pip install -r requirements.txt
./install.sh
mc doctor
```

## Usage

Because `install.sh` symlinks `~/.local/bin/mc` directly to this repo, **any edits you make here take effect the next time you run `mc`**.

```bash
# Launch on any project directory
mc ~/Projects/my-app
mc ~/Projects/mission-control   # edit Mission Control inside Mission Control!

# Run in the foreground with console logs while developing
mc --foreground ~/Projects/my-app

# Check dependencies
mc doctor

# Re-link CLI, icon, TUI fallback, and desktop entry if you move the folder
./install.sh
```

Launcher logs are written to `${XDG_CACHE_HOME:-~/.cache}/mission-control/mc.log`.

## Features

- **Agent terminals** — Antigravity, OpenCode, and a shell PTY in one window, with split view, restart, and resize.
- **Telemetry HUD** — CPU per-core bars, memory, temperature, network rate, battery, and load.
- **Token Telemetry** — live context, 24h/all-time token totals, cache-hit rate, per-harness breakdown, and context growth by turn (Antigravity transcripts plus OpenCode's SQLite store, both legacy and v2 `session_v2` schemas).
- **MCP Hub** — list, add, enable/disable, test, sync, and remove MCP servers across AGY (`mcp_config.json`), OpenCode (`opencode.json`, including the v2 `mcp.servers` schema), and project configs. Config writes preserve file permissions and leave a `.mc.bak` backup.
- **Git control** — stage/unstage/discard (with confirmation), commit, inspect history and diffs.
- **Explorer + search** — file tree, ripgrep results, Code Map, architecture view, and event timeline.
- **Localhost ports** — detect dev servers in the 3000–9999 range and terminate them (with confirmation and PID validation).
- **Native links** — terminal URL clicks open in the system browser via `xdg-open`.

## Project Structure

```text
mission-control/
├── app.py                  # Native GTK4 + WebKitGTK 6.0 window host
├── server.py               # Async aiohttp PTY, telemetry, git, rg, graph backend
├── requirements.txt        # Python dependency note (aiohttp + system packages)
├── static/
│   ├── index.html          # Cockpit layout & HUD markup
│   ├── style.css           # Obsidian & Warm-Gold theme + responsive rules
│   ├── app.js              # xterm.js PTY client, telemetry, git/stats, physics Code Map
│   └── vendor/             # Offline xterm.js + FitAddon + WebLinksAddon
├── bin/
│   └── mc                  # CLI launcher (`mc [doctor|--foreground] [project-dir]`)
├── assets/
│   ├── mission-control.svg # App icon
│   └── mission-control.desktop
├── tests/                  # stdlib unittest suite for backend helpers
├── tui/                    # Optional standalone tmux fallback (`mc-tui`)
└── install.sh              # Symlinks CLI, TUI, icon, and GNOME desktop entry
```

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Shortcuts

- `Ctrl + K` — Command Palette
- `Ctrl + P` — Quick File Jump (`file <query>` is the palette's file filter)
- `Ctrl + Shift + F` — Ripgrep (`rg`) Code Search
- `Alt + 1 / 2 / 3` — Switch `Antigravity` / `OpenCode` / `Shell`
- `Alt + S` — Toggle Split View (`agy | opencode`)
- `Ctrl + Shift + C / V` — Copy / Paste inside terminal
- `Esc` — Close Palette / Exit Fullscreen Code Map
