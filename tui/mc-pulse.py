#!/usr/bin/env python3
import os, sys, time, subprocess, shutil, re, signal

signal.signal(signal.SIGINT, lambda *_: sys.exit(0))

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.getcwd())
os.chdir(ROOT)

R = "\033[0m"
BOLD = "\033[1m"
CYN = "\033[38;2;125;207;255m"
GRN = "\033[38;2;158;206;106m"
GLD = "\033[38;2;224;175;104m"
RED = "\033[38;2;247;118;142m"
PRP = "\033[38;2;187;154;247m"
MUT = "\033[38;2;98;108;134m"
BRD = "\033[38;2;58;66;88m"
WHT = "\033[38;2;216;222;233m"

DEV_PROCS = ("node", "next", "vite", "bun", "deno", "python", "uvicorn", "gunicorn", "flask", "ruby", "rails", "go", "cargo", "java", "php", "nginx", "caddy", "mongod", "postgres", "redis", "docker-proxy")

def run_cmd(cmd):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=2)
        return r.stdout if r.returncode == 0 else ""
    except Exception:
        return ""

def get_dev_ports():
    out = run_cmd(["ss", "-tlnp"])
    seen = {}
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 5:
            continue
        m = re.search(r':(\d+)$', parts[3])
        if not m:
            continue
        port = int(m.group(1))
        pm = re.search(r'users:\(\("([^"]+)"', line)
        proc = pm.group(1) if pm else "srv"
        if (3000 <= port <= 9999) or port in (80, 443, 5432, 27017, 6379) or any(d in proc.lower() for d in DEV_PROCS):
            if port not in seen and port < 32768:
                seen[port] = proc
    return sorted(seen.items())

def get_git_info():
    if run_cmd(["git", "rev-parse", "--is-inside-work-tree"]).strip() != "true":
        return None, [], 0, 0, 0
    branch = run_cmd(["git", "branch", "--show-current"]).strip() or "detached"
    st = run_cmd(["git", "status", "--porcelain=v1", "-uall"]).splitlines()
    stat = run_cmd(["git", "diff", "--shortstat"]).strip()
    ins = int(m.group(1)) if (m := re.search(r'(\d+) insertion', stat)) else 0
    dels = int(m.group(1)) if (m := re.search(r'(\d+) deletion', stat)) else 0
    files = []
    for line in st:
        if len(line) >= 4:
            path = line[3:].strip().strip('"')
            if " -> " in path:
                path = path.split(" -> ")[-1]
            files.append((line[:2].strip() or "M", path))
    return branch, files, len(files), ins, dels

def box_top(title_plain, title_styled, right_plain, right_styled, bw):
    # Total width = 1 (lead space) + bw = 1 + 1('╭') + inner + 1('╮')
    inner = bw - 2
    rem = max(1, inner - 1 - len(title_plain) - len(right_plain) - 1)
    return f" {BRD}╭─{R}{title_styled}{BRD}{'─' * rem}{R}{right_styled}{BRD}─╮{R}"

def box_row(content_styled, content_len, bw):
    inner = bw - 2
    # Inside: 1 space + content + pad -> total = inner
    pad = max(0, inner - 1 - content_len)
    return f" {BRD}│{R} {content_styled}{' ' * pad}{BRD}│{R}"

def box_bot(bw):
    inner = bw - 2
    return f" {BRD}╰{'─' * inner}╯{R}"

sys.stdout.write("\033[?25l")
try:
    while True:
        sz = shutil.get_terminal_size((44, 18))
        cols, rows = sz.columns, sz.lines
        bw = max(24, cols - 2)  # 1 leading space + bw <= cols - 1 (never wraps!)
        inner_max = bw - 4      # max visible text inside box_row
        ports = get_dev_ports()
        branch, files, nfiles, ins, dels = get_git_info()

        lines = []
        # Card 1: LOCALHOST
        rp = f"{len(ports)} live" if ports else "idle"
        rs = f"{GRN}{BOLD}{rp}{R}" if ports else f"{MUT}{rp}{R}"
        lines.append(box_top(" LOCALHOST ", f" {GRN}{BOLD}LOCALHOST{R} ", f" {rp} ", f" {rs} ", bw))
        if ports:
            for port, proc in ports[:3]:
                pstr = f":{port}"
                avail_proc = max(1, inner_max - 2 - len(pstr) - 2)
                pshort = proc[:avail_proc]
                plain = f"● {pstr}  {pshort}"
                styled = f"{GRN}●{R} {WHT}{BOLD}{pstr}{R}  {CYN}{pshort}{R}"
                lines.append(box_row(styled, len(plain), bw))
        else:
            msg = "No dev server listening"[:inner_max]
            lines.append(box_row(f"{MUT}{msg}{R}", len(msg), bw))
        lines.append(box_bot(bw))

        # Card 2: REPO RADAR
        if branch:
            br_short = branch[:max(4, bw - 18)]
            lines.append(box_top(" REPO RADAR ", f" {GLD}{BOLD}REPO RADAR{R} ", f" {br_short} ", f" {PRP}{br_short}{R} ", bw))
            summary_plain = f"{nfiles} files  +{ins} -{dels}"
            if len(summary_plain) > inner_max:
                summary_plain = summary_plain[:inner_max]
                summary_styled = f"{WHT}{summary_plain}{R}"
            else:
                summary_styled = f"{WHT}{nfiles} files{R}  {GRN}+{ins}{R} {RED}-{dels}{R}"
            lines.append(box_row(summary_styled, len(summary_plain), bw))

            avail_rows = max(1, rows - len(lines) - 2)
            if files:
                for code, path in files[:avail_rows]:
                    c = GLD if "M" in code else (GRN if code in ("A", "??") else (RED if "D" in code else CYN))
                    tag = "+" if code in ("A", "??") else ("-" if "D" in code else "M")
                    max_p = max(6, inner_max - 3)
                    short_p = path if len(path) <= max_p else "…" + path[-(max_p - 1):]
                    row_plain = f"{tag}  {short_p}"
                    row_styled = f"{c}{BOLD}{tag}{R}  {WHT}{short_p}{R}"
                    lines.append(box_row(row_styled, len(row_plain), bw))
            else:
                ok = "✓ Working tree clean"[:inner_max]
                lines.append(box_row(f"{GRN}{ok}{R}", len(ok), bw))
            lines.append(box_bot(bw))
        else:
            wname = os.path.basename(ROOT)[:max(4, bw - 18)]
            lines.append(box_top(" WORKSPACE ", f" {GLD}{BOLD}WORKSPACE{R} ", f" {wname} ", f" {CYN}{wname}{R} ", bw))
            msg = "Not a git repository"[:inner_max]
            lines.append(box_row(f"{MUT}{msg}{R}", len(msg), bw))
            lines.append(box_bot(bw))

        out = ["\033[H"]
        for i in range(rows - 1):
            l = lines[i] if i < len(lines) else ""
            out.append(l + "\033[K\n")
        out.append("\033[J")
        sys.stdout.write("".join(out))
        sys.stdout.flush()
        time.sleep(2.0)
finally:
    sys.stdout.write("\033[?25h")
