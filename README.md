# ✦ Mission Control

Lightweight native Linux AI-agent cockpit (**GTK4 + WebKitGTK 6.0**, zero Electron) built for running **Antigravity (`agy`)**, **OpenCode (`opencode`)**, **Codex (`codex`)**, **Claude Code (`claude`)**, **Gemini CLI**, **Aider**, or any custom CLI agent side-by-side with live system telemetry, ripgrep search, interactive Git control, codebase stats, token telemetry, **Persyst / ScopeKeep** project memory (wired by default), an MCP config hub, localhost port tracking, and a fluid physics Code Map.

The backend binds to `127.0.0.1` only, rejects foreign `Host`/`Origin` requests, and requires JSON request bodies. It is still a local developer tool — do not expose its port to a network.

## Quick Install

### Arch Linux (Recommended — zero PEP 668 issues)

```bash
sudo pacman -S --needed python-gobject gtk4 webkitgtk-6.0 python-aiohttp \
                        git ripgrep iproute2 xdg-utils nodejs npm
git clone https://github.com/ZayniBaloch/mission-control.git
cd mission-control
./install.sh
mc doctor
```

> Or run `./install.sh --install-deps` to let the installer run `pacman` / `dnf` / `apt` for you automatically.

### Fedora

```bash
sudo dnf install python3-gobject gtk4 webkitgtk6.0 python3-aiohttp \
                 git ripgrep iproute xdg-utils nodejs npm
git clone https://github.com/ZayniBaloch/mission-control.git
cd mission-control
./install.sh
mc doctor
```

### Debian / Ubuntu

```bash
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-webkit-6.0 python3-aiohttp \
                 git ripgrep iproute2 xdg-utils nodejs npm
git clone https://github.com/ZayniBaloch/mission-control.git
cd mission-control
./install.sh
mc doctor
```

**What `./install.sh` sets up automatically:**
- Symlinks `~/.local/bin/mc` directly to this repo (so `git pull` updates take effect immediately).
- Installs the desktop entry & Wayland dock icon (`dev.zayn.MissionControl`).
- Bootstraps **Persyst / ScopeKeep** project memory into `~/.local/share/scopekeep` (unless already present at `~/persyst`) and auto-wires MCP for Antigravity (`full` lazy mode) and OpenCode (`compact` mode) without hardcoding a workspace root so every project stays isolated automatically. Codex CLI (`compact` mode) is wired only when `codex` is installed or `~/.codex` already exists. Pass `--skip-persyst` to opt out.

## Optional CLI Agents

Install whichever AI coding CLIs you use — then click **`+`** in Mission Control's terminal tab bar to add Codex, Claude Code, Gemini CLI, Aider, Qwen Code, or any custom CLI command:

- `opencode` — OpenCode CLI
- `agy` — Antigravity CLI
- `codex` — OpenAI Codex CLI (`npm i -g @openai/codex`)
- `claude` — Claude Code CLI (`npm i -g @anthropic-ai/claude-code`)
- `gemini` — Gemini CLI (`npm i -g @google/gemini-cli`)
- `aider` — Aider (`pipx install aider-chat`)
- `zsh` (optional — falls back to `bash` automatically), `ghostty` (optional external terminal), `tmux` / `lazygit` / `nvim` (optional TUI fallback in `tui/`)

## Usage

```bash
# Launch on any project directory
mc ~/Projects/my-app
mc .

# Run in the foreground with console logs while developing
mc --foreground ~/Projects/my-app

# Run in headless browser mode (works even without GTK4/WebKitGTK)
mc --web ~/Projects/my-app

# Flags may appear in any order alongside the project directory
mc --web --port 8791 --no-open ~/Projects/my-app

# Check dependencies & Persyst wiring
mc doctor

# Print version or help
mc --version
mc --help
```

`--port PORT` binds the headless web server to `PORT` on `127.0.0.1` (default: an ephemeral port). `--no-open` skips launching a browser. Both flags require `--web`.

Launcher logs are written to `${XDG_CACHE_HOME:-~/.cache}/mission-control/mc.log`.

## Features

- **Multi-agent terminals** — Built-in Antigravity, OpenCode, and Shell PTYs plus one-click **`+`** support for **Codex**, **Claude Code**, **Gemini CLI**, **Aider**, or any custom CLI command, with split view, clean restart, alt-screen DEC-mode restore, and native SGR mouse scrolling.
- **Native Persyst / ScopeKeep memory** — Isolated per workspace (`SCOPEKEEP_WORKSPACE_ROOT` injected per PTY), compact 6-tool mode for OpenCode/Codex (with full 23-tool parity via `scopekeep_advanced`), one-click **⚡ Init Native** `.agents/AGENTS.md` Active Context, and auto-ingest on Git commits.
- **Telemetry HUD** — CPU per-core bars, memory, temperature, network rate, battery, and load.
- **Token Telemetry** — Live context, 24h/all-time token totals, cache-hit rate, per-harness breakdown, and context growth by turn.
- **MCP Hub** — List, add, enable/disable, test, sync, and remove MCP servers across AGY (`mcp_config.json`), OpenCode (`opencode.json`), and project configs. Config writes preserve permissions and leave `.mc.bak` backups.
- **Git control & Worktrees** — Stage/unstage/discard, commit, inspect history/diffs, and isolate any agent inside its own Git worktree.
- **Explorer + search + Radar** — File tree, ripgrep results, Code Map, architecture view, and event timeline.
- **Localhost ports** — Detect dev servers (3000–9999) and terminate them safely.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Shortcuts

- `Ctrl + K` — Command Palette
- `Ctrl + P` — Quick File Jump (`file <query>`)
- `Ctrl + Shift + F` — Ripgrep (`rg`) Code Search
- `Alt + 1 / 2 / 3 / 4..9` — Switch `Antigravity` / `OpenCode` / `Shell` / Custom Agents (Codex, Claude, etc.)
- `Alt + S` — Toggle Split View
- `Ctrl + Shift + C / V` — Copy / Paste inside terminal
- `Esc` — Close Modal / Palette / Exit Fullscreen Code Map
