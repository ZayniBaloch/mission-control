# ✦ Mission Control

Lightweight native Linux AI-agent cockpit (**GTK4 + WebKitGTK 6.0**, zero Electron) built for running **Antigravity (`agy`)**, **OpenCode (`opencode`)**, and shell workflows side-by-side with live system telemetry, ripgrep search, interactive Git control, codebase stats, localhost port tracking, and a fluid physics Code Map.

## Project Structure

```text
mission-control/
├── app.py                  # Native GTK4 + WebKitGTK 6.0 window host
├── server.py               # Async aiohttp PTY, telemetry, git, rg, graph backend
├── static/
│   ├── index.html          # Cockpit layout & HUD markup
│   ├── style.css           # Obsidian & Warm-Gold theme + responsive rules
│   ├── app.js              # xterm.js PTY client, telemetry, git/stats, physics Code Map
│   └── vendor/             # Offline xterm.js + FitAddon + WebLinksAddon
├── bin/
│   └── mc                  # CLI launcher (`mc [project-dir]`)
├── assets/
│   ├── mission-control.svg # App icon
│   └── mission-control.desktop
├── tui/                    # Optional standalone tmux fallback (`mc-tui`)
└── install.sh              # Symlinks CLI, icon, and GNOME desktop entry to this repo
```

## Usage & Development

Because `install.sh` symlinks `~/.local/bin/mc` directly to this repo, **any edits you make here take effect the next time you run `mc`**.

```bash
# Launch on any project directory
mc ~/persyst
mc ~/Projects/mission-control   # edit Mission Control inside Mission Control!

# Run backend + GUI in foreground with console logs while developing
python3 ~/Projects/mission-control/app.py ~/persyst

# Re-link CLI & GNOME desktop entry if you move the folder
./install.sh
```

## Shortcuts

- `Ctrl + K` — Command Palette
- `Ctrl + P` — Quick File Jump
- `Ctrl + Shift + F` — Ripgrep (`rg`) Code Search
- `Alt + 1 / 2 / 3` — Switch `Antigravity` / `OpenCode` / `Shell`
- `Alt + S` — Toggle Split View (`agy | opencode`)
- `Ctrl + Shift + C / V` — Copy / Paste inside terminal
- `Esc` — Close Palette / Exit Fullscreen Code Map
