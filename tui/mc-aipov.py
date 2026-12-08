#!/usr/bin/env python3
import os, sys, time, subprocess, shutil, signal, re

signal.signal(signal.SIGINT, lambda *_: sys.exit(0))

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.getcwd())
os.chdir(ROOT)

IGNORE_DIRS = {".git", "node_modules", ".next", "dist", "build", "target", ".venv", "__pycache__", ".cache", ".wrangler"}

R = "\033[0m"
BOLD = "\033[1m"
MUT = "\033[38;2;92;101;125m"
LINENO = "\033[38;2;72;80;104m"
WHT = "\033[38;2;224;230;242m"
BG_PILL_MOD = "\033[48;2;42;34;18m\033[38;2;224;175;104m"
BG_PILL_NEW = "\033[48;2;22;40;26m\033[38;2;158;206;106m"
BG_PILL_CLN = "\033[48;2;24;30;44m\033[38;2;125;207;255m"

ANSI_RE = re.compile(r'(\x1b\[[0-9;]*[A-Za-z])')

def clip_ansi(line, max_cols):
    if max_cols <= 1:
        return ""
    out = []
    vis = 0
    clipped = False
    for tok in ANSI_RE.split(line.replace("\t", "  ")):
        if not tok:
            continue
        if tok.startswith("\x1b["):
            out.append(tok)
        else:
            for ch in tok:
                if vis >= max_cols - 1:
                    clipped = True
                    break
                out.append(ch)
                vis += 1
            if clipped:
                break
    if clipped:
        out.append(f"{MUT}…{R}")
    else:
        out.append(R)
    return "".join(out)

def run_cmd(cmd):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=2)
        return r.stdout if r.returncode == 0 else ""
    except Exception:
        return ""

def is_git():
    return run_cmd(["git", "rev-parse", "--is-inside-work-tree"]).strip() == "true"

def find_latest_file(in_git):
    candidates = []
    if in_git:
        st = run_cmd(["git", "status", "--porcelain=v1", "-uall"])
        for line in st.splitlines():
            if len(line) < 4:
                continue
            code = line[:2].strip() or "M"
            path = line[3:].strip().strip('"')
            if " -> " in path:
                path = path.split(" -> ")[-1]
            full = os.path.join(ROOT, path)
            if os.path.isfile(full):
                try:
                    candidates.append((os.path.getmtime(full), path, code))
                except OSError:
                    pass
    if candidates:
        candidates.sort(reverse=True)
        return candidates[0]

    best = None
    for dirpath, dirnames, filenames in os.walk(ROOT):
        rel_dir = os.path.relpath(dirpath, ROOT)
        depth = 0 if rel_dir == "." else rel_dir.count(os.sep) + 1
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")]
        if depth >= 4:
            dirnames[:] = []
        for fn in filenames:
            if fn.startswith("."):
                continue
            full = os.path.join(dirpath, fn)
            try:
                mt = os.path.getmtime(full)
                if best is None or mt > best[0]:
                    best = (mt, os.path.relpath(full, ROOT), "clean")
            except OSError:
                pass
    return best

def fmt_ago(mt):
    d = max(0, int(time.time() - mt))
    if d < 5: return "now"
    if d < 60: return f"{d}s"
    if d < 3600: return f"{d//60}m"
    if d < 86400: return f"{d//3600}h"
    return f"{d//86400}d"

def trunc_path(p, max_w):
    if len(p) <= max_w:
        return p
    if max_w <= 3:
        return p[:max_w]
    return "…" + p[-(max_w - 1):]

def render(in_git, latest, cols, rows):
    w = max(20, cols)
    out = ["\033[H"]

    if not latest:
        out.append(f" {BG_PILL_CLN} LIVE {R} {MUT}Waiting for agent edits...{R}\033[K\n")
        out.append(f" {MUT}{'─' * (w - 2)}{R}\033[K\n")
        out.append("\033[J")
        sys.stdout.write("".join(out))
        sys.stdout.flush()
        return

    mt, relpath, status = latest
    ago = fmt_ago(mt)
    if "M" in status:
        pill, pill_w = f"{BG_PILL_MOD} MOD {R}", 5
    elif status in ("A", "??"):
        pill, pill_w = f"{BG_PILL_NEW} NEW {R}", 5
    else:
        pill, pill_w = f"{BG_PILL_CLN} FILE {R}", 6

    avail_for_name = max(6, w - 1 - pill_w - 2 - len(ago) - 2)
    short_name = trunc_path(relpath, avail_for_name)
    out.append(f" {pill} {WHT}{BOLD}{short_name}{R} {MUT}{ago}{R}\033[K\n")
    out.append(f" {MUT}{'─' * (w - 2)}{R}\033[K\n")

    max_lines = max(4, rows - 3)
    raw_lines = []

    if in_git and status not in ("??", "clean"):
        diff = run_cmd(["git", "diff", "--color=never", "--", relpath])
        if not diff.strip():
            diff = run_cmd(["git", "diff", "--cached", "--color=never", "--", relpath])
        if diff.strip():
            if shutil.which("delta"):
                p = subprocess.run(
                    ["delta", "--paging=never", "--width", str(max(30, w - 1)),
                     "--syntax-theme", "TwoDark", "--line-numbers",
                     "--hunk-header-style=omit", "--file-style=omit"],
                    input=diff, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
                )
                if p.returncode == 0 and p.stdout.strip():
                    raw_lines = p.stdout.splitlines()
            if not raw_lines:
                raw_lines = diff.splitlines()

    if not raw_lines:
        full = os.path.join(ROOT, relpath)
        bat_out = ""
        if shutil.which("bat"):
            bat_out = run_cmd([
                "bat", "--color=always", "--theme=TwoDark", "--style=plain",
                "--paging=never", "--wrap=never",
                "--line-range", f"1:{max_lines}", full
            ])
        if bat_out.strip():
            for idx, l in enumerate(bat_out.splitlines()[:max_lines], 1):
                raw_lines.append(f" {LINENO}{idx:3d} │{R} {l}")
        else:
            try:
                for idx, l in enumerate(open(full, errors="replace").readlines()[:max_lines], 1):
                    raw_lines.append(f" {LINENO}{idx:3d} │{R} {l.rstrip()}")
            except OSError:
                raw_lines = [f" {MUT}(cannot read {relpath}){R}"]

    for i in range(max_lines):
        if i < len(raw_lines):
            out.append(clip_ansi(raw_lines[i], w) + "\033[K\n")
        else:
            out.append("\033[K\n")
    out.append("\033[J")
    sys.stdout.write("".join(out))
    sys.stdout.flush()

last_sig = None
in_git = is_git()
sys.stdout.write("\033[?25l")
try:
    while True:
        sz = shutil.get_terminal_size((50, 24))
        latest = find_latest_file(in_git)
        sig = (latest[1] if latest else None, int(latest[0]) if latest else 0, latest[2] if latest else None, sz.columns, sz.lines, int(time.time() // 10))
        if sig != last_sig:
            render(in_git, latest, sz.columns, sz.lines)
            last_sig = sig
        time.sleep(1.2)
finally:
    sys.stdout.write("\033[?25h")
