#!/usr/bin/env python3
"""Clochan - Basalt launcher + single-screen TUI monitor and model control (Textual).

Developed and tested for a local Basalt setup (Ubuntu desktop & CLI-only TTY,
reference system with RTX 5090, multi-model basalt_config.json, compatible with
/tmp/basalt-server.{pid,log}). Online hardware display is vendor-independent via
Basalt /metrics; only the optional offline GPU fallback uses nvidia-smi.
Model loading and unloading use Basalt's POST /v1/load and POST /v1/unload.

Usage:
  python clochan.py                # monitor a running Basalt server
  python clochan.py --launch       # start Basalt detached + monitor
  python clochan.py --url http://127.0.0.1:8080
  python clochan.py --setup        # run the configuration wizard again
"""
import argparse
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.color import Color
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Static

CLOCHAN_VERSION = "0.3.0"

# Honest detection for truecolor vs. 16-color TTY (Ubuntu multi-user.target)
TRUECOLOR = os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit")


def C(true_col: str, tty_col: str) -> str:
    return true_col if TRUECOLOR else tty_col


# ---- Default paths (matching ~/basalt & basalt-ctl.sh) ----
URL_DEFAULT = "http://127.0.0.1:8080"
BASALT_BIN = os.path.expanduser("~/basalt/bin/basalt")
BASALT_CONFIG = os.path.expanduser("~/basalt/basalt_config.json")
MODELS_DIR = os.path.expanduser("~/models")
LAUNCH_LOG = "/tmp/basalt-server.log"
PID_FILE = "/tmp/basalt-server.pid"

CONFIG_DIR = os.path.expanduser("~/.config/clochan")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

Z_EXP, Z_KV, Z_OTH, Z_FREE = "experts", "kv", "other", "free"
TIER_NAME = {0: "VRAM", 1: "peer/PCIe", 2: "CPU·RAM", 3: "SSD"}
TIER_GLYPH = {0: "■", 1: "■", 2: "■", 3: "■"}
USAGE_FIELDS = ("requests", "prompt", "reused", "written", "prompt_ms", "decode_ms")
SPARK = "▁▂▃▄▅▇█"

CFG = {
    "basalt_bin": BASALT_BIN,
    "basalt_config": BASALT_CONFIG,
    "url": URL_DEFAULT,
    "models_dir": MODELS_DIR,
    "theme": "tokyo",
}

THEMES = [
    {"name": "tokyo",    "bg": "#1a1b26", "bar": "#16161e", "border": "#414868", "fg": "#c0caf5", "dim": "#9aa5ce", "acc": "#7aa2f7", "tty_fg": "white", "tty_dim": "bright_black", "tty_acc": "cyan"},
    {"name": "nord",     "bg": "#2e3440", "bar": "#242933", "border": "#4c566a", "fg": "#d8dee9", "dim": "#9aa5ce", "acc": "#88c0d0", "tty_fg": "white", "tty_dim": "bright_black", "tty_acc": "cyan"},
    {"name": "dracula",  "bg": "#282a36", "bar": "#1e2029", "border": "#44475a", "fg": "#f8f8f2", "dim": "#9aa5ce", "acc": "#bd93f9", "tty_fg": "white", "tty_dim": "bright_black", "tty_acc": "magenta"},
    {"name": "gruvbox",  "bg": "#282828", "bar": "#1d2021", "border": "#504945", "fg": "#ebdbb2", "dim": "#a89984", "acc": "#83a598", "tty_fg": "white", "tty_dim": "bright_black", "tty_acc": "green"},
    {"name": "monokai",  "bg": "#272822", "bar": "#1e1f1c", "border": "#49483e", "fg": "#f8f8f2", "dim": "#a6a28c", "acc": "#a6e22e", "tty_fg": "white", "tty_dim": "bright_black", "tty_acc": "green"},
    {"name": "contrast", "bg": "#000000", "bar": "#000000", "border": "#ffffff", "fg": "#ffffff", "dim": "#bdbdbd", "acc": "#00e5ff", "tty_fg": "bright_white", "tty_dim": "white", "tty_acc": "bright_cyan"},
    {"name": "light",    "bg": "#ffffff", "bar": "#eceff4", "border": "#4c566a", "fg": "#111111", "dim": "#555555", "acc": "#0055cc", "tty_fg": "black", "tty_dim": "bright_black", "tty_acc": "blue"},
    {"name": "neon",     "bg": "#0d0221", "bar": "#070114", "border": "#ff2a6d", "fg": "#05d9e8", "dim": "#a599c9", "acc": "#ff2a6d", "tty_fg": "bright_cyan", "tty_dim": "magenta", "tty_acc": "bright_magenta"},
]
THEME_I = 0
FG = C(THEMES[0]["fg"], THEMES[0]["tty_fg"])
DIM = C(THEMES[0]["dim"], THEMES[0]["tty_dim"])
ACC = C(THEMES[0]["acc"], THEMES[0]["tty_acc"])

TIER_COL = {
    0: C("#9ece6a", "green"),
    1: C("#7aa2f7", "blue"),
    2: C("#565f89", "dim white"),
    3: C("#f7768e", "red"),
}
COL = {
    Z_EXP: C("#9ece6a", "green"),
    Z_KV: C("#7aa2f7", "blue"),
    Z_OTH: C("#e0af68", "yellow"),
    Z_FREE: C("#565f89", "white"),
}
MODEL_GLYPH = {
    "loaded": "●",
    "loading": "◐",
    "unloading": "◐",
    "asleep": "☾",
    "parked": "◆",
    "unloaded": "○",
    "failed": "✕",
    "starting": "◌",
    "offline": "○",
}
MODEL_COL = {
    "loaded": C("#9ece6a", "green"),
    "loading": C("#e0af68", "yellow"),
    "unloading": C("#e0af68", "yellow"),
    "asleep": C("#7dcfff", "cyan"),
    "parked": C("#bb9af7", "magenta"),
    "unloaded": C("#565f89", "bright_black"),
    "failed": C("#f7768e", "red"),
    "starting": C("#e0af68", "yellow"),
    "offline": C("#565f89", "bright_black"),
}

MODEL_CONTROL_TIMEOUT = 1800.0   # a cold /v1/load can take minutes; unload is normally quick


# ---- HTTP & API helper functions ----
def _get(url: str, timeout: float = 2.5):
    req = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _decode_json(raw: str, fallback_message: str = "") -> dict:
    raw = (raw or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception:
        return {"error": {"message": raw}}
    if isinstance(data, dict):
        return data
    return {"result": data}


def _post_json(url: str, payload: dict, timeout: float = MODEL_CONTROL_TIMEOUT):
    """POST a JSON object and return (HTTP status, body). HTTP errors are returned for UI handling."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = _decode_json(r.read().decode("utf-8", "replace"))
            return int(r.status), body
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:
            raw = ""
        body = _decode_json(raw)
        if not body:
            body = {"error": {"message": str(e.reason or e)}}
        return int(e.code), body


def _api_error_message(body, code=None) -> str:
    """Extract a readable error message from a Basalt control response."""
    msg = ""
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("type") or ""
        elif err:
            msg = str(err)
        if not msg:
            msg = body.get("message") or body.get("status") or ""
    elif isinstance(body, str):
        msg = body.strip()
    elif body:
        msg = str(body)
    msg = str(msg).strip()
    if not msg and code is not None:
        msg = f"HTTP {code}"
    return msg


def _fetch_snapshot(url: str):
    base = url.rstrip("/")
    metrics = _get(base + "/metrics", timeout=2.5)
    try:
        health_data = _get(base + "/health", timeout=1.5)
    except Exception:
        health_data = {}
    return metrics, health_data


def _extract_port(url: str) -> int:
    parsed = urllib.parse.urlparse(url)
    if parsed.port:
        return parsed.port
    return 443 if parsed.scheme == "https" else 80


def health(url: str) -> dict:
    try:
        return _get(url.rstrip("/") + "/health", timeout=1.2)
    except Exception:
        return {}


def server_reachable(url: str) -> bool:
    try:
        _get(url.rstrip("/") + "/health", timeout=1.0)
        return True
    except Exception:
        return False


def server_ready(url: str) -> bool:
    return bool(health(url).get("loaded"))


# ---- Process & PID management (compatible with basalt-ctl.sh) ----
def _pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def _read_pid_file():
    try:
        with open(PID_FILE) as f:
            pid = int(f.read().strip())
        return pid if _pid_alive(pid) else None
    except Exception:
        return None


def _write_pid_file(pid: int):
    try:
        with open(PID_FILE, "w") as f:
            f.write(str(pid))
    except Exception:
        pass


def _clear_pid_file():
    try:
        if os.path.exists(PID_FILE):
            os.remove(PID_FILE)
    except Exception:
        pass


def _port_pid(port: int = 8080):
    """Find the PID of the process listening on `port` (ss -> lsof -> PID file)."""
    try:
        out = subprocess.run(["ss", "-ltnp"], capture_output=True, text=True, timeout=2).stdout
        for line in out.splitlines():
            if f":{port} " in line or line.rstrip().endswith(f":{port}"):
                m = re.search(r"pid=(\d+)", line)
                if m:
                    return int(m.group(1))
    except Exception:
        pass
    try:
        out = subprocess.run(["lsof", "-ti", f"tcp:{port}"], capture_output=True,
                             text=True, timeout=2).stdout.strip()
        if out:
            return int(out.splitlines()[0])
    except Exception:
        pass
    return _read_pid_file()


def _configured_model_names() -> list[str]:
    """Read model names (alias/name/id) from basalt_config.json (if present)."""
    try:
        with open(CFG["basalt_config"]) as f:
            data = json.load(f)
        models = data.get("models")
        if isinstance(models, list):
            return [
                m.get("alias") or m.get("name") or m.get("id")
                for m in models
                if isinstance(m, dict) and (m.get("alias") or m.get("name") or m.get("id"))
            ]
        if isinstance(models, dict):
            return list(models.keys())
    except Exception:
        pass
    return []


# ---- Local hardware fallback (when Basalt is stopped or booting) ----
def _collect_local_hw(models_dir: str) -> dict:
    info = {"gpus": [], "ram_total": 0, "ram_used": 0, "ram_avail": 0, "disk": None}
    # RAM from /proc/meminfo
    try:
        mem = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                mem[k.strip()] = int(v.strip().split()[0]) * 1024
        total = mem.get("MemTotal", 0)
        avail = mem.get("MemAvailable", 0)
        info["ram_total"] = total
        info["ram_avail"] = avail
        info["ram_used"] = max(0, total - avail)
    except Exception:
        pass

    # NVMe / SSD space in the model directory
    try:
        target = models_dir if os.path.isdir(models_dir) else os.path.expanduser("~")
        du = shutil.disk_usage(target)
        info["disk"] = {"path": target, "total": du.total, "used": du.used, "free": du.free}
    except Exception:
        pass

    # nvidia-smi fallback
    try:
        out = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=index,name,memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw,power.limit",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True, text=True, timeout=1.5,
        ).stdout.strip()
        for line in out.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 8:
                info["gpus"].append({
                    "index": int(parts[0]),
                    "name": parts[1],
                    "mem_used": int(float(parts[2]) * 1024 * 1024),
                    "mem_total": int(float(parts[3]) * 1024 * 1024),
                    "util": int(float(parts[4])),
                    "temp": int(float(parts[5])),
                    "power": float(parts[6]),
                    "power_limit": float(parts[7]),
                })
    except Exception:
        pass
    return info


# ---- Formatting helpers ----
def _model_name(m, h):
    eng = m.get("engine") or {}
    if eng.get("model"):
        return eng["model"]
    ms = m.get("models") or []
    for row in ms:
        if isinstance(row, dict) and _model_status_raw(row) in ("loaded", "loading"):
            return _model_key(row)
    if h.get("model"):
        return h["model"]
    if ms and isinstance(ms[0], dict):
        return _model_key(ms[0])
    return "?"


def _gpu_mem_zones(g):
    parts = g.get("vram_parts") or {}
    return g.get("mem_total") or 0, [
        (Z_EXP, parts.get("experts") or 0),
        (Z_KV, parts.get("kv") or 0),
        (Z_OTH, parts.get("other") or 0),
    ]


def _ram_zones(hw):
    parts = hw.get("ram_parts") or {}
    return hw.get("ram_total") or 0, [
        (Z_EXP, parts.get("experts") or 0),
        (Z_KV, parts.get("page_cache") or 0),
        (Z_OTH, parts.get("other") or 0),
    ]


def _fi(n):
    try:
        return f"{int(n):,}"
    except Exception:
        return "-"


def _gib(b):
    try:
        return f"{b / 2 ** 30:.1f}G"
    except Exception:
        return "-"


def _f1(n):
    try:
        return f"{float(n):.1f}"
    except Exception:
        return "-"


def _uptime_str(m):
    t = (m.get("totals") or {}).get("since")
    if not t:
        return "-"
    sec = max(0, time.time() - t)
    d, rem = divmod(int(sec), 86400)
    h, rem = divmod(rem, 3600)
    mn, _ = divmod(rem, 60)
    return (f"{d}d " if d else "") + f"{h}h {mn}m"


def _expert_map(m):
    em = m.get("experts_map") or {}
    return em.get("tier") or [], em.get("routed") or []


def short_name(n):
    return (n or "gpu").replace("NVIDIA GeForce ", "").replace("NVIDIA ", "")


def _clip(s, width: int) -> str:
    """Collapse whitespace and shorten a string with an ellipsis to at most `width` chars."""
    s = " ".join(str(s if s is not None else "").split())
    if width <= 1:
        return s[:1]
    return s if len(s) <= width else s[:width - 1] + "…"


def _fmt_context(n) -> str:
    try:
        n = int(n)
    except Exception:
        return "-"
    if n <= 0:
        return "-"
    return f"{n / 1_048_576:.1f}M" if n >= 1_000_000 else f"{n / 1000:.0f}K"


def _model_ctx(m) -> int | None:
    n = m.get("context_length")
    if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
        n = (m.get("meta") or {}).get("n_ctx") if isinstance(m.get("meta"), dict) else None
    return n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else None


def _model_status_raw(m) -> str:
    st = m.get("status")
    val = st.get("value") if isinstance(st, dict) else st
    val = str(val or "unknown").lower()
    return val or "unknown"


def _model_failed_reason(m) -> str:
    st = m.get("status")
    if isinstance(st, dict) and st.get("error"):
        return str(st["error"])
    return ""


def _model_status(m) -> str:
    """Normalized display state for a Basalt model row."""
    raw = _model_status_raw(m)
    if raw == "unloaded" and isinstance(m.get("parked_mib"), (int, float)):
        return "parked"
    if raw == "loaded" and m.get("asleep") is True:
        return "asleep"
    return raw


def _model_gpu_label(m) -> str:
    b = m.get("basalt") or {}
    if not isinstance(b, dict):
        return ""
    ids = b.get("gpu_ids")
    if isinstance(ids, list) and ids:
        return "GPU" + ",".join(str(i) for i in ids)
    ng = b.get("gpus")
    if isinstance(ng, int) and not isinstance(ng, bool) and ng > 0:
        return f"{ng} GPU"
    return ""


def _model_key(m) -> str:
    """Stable display/API key of a Basalt model row."""
    return str(m.get("id") or m.get("alias") or m.get("name") or "?")


def _fmt_mib(v) -> str:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return "-"
    return f"{n / 1024:.1f}G" if n >= 1024 else f"{n:.0f}M"


def _hex(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _lerp(a, b, t):
    ra, ga, ba = _hex(a)
    rb, gb, bb = _hex(b)
    return f"#{int(ra + (rb - ra) * t):02x}{int(ga + (gb - ga) * t):02x}{int(ba + (bb - ba) * t):02x}"


def _shade(base, t):
    t = max(0.0, min(1.0, t))
    light = _lerp(base, "#c0caf5", 0.55)
    dark = _lerp(base, "#16161e", 0.55)
    return _lerp(light, dark, t)


def area_chart(vals, width, height, color):
    """btop-like area chart (right-aligned, newest values on the right)."""
    vals = [float(v) for v in vals if isinstance(v, (int, float))][-width:]
    t = Text()
    if not vals:
        t.append("  (no data yet)", style=DIM)
        return t
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or 1.0
    grid = [[" "] * width for _ in range(height)]
    offset = width - len(vals)
    for idx, v in enumerate(vals):
        x = offset + idx
        h = 1 if (hi == 0 and lo == 0) else int((v - lo) / rng * (height - 1)) + 1
        for y in range(h):
            grid[height - 1 - y][x] = "█"
    for y, row in enumerate(grid):
        if y:
            t.append("\n")
        t.append("".join(row), style=color)
    return t


def mem_line(label, total, zones, used, width=30, base=None):
    base = base or C("#7aa2f7", "blue")
    t = Text()
    t.append(f"{label:<12}  ", style=f"bold {FG}")
    used_cells = min(width, max(0, int(round((used / total) * width)))) if total else 0
    for x in range(width):
        if x < used_cells:
            tt = 1 - (x / used_cells) if used_cells else 0
            t.append("█", style=_shade(base, tt) if (TRUECOLOR and base.startswith("#")) else base)
        else:
            t.append("░", style=DIM)
    t.append(f" {_gib(used)}", style=f"bold {FG}")
    t.append(" / ", style=DIM)
    t.append(f"{_gib(total)}  ", style=DIM)
    pct = min(100, int(used / total * 100)) if total else 0
    t.append(f"{pct}%", style=f"bold {C('#bb9af7', 'magenta')}")
    return t


def ctx_line(ptok, maxtok, width=20, base=None):
    base = base or C("#9ece6a", "green")
    t = Text()
    t.append("context  ", style=f"bold {FG}")
    frac = min(1.0, max(0.0, (ptok / maxtok))) if maxtok else 0.0
    used = int(round(frac * width))
    for x in range(width):
        if x < used:
            tt = 1 - (x / used) if used else 0
            t.append("█", style=_shade(base, tt) if (TRUECOLOR and base.startswith("#")) else base)
        else:
            t.append("░", style=DIM)
    max_s = f"{maxtok / 1_048_576:.1f}M" if maxtok >= 1_000_000 else f"{maxtok / 1000:.0f}K"
    t.append(f" {ptok / 1000:.1f}K / {max_s}", style=DIM)
    t.append(f" · {int(frac * 100)}%\n", style=f"bold {C('#bb9af7', 'magenta')}")
    return t


def expert_map_text(m, cols=64):
    tiers, _ = _expert_map(m)
    t = Text()
    if not tiers:
        t.append("(no expert map available)", style=DIM)
        return t
    for i, tier in enumerate(tiers):
        if i and i % cols == 0:
            t.append("\n")
        t.append(TIER_GLYPH.get(tier, "●"), style=TIER_COL.get(tier, C("#ffffff", "white")))
    return t


# ---- SQLite usage accounting ----
def _usage_db():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    con = sqlite3.connect(os.path.join(CONFIG_DIR, "usage.db"))
    con.execute(
        "CREATE TABLE IF NOT EXISTS usage("
        "ts REAL, day TEXT, requests INTEGER, prompt INTEGER, reused INTEGER,"
        "written INTEGER, prompt_ms REAL, decode_ms REAL)"
    )
    con.commit()
    return con


def _usage_write(delta: dict):
    if not delta:
        return
    con = _usage_db()
    try:
        con.execute(
            "INSERT INTO usage(ts,day,requests,prompt,reused,written,prompt_ms,decode_ms)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (
                time.time(),
                time.strftime("%Y-%m-%d"),
                int(delta.get("requests", 0)),
                int(delta.get("prompt", 0)),
                int(delta.get("reused", 0)),
                int(delta.get("written", 0)),
                float(delta.get("prompt_ms", 0.0)),
                float(delta.get("decode_ms", 0.0)),
            ),
        )
        con.commit()
    finally:
        con.close()


# ---- Configuration & launcher ----
def load_config() -> dict:
    try:
        with open(CONFIG_PATH) as f:
            return json.load(f)
    except Exception:
        return {}


def save_config():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        json.dump(CFG, f, indent=2)


def first_run_wizard():
    print("=== Clochan Setup ===")
    print(f"Settings are saved to {CONFIG_PATH}.")
    for key, prompt in (
        ("basalt_bin", "Basalt Binary"),
        ("basalt_config", "Basalt Config"),
        ("url", "Basalt URL"),
        ("models_dir", "Models folder (for NVMe display)"),
    ):
        val = input(f"{prompt} [{CFG[key]}]: ").strip()
        if val:
            CFG[key] = os.path.expanduser(val)
    save_config()


def launch_basalt():
    """Start Basalt detached and sync /tmp/basalt-server.pid."""
    port = _extract_port(CFG["url"])
    existing_pid = _port_pid(port)
    if existing_pid or server_reachable(CFG["url"]):
        return None, f"Basalt is already running (PID {existing_pid or '?'})"

    if not os.path.isfile(CFG["basalt_bin"]) or not os.access(CFG["basalt_bin"], os.X_OK):
        return None, f"Binary not found or not executable: {CFG['basalt_bin']}"
    if not os.path.isfile(CFG["basalt_config"]):
        return None, f"Config not found: {CFG['basalt_config']}"

    log_dir = os.path.dirname(LAUNCH_LOG)
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)

    cwd = os.path.dirname(CFG["basalt_config"]) or os.path.expanduser("~/basalt")
    if not os.path.isdir(cwd):
        cwd = None

    with open(LAUNCH_LOG, "ab") as log:
        proc = subprocess.Popen(
            [CFG["basalt_bin"], "serve", "--config", CFG["basalt_config"]],
            stdout=log,
            stderr=log,
            cwd=cwd,
            start_new_session=True,
        )
    _write_pid_file(proc.pid)
    return proc, None


def wait_ready(url: str, timeout: int = 120) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if server_ready(url):
            return True
        time.sleep(1.0)
    return False


def apply_theme(app):
    global FG, DIM, ACC
    th = THEMES[THEME_I]
    FG = C(th["fg"], th["tty_fg"])
    DIM = C(th["dim"], th["tty_dim"])
    ACC = C(th["acc"], th["tty_acc"])
    CFG["theme"] = th["name"]
    try:
        bg = Color.parse(th["bg"])
        bar = Color.parse(th["bar"])
        border = Color.parse(th["border"])
        fg = Color.parse(th["fg"])
        acc = Color.parse(th["acc"])
        app.screen.styles.background = bg
        for w in getattr(app, "panels", []):
            w.styles.border = ("round", border)
            w.styles.border_title_color = acc
        for bar_id in ("#head", "#foot"):
            w = app.query_one(bar_id)
            w.styles.background = bar
            w.styles.color = fg
        for box_id in ("#dialog-box", "#usage-box", "#logs-box", "#models-box", "#confirm-box"):
            w = app.query_one(box_id)
            w.styles.background = bg
            w.styles.border = ("round", acc)
    except Exception:
        pass
    if hasattr(app, "_update_foot"):
        app._update_foot()
    return th["name"]


# ---- Textual TUI app ----
class Clochan(App):
    CSS = """
    Screen { background: #1a1b26; layers: base overlay; }
    #head { dock: top; background: #16161e; color: #c0caf5; padding: 0 2; height: 2; }
    #foot { dock: bottom; background: #16161e; color: #c0caf5; padding: 0 2; height: 1; }
    #scroll { height: 1fr; width: 100%; }
    #body { width: 100%; height: auto; }
    .col { width: 1fr; height: auto; }
    .panel { border: round #414868; border-title-color: #7aa2f7;
             border-title-style: bold; padding: 0 1; margin: 0 1 1 1;
             height: auto; width: 100%; }
    Static { height: auto; }
    .overlay { layer: overlay; display: none; position: absolute; width: 100%; height: 100%;
               align: center middle; background: rgba(0, 0, 0, 0.55); }
    .overlay.on { display: block; }
    #dialog-box { width: 64; height: auto; border: round #7aa2f7;
                  background: #1a1b26; padding: 1 2; }
    #dialog-btns { height: auto; width: 100%; align: center middle; margin-top: 1; }
    #usage-box { width: 82; height: auto; max-height: 90%; border: round #7aa2f7;
                 background: #1a1b26; padding: 1 2; }
    #logs-box { width: 92%; height: 85%; border: round #7aa2f7;
                background: #1a1b26; padding: 1 2; }
    #logs-scroll { height: 1fr; }
    #models-box { width: 92%; height: 85%; border: round #7aa2f7;
                 background: #1a1b26; padding: 1 2; }
    #models-scroll { height: 1fr; }
    #confirm-box { width: 72; height: auto; border: round #7aa2f7;
                   background: #1a1b26; padding: 1 2; }
    #confirm-btns { height: auto; width: 100%; align: center middle; margin-top: 1; }
    """
    BINDINGS = [
        ("q", "quit", "Quit"),
        ("t", "theme", "Theme"),
        ("l", "launch", "Launch"),
        ("k", "stop", "Stop"),
        ("m", "models", "Models"),
        ("u", "usage", "Usage"),
        ("g", "logs", "Logs"),
        ("r", "refresh", "Refresh"),
        Binding("up", "model_prev", "", show=False, priority=True),
        Binding("down", "model_next", "", show=False, priority=True),
        Binding("enter", "model_load", "", show=False),
        Binding("x", "model_unload", "", show=False),
        ("left", "nav_left", ""),
        ("right", "nav_right", ""),
        ("escape", "dismiss_overlays", ""),
    ]

    def __init__(self, url: str, **kw):
        super().__init__(**kw)
        self.url = url
        self.port = _extract_port(url)
        self.proc = None
        self.ext_pid = None
        self.basalt_ver = None
        self.active_model = None
        self._ready_notified = False
        self._cur_totals = None
        self._last_totals = None
        self._app_start = time.time()
        self.two = False
        self.models = []
        self.selected_model = None
        self._model_active = None
        self._models_online = False
        self._model_live = {}
        self._model_swap = None
        self._model_startup = None
        self._model_engine = {}
        self._model_health = {}
        self._model_pending = None
        self._model_error = None
        self._confirm_action = None
        self._confirm_model = None
        self._confirm_title = ""
        self._confirm_message = ""

    def _title_text(self) -> Text:
        t = Text()
        t.append(f"clochan v{CLOCHAN_VERSION}", style=f"bold {ACC}")
        v = self.basalt_ver
        t.append(f"  ·  BASALT v{v}" if v else "  ·  BASALT", style=f"bold {FG}")
        if self.active_model:
            t.append(f"  ·  {self.active_model}", style=C("#9ece6a", "green"))
        t.append(f"  ({self.url})", style=DIM)
        return t

    def _update_foot(self):
        t = Text()
        t.append("[q] Quit  [t] Theme (", style=DIM)
        t.append(THEMES[THEME_I]["name"], style=ACC)
        t.append(")  [l] Launch  [k] Stop  [m] Models  [u] Usage  [g] Logs  [r] Refresh", style=DIM)
        try:
            self.query_one("#foot").update(t)
        except Exception:
            pass

    def compose(self) -> ComposeResult:
        try:
            w0 = os.get_terminal_size().columns
        except Exception:
            w0 = 80
        self.two = w0 >= 110

        def panel(pid, title):
            w = Static("", id=pid, classes="panel")
            w.border_title = title
            return w

        with Horizontal(id="head"):
            yield Static(self._title_text(), id="title")

        with VerticalScroll(id="scroll"):
            yield panel("p-models", "MODELS")
            if self.two:
                with Horizontal(id="body"):
                    with Vertical(classes="col"):
                        yield panel("p-over", "OVERVIEW")
                        yield panel("p-slot", "SLOT")
                        yield panel("p-mem", "MEMORY")
                        yield panel("p-gpu", "HARDWARE")
                        yield panel("p-req", "REQUESTS")
                    with Vertical(classes="col"):
                        yield panel("p-exp", "EXPERTS")
                        yield panel("p-map", "EXPERT MAP")
                        yield panel("p-ram", "RAM & NVMe")
                        yield panel("p-hist", "GRAPHS")
                        yield panel("p-tot", "TOTALS")
            else:
                with Vertical(id="body"):
                    yield panel("p-over", "OVERVIEW")
                    yield panel("p-slot", "SLOT")
                    yield panel("p-mem", "MEMORY")
                    yield panel("p-exp", "EXPERTS")
                    yield panel("p-gpu", "HARDWARE")
                    yield panel("p-ram", "RAM & NVMe")
                    yield panel("p-req", "REQUESTS")
                    yield panel("p-map", "EXPERT MAP")
                    yield panel("p-hist", "GRAPHS")
                    yield panel("p-tot", "TOTALS")

        with Vertical(id="dialog", classes="overlay"):
            with Vertical(id="dialog-box"):
                yield Static("", id="dialog-msg")
                with Horizontal(id="dialog-btns"):
                    yield Button("Leave running", id="leave", variant="primary")
                    yield Button("Stop Basalt", id="stop", variant="error")

        with Vertical(id="usage", classes="overlay"):
            with Vertical(id="usage-box"):
                yield Static("", id="usage-body")

        with Vertical(id="logs", classes="overlay"):
            with Vertical(id="logs-box"):
                with VerticalScroll(id="logs-scroll"):
                    yield Static("", id="logs-body")

        with Vertical(id="models", classes="overlay"):
            with Vertical(id="models-box"):
                with VerticalScroll(id="models-scroll"):
                    yield Static("", id="models-body")

        with Vertical(id="confirm", classes="overlay"):
            with Vertical(id="confirm-box"):
                yield Static("", id="confirm-msg")
                with Horizontal(id="confirm-btns"):
                    yield Button("Cancel", id="confirm-no", variant="primary")
                    yield Button("Confirm", id="confirm-yes", variant="error")

        yield Static("", id="foot")

    def on_mount(self):
        ids = {
            "MODELS": "#p-models", "OVERVIEW": "#p-over", "MEMORY": "#p-mem",
            "HARDWARE": "#p-gpu", "REQUESTS": "#p-req", "EXPERTS": "#p-exp",
            "EXPERT MAP": "#p-map", "RAM": "#p-ram", "GRAPHS": "#p-hist",
            "TOTALS": "#p-tot", "SLOT": "#p-slot",
        }
        self.p = {k: self.query_one(v) for k, v in ids.items()}
        self.panels = list(self.p.values())
        apply_theme(self)
        if self.proc is None:
            self.ext_pid = _port_pid(self.port)
        self.set_interval(1.0, self.poll)
        self.set_interval(15.0, self._flush_usage)
        self._refresh_model_views()
        self.poll()

    # ---- Overlay helpers ----
    def _overlay_open(self, oid: str) -> bool:
        try:
            return "on" in (self.query_one(oid).classes or [])
        except Exception:
            return False

    def _close_overlay(self, oid: str):
        try:
            self.query_one(oid).remove_class("on")
        except Exception:
            pass

    def _any_overlay_open(self) -> bool:
        for oid in ("#dialog", "#usage", "#logs", "#models", "#confirm"):
            if self._overlay_open(oid):
                return True
        return False

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # Model navigation/control keys only apply while the Models manager is open.
        # Disabling them elsewhere lets arrows scroll the main page and Enter reach
        # focused dialog/confirmation buttons.
        if action in ("model_prev", "model_next", "model_load", "model_unload"):
            return self._overlay_open("#models") and not self._overlay_open("#confirm")
        return True

    def action_dismiss_overlays(self):
        if self._overlay_open("#confirm"):
            self._close_confirmation()
            return
        for oid in ("#dialog", "#usage", "#logs", "#models"):
            self._close_overlay(oid)
        try:
            self.set_focus(None)
        except Exception:
            pass
        self._refresh_model_views()

    # ---- Model management ----
    def _model_display_rows(self) -> list[dict]:
        if self._models_online:
            return self.models
        return [
            {"id": name, "status": {"value": "offline"}}
            for name in _configured_model_names()
        ]

    def _model_display_ids(self) -> list[str]:
        return [_model_key(m) for m in self._model_display_rows()]

    def _preferred_active_id(self) -> str | None:
        for m in self.models:
            if _model_status_raw(m) == "loaded" and m.get("asleep") is not True:
                return _model_key(m)
        for m in self.models:
            if _model_status_raw(m) == "loaded":
                return _model_key(m)
        return self._model_active

    def _model_row_status(self, m) -> str:
        state = _model_status(m)
        pending = self._model_pending
        if pending and pending.get("model") == _model_key(m):
            action = pending.get("action")
            if action == "load" and state not in ("loaded", "loading"):
                return "loading"
            if action == "unload" and state in ("loaded", "asleep", "parked"):
                return "unloading"
        return state

    def _model_progress(self, m) -> str:
        name = _model_key(m)
        swap = self._model_swap if isinstance(self._model_swap, dict) else {}
        target = swap.get("to")
        loading_name = self._model_health.get("model")
        pct = None
        if self._model_health.get("loading") and (name in (loading_name, target) or not loading_name):
            pct = self._model_health.get("percent")
        live_load = self._model_live.get("load")
        if pct is None and isinstance(live_load, dict) and name in (loading_name, target):
            pct = live_load.get("percent")
        if isinstance(pct, (int, float)) and not isinstance(pct, bool):
            return f"{pct:.0f}%"
        if isinstance(live_load, dict) and name in (loading_name, target):
            gib = live_load.get("gib")
            if isinstance(gib, (int, float)) and not isinstance(gib, bool):
                return f"{gib:.1f}G"
        return ""

    def _model_swap_text(self) -> str:
        swap = self._model_swap
        if not isinstance(swap, dict) or not swap:
            return ""
        frm = swap.get("from") or "?"
        to = swap.get("to") or "?"
        phase = swap.get("phase") or "-"
        elapsed = _f1(swap.get("elapsed_s")) + "s"
        txt = f"{frm} → {to}  phase {phase}  {elapsed}"
        waiting = swap.get("waiting")
        if isinstance(waiting, int) and waiting:
            txt += f"  waiting {waiting}"
        return txt

    def _model_pending_text(self) -> Text:
        p = self._model_pending
        t = Text()
        if not p:
            return t
        elapsed = max(0, int(time.monotonic() - p.get("started", time.monotonic())))
        t.append("PENDING  ", style=f"bold {C('#e0af68', 'yellow')}")
        t.append(f"{str(p.get('action', '')).upper()} {p.get('model', '?')}", style=f"bold {FG}")
        t.append(f"  {elapsed}s", style=DIM)
        return t

    def _model_row_text(self, m, width: int, selected: bool = False) -> Text:
        name = _model_key(m)
        state = self._model_row_status(m)
        col = MODEL_COL.get(state, FG)
        glyph = MODEL_GLYPH.get(state, "·")
        ctx = _model_ctx(m)
        ctx_s = _fmt_context(ctx) if ctx else "-"
        gpu_s = _model_gpu_label(m) or "-"

        fixed = 2 + 2 + 11 + 8 + 8
        name_w = max(10, min(28, width - fixed - 8))
        info_w = max(0, width - fixed - name_w)

        t = Text()
        if selected:
            t.append("▶ ", style=f"bold {ACC}")
        else:
            t.append("  ", style=DIM)
        t.append(glyph + " ", style=f"bold {col}")
        t.append(f"{_clip(state, 10):<11}", style=f"bold {col}")
        t.append(f"{_clip(name, name_w):<{name_w}}", style=f"bold {FG}" if state in ("loaded", "asleep") else FG)
        t.append(f"{ctx_s:>7} ", style=DIM)
        t.append(f"{gpu_s:<8}", style=DIM)

        info_parts: list[str] = []
        if state == "loading":
            prog = self._model_progress(m)
            if prog:
                info_parts.append(prog)
        if state == "parked" and m.get("parked_mib") is not None:
            info_parts.append(f"parked {_fmt_mib(m.get('parked_mib'))}")
        running, queued = m.get("running"), m.get("queued")
        if isinstance(running, int) and running:
            info_parts.append(f"run {running}")
        if isinstance(queued, int) and queued:
            info_parts.append(f"q {queued}")
        if running is None and self._model_active == name and not self._model_pending:
            st0 = str(self._model_live.get("state", "")).lower()
            if st0 in ("reading", "generating"):
                info_parts.append(st0)
            live_q = self._model_live.get("queued")
            if isinstance(live_q, int) and live_q:
                info_parts.append(f"q {live_q}")
        reason = _model_failed_reason(m)
        if reason:
            info_parts.append(f"error: {reason}")

        if info_w > 0 and info_parts:
            info = _clip("  ".join(info_parts), info_w)
            style = C("#f7768e", "red") if state == "failed" else DIM
            t.append(" " + info, style=style)
        return t

    def _models_panel_text(self) -> Text:
        width = max(40, (self.screen.size.width or 80) - 8)
        rows = self._model_display_rows()
        t = Text()
        if not self._models_online:
            t.append("BASALT OFFLINE", style=f"bold {C('#f7768e', 'red')}")
            t.append("  ·  model control unavailable until the server answers\n", style=DIM)
        else:
            swap_s = self._model_swap_text()
            startup = self._model_startup if isinstance(self._model_startup, dict) else {}
            if swap_s:
                t.append("SWAP  ", style=f"bold {C('#e0af68', 'yellow')}")
                t.append(swap_s + "\n", style=FG)
            if startup and startup.get("state") != "ready":
                t.append(
                    f"STARTUP  {startup.get('state', '-')}  {startup.get('checked', '-')}/{startup.get('total', '-')}\n",
                    style=C("#e0af68", "yellow"),
                )
            if self._model_error:
                t.append(f"ERROR  {_clip(self._model_error, width)}\n", style=C("#f7768e", "red"))
        if self._model_pending:
            ptxt = self._model_pending_text()
            ptxt.append("\n")
            t.append_text(ptxt)

        if not rows:
            t.append("No models reported by Basalt." if self._models_online else "No configured model names found.", style=DIM)
            return t

        for m in rows:
            if t:
                t.append("\n")
            t.append_text(self._model_row_text(m, width, selected=(_model_key(m) == self.selected_model)))
        return t

    def _models_overlay_text(self) -> Text:
        W = self.screen.size.width or 80
        width = max(42, int(W * 0.92) - 8)
        rows = self._model_display_rows()
        t = Text()
        t.append("MODELS", style=f"bold {ACC}")
        t.append(f"  ·  {self.url}\n\n", style=DIM)
        if not self._models_online:
            t.append("Basalt is offline: load/switch/unload controls are unavailable.\n", style=C("#f7768e", "red"))
        else:
            active = self._preferred_active_id() or "-"
            t.append("active  ", style=DIM)
            t.append(active, style=f"bold {C('#9ece6a', 'green')}")
            pending = self._model_pending_text()
            if self._model_pending:
                t.append("   ·   ")
                t.append_text(pending)
            t.append("\n", style=FG)
            swap_s = self._model_swap_text()
            if swap_s:
                t.append("swap    ", style=DIM)
                t.append(swap_s + "\n", style=C("#e0af68", "yellow"))
            startup = self._model_startup if isinstance(self._model_startup, dict) else {}
            if startup:
                parts = [f"state {startup.get('state', '-')}"]
                if startup.get("total") is not None:
                    parts.append(f"checked {startup.get('checked', '-')}/{startup.get('total', '-')}")
                failed = startup.get("failed") or []
                if failed:
                    parts.append(f"failed {len(failed)}")
                t.append("startup ", style=DIM)
                col = C("#9ece6a", "green") if startup.get("state") == "ready" else C("#e0af68", "yellow")
                t.append("  ".join(parts) + "\n", style=col)
            if self._model_error:
                t.append("error   ", style=f"bold {C('#f7768e', 'red')}")
                t.append(_clip(self._model_error, max(12, width - 8)) + "\n", style=C("#f7768e", "red"))
            t.append("\n")

        if rows:
            fixed = 2 + 2 + 11 + 8 + 8
            name_w = max(10, min(28, width - fixed - 8))
            header = Text()
            header.append(
                "    " + f"{'STATE':<11}{'MODEL':<{name_w}}{'CTX':>7} {'GPU':<8}INFO\n",
                style=DIM,
            )
            t.append_text(header)
            for m in rows:
                t.append_text(self._model_row_text(m, width, selected=(_model_key(m) == self.selected_model)))
                t.append("\n")
        else:
            t.append("No models reported.\n", style=DIM)

        t.append("\n")
        if self._models_online and self.selected_model:
            row = next((m for m in rows if _model_key(m) == self.selected_model), None)
            state = self._model_row_status(row) if row else "unknown"
            t.append("selected  ", style=DIM)
            t.append(f"{self.selected_model} ({state})\n", style=f"bold {FG}")
            if self._model_pending:
                t.append("Wait for the pending model action to finish before starting another one.\n", style=C("#e0af68", "yellow"))
            else:
                actions = []
                if state == "asleep":
                    actions.append("[Enter] wake")
                elif state in ("parked", "unloaded"):
                    actions.append("[Enter] load")
                elif state == "failed":
                    reason = _model_failed_reason(row) if row else ""
                    if reason:
                        t.append(
                            f"failed model cannot be loaded while it reports an error: "
                            f"{_clip(reason, max(12, width - 45))}\n",
                            style=C("#f7768e", "red"),
                        )
                    else:
                        actions.append("[Enter] retry load")
                elif state in ("loading", "unloading", "starting"):
                    t.append("model is in transition — wait for it to settle\n", style=C("#e0af68", "yellow"))
                elif state == "loaded":
                    actions.append("already loaded")
                if state in ("loaded", "asleep", "parked"):
                    actions.append("[x] unload")
                if actions:
                    t.append("   ·   ".join(actions) + "\n", style=FG)
        t.append("\n[↑/↓] select  [Enter] load/switch  [x] unload  [Esc / m] close", style=DIM)
        return t

    def _refresh_model_views(self):
        try:
            self.query_one("#p-models").update(self._models_panel_text())
        except Exception:
            pass
        if self._overlay_open("#models"):
            try:
                self.query_one("#models-body").update(self._models_overlay_text())
            except Exception:
                pass

    def _refresh_confirm_overlay(self):
        try:
            t = Text()
            if self._confirm_title:
                t.append(self._confirm_title + "\n\n", style=f"bold {ACC}")
            t.append(self._confirm_message, style=FG)
            self.query_one("#confirm-msg").update(t)
        except Exception:
            pass

    def _ask_confirmation(self, action: str, model: str, title: str, message: str):
        self._confirm_action = action
        self._confirm_model = model
        self._confirm_title = title
        self._confirm_message = message
        self._refresh_confirm_overlay()
        self.query_one("#confirm").add_class("on")
        self.query_one("#confirm-no").focus()

    def _close_confirmation(self):
        self._close_overlay("#confirm")
        self._confirm_action = None
        self._confirm_model = None
        self._confirm_title = ""
        self._confirm_message = ""
        try:
            self.set_focus(None)
        except Exception:
            pass

    def _focus_confirm_btn(self, step):
        btns = [self.query_one("#confirm-no"), self.query_one("#confirm-yes")]
        cur = self.focused
        i = btns.index(cur) if cur in btns else 0
        btns[(i + step) % len(btns)].focus()

    def _start_model_control(self, action: str, name: str):
        if self._model_pending is not None:
            self.notify("A model control action is already in progress", severity="warning")
            return
        if not self._models_online:
            self.notify("Basalt is offline; model control is unavailable", severity="error")
            return
        endpoint = "load" if action == "load" else "unload"
        self._model_error = None
        self._model_pending = {
            "action": action,
            "model": name,
            "endpoint": endpoint,
            "started": time.monotonic(),
        }
        self.selected_model = name
        self._refresh_model_views()
        threading.Thread(
            target=self._model_control_worker,
            args=(action, name),
            daemon=True,
            name=f"clochan-model-{action}",
        ).start()

    def _model_control_worker(self, action: str, name: str):
        endpoint = "load" if action == "load" else "unload"
        code, body, error = None, None, None
        try:
            code, body = _post_json(
                self.url.rstrip("/") + f"/v1/{endpoint}",
                {"model": name},
            )
        except Exception as e:
            error = str(e)
        try:
            self.call_from_thread(self._model_control_done, action, name, code, body, error)
        except Exception:
            pass

    def _format_model_control_error(self, action: str, name: str, code, body, error) -> str:
        if error is not None:
            return f"Cannot reach Basalt—{error}"
        msg = _api_error_message(body, code)
        if code == 404:
            return f"Model '{name}' not found"
        if code == 409:
            return f"Model '{name}' is busy—{msg}"
        if code == 415:
            return "Basalt rejected the JSON request body (HTTP 415)"
        if code == 503:
            return f"Basalt refused to {action} '{name}'—{msg}"
        return f"{action.capitalize()} failed (HTTP {code})—{msg}"

    def _model_control_done(self, action: str, name: str, code, body, error):
        pending = self._model_pending
        if pending and pending.get("action") == action and pending.get("model") == name:
            self._model_pending = None
        if error is not None or code != 200:
            msg = self._format_model_control_error(action, name, code, body, error)
            self._model_error = f"{action.upper()} {name}  {msg}"
            self.notify(msg, severity="error")
        else:
            status = body.get("status") if isinstance(body, dict) else None
            status = str(status or "").lower()
            if action == "load":
                msg = f"{name} loaded" if status == "loaded" else f"{name}: {status or 'load request completed'}"
            else:
                msg = f"{name} unloaded" if status in ("unloaded", "not loaded") else f"{name}: {status or 'unload request completed'}"
            self._model_error = None
            self.notify(msg)
        self._refresh_model_views()
        self.poll()

    def _model_other_loaded(self, target: str) -> list[dict]:
        out = []
        for m in self.models:
            if _model_key(m) == target:
                continue
            if _model_status(m) in ("loaded", "asleep"):
                out.append(m)
        return out

    def action_models(self):
        if self._overlay_open("#confirm") or self._overlay_open("#dialog"):
            return
        self._close_overlay("#logs")
        self._close_overlay("#usage")
        if self._overlay_open("#models"):
            self._close_overlay("#models")
            return
        ids = self._model_display_ids()
        if self.selected_model not in ids:
            pref = self._preferred_active_id()
            self.selected_model = pref if pref in ids else (ids[0] if ids else None)
        self.query_one("#models").add_class("on")
        self._refresh_model_views()

    def action_model_prev(self):
        if not self._overlay_open("#models") or self._overlay_open("#confirm"):
            return
        ids = self._model_display_ids()
        if not ids:
            return
        try:
            i = ids.index(self.selected_model)
        except ValueError:
            i = 0
        self.selected_model = ids[(i - 1) % len(ids)]
        self._refresh_model_views()

    def action_model_next(self):
        if not self._overlay_open("#models") or self._overlay_open("#confirm"):
            return
        ids = self._model_display_ids()
        if not ids:
            return
        try:
            i = ids.index(self.selected_model)
        except ValueError:
            i = -1
        self.selected_model = ids[(i + 1) % len(ids)]
        self._refresh_model_views()

    def action_model_load(self):
        if not self._overlay_open("#models") or self._overlay_open("#confirm"):
            return
        if self._model_pending:
            self.notify("A model control action is already in progress", severity="warning")
            return
        if not self._models_online:
            self.notify("Basalt is offline; model control is unavailable", severity="error")
            return
        name = self.selected_model
        rows = self._model_display_rows()
        row = next((m for m in rows if _model_key(m) == name), None)
        if not name or row is None:
            return
        raw = _model_status_raw(row)
        state = _model_status(row)
        if raw == "starting":
            self.notify(f"Model '{name}' is still starting; wait for readiness", severity="warning")
            return
        if raw == "failed" and _model_failed_reason(row):
            self.notify(f"Model '{name}' failed: {_model_failed_reason(row)}", severity="error")
            return
        if state == "loading":
            self.notify(f"Model '{name}' is already loading", severity="warning")
            return
        if state == "loaded" and row.get("asleep") is not True:
            self.notify(f"Model '{name}' is already loaded")
            return

        if state == "asleep":
            # Waking asleep weights is not destructive and does not require a confirmation.
            self._start_model_control("load", name)
            return

        others = self._model_other_loaded(name)
        if others:
            current = ", ".join(_model_key(m) for m in others)
            if state == "parked":
                msg = (
                    f"Load parked model '{name}' while '{current}' is loaded?\n\n"
                    "Basalt may release cached state or unload a loaded model to make room before "
                    "bringing in the target. This can take minutes and a running or queued request "
                    "can block the switch (HTTP 409)."
                )
            else:
                msg = (
                    f"Load '{name}' and switch away from '{current}'?\n\n"
                    "Basalt may unload the currently loaded model before bringing in the target. "
                    "This can take minutes and a running or queued request can block the switch (HTTP 409)."
                )
            self._ask_confirmation(
                "load",
                name,
                f"Switch model → {name}",
                msg,
            )
            return
        self._start_model_control("load", name)

    def action_model_unload(self):
        if not self._overlay_open("#models") or self._overlay_open("#confirm"):
            return
        if self._model_pending:
            self.notify("A model control action is already in progress", severity="warning")
            return
        if not self._models_online:
            self.notify("Basalt is offline; model control is unavailable", severity="error")
            return
        name = self.selected_model
        rows = self._model_display_rows()
        row = next((m for m in rows if _model_key(m) == name), None)
        if not name or row is None:
            return
        state = _model_status(row)
        raw = _model_status_raw(row)
        if state in ("loading", "starting") or raw in ("loading", "starting"):
            self.notify(f"Model '{name}' is in transition; wait before unloading", severity="warning")
            return
        if state == "failed":
            self.notify(f"Model '{name}' failed and is not loaded", severity="warning")
            return
        if state not in ("loaded", "asleep", "parked"):
            self.notify(f"Model '{name}' is already unloaded")
            return
        if state == "parked":
            msg = (
                f"Evict parked model '{name}'?\n\n"
                "Its held RAM/VRAM cache is released. A running or queued request can make Basalt refuse the unload (HTTP 409)."
            )
        else:
            msg = (
                f"Unload model '{name}'?\n\n"
                "Requests that are running or queued block an unload; Basalt then answers HTTP 409 and keeps the model loaded. "
                "Other loaded models (if any) are left alone."
            )
        self._ask_confirmation("unload", name, f"Unload model {name}", msg)

    # ---- Server control ----
    def action_launch(self):
        proc, err = launch_basalt()
        if err:
            self.notify(err, severity="warning")
        elif proc is not None:
            self.proc = proc
            self._ready_notified = False
            self.notify(f"Basalt started (PID {proc.pid})")

    def _owned_pid(self):
        if self.proc is not None and self.proc.poll() is None:
            return self.proc.pid
        if self.ext_pid and _pid_alive(self.ext_pid):
            return self.ext_pid
        detected = _port_pid(self.port)
        if detected and _pid_alive(detected):
            self.ext_pid = detected
            return detected
        return None

    def _stop_proc(self) -> bool:
        pid = self._owned_pid()
        if pid is None:
            _clear_pid_file()
            return False
        if self.proc is not None and self.proc.pid == pid:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None
        else:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
            for _ in range(50):
                if not _pid_alive(pid):
                    break
                time.sleep(0.1)
            if _pid_alive(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except Exception:
                    pass
            self.ext_pid = None
        _clear_pid_file()
        self._ready_notified = False
        return True

    def action_stop(self):
        if self._stop_proc():
            self.notify("Basalt stopped")
            self.poll()
        else:
            self.notify("No running Basalt process found")

    def action_quit(self):
        # Close open info overlays first instead of exiting directly
        for oid in ("#confirm", "#models", "#usage", "#logs"):
            if self._overlay_open(oid):
                if oid == "#confirm":
                    self._close_confirmation()
                else:
                    self._close_overlay(oid)
                    self._refresh_model_views()
                return
        pid = self._owned_pid()
        if pid is not None:
            self.query_one("#dialog-msg").update(
                f"Basalt is running (PID {pid}).\nLeave it running in the background or stop it?"
            )
            self.query_one("#dialog").add_class("on")
            self.query_one("#leave").focus()
        else:
            self._flush_usage()
            self.exit()

    def action_nav_left(self):
        if self._overlay_open("#confirm"):
            self._focus_confirm_btn(-1)
        elif self._overlay_open("#dialog"):
            self._focus_dialog_btn(-1)

    def action_nav_right(self):
        if self._overlay_open("#confirm"):
            self._focus_confirm_btn(1)
        elif self._overlay_open("#dialog"):
            self._focus_dialog_btn(1)

    def _focus_dialog_btn(self, step):
        btns = [self.query_one("#leave"), self.query_one("#stop")]
        cur = self.focused
        i = btns.index(cur) if cur in btns else 0
        btns[(i + step) % len(btns)].focus()

    def on_button_pressed(self, ev):
        if ev.button.id == "leave":
            self._close_overlay("#dialog")
            self._flush_usage()
            self.exit()
        elif ev.button.id == "stop":
            self._stop_proc()
            self._close_overlay("#dialog")
            self._flush_usage()
            self.exit()
        elif ev.button.id == "confirm-no":
            self._close_confirmation()
        elif ev.button.id == "confirm-yes":
            action, model = self._confirm_action, self._confirm_model
            self._close_confirmation()
            if action and model:
                self._start_model_control(action, model)
            else:
                self._refresh_model_views()

    def action_theme(self):
        global THEME_I
        THEME_I = (THEME_I + 1) % len(THEMES)
        apply_theme(self)
        try:
            save_config()
        except Exception:
            pass
        self.query_one("#title").update(self._title_text())
        self._refresh_model_views()
        self._refresh_confirm_overlay()
        self.poll()

    def action_refresh(self):
        self.poll()

    # ---- Usage & log overlays ----
    def _flush_usage(self):
        cur, last = self._cur_totals, self._last_totals
        if not cur or last is None:
            return
        # Detect a Basalt restart (request counter dropped)
        restarted = (cur.get("requests") or 0) < (last.get("requests") or 0)
        delta = {}
        for f in USAGE_FIELDS:
            try:
                cv = float(cur.get(f, 0) or 0)
                lv = 0.0 if restarted else float(last.get(f, 0) or 0)
                d = max(0.0, cv - lv)
            except (TypeError, ValueError):
                d = 0.0
            if d > 0:
                delta[f] = d
        if delta:
            try:
                _usage_write(delta)
            except Exception:
                pass
        self._last_totals = dict(cur)

    def action_usage(self):
        if self._overlay_open("#confirm"):
            return
        self._close_overlay("#logs")
        self._close_overlay("#models")
        u = self.query_one("#usage")
        if "on" in (u.classes or []):
            u.remove_class("on")
        else:
            self._flush_usage()
            self._refresh_usage()
            u.add_class("on")

    def action_logs(self):
        if self._overlay_open("#confirm"):
            return
        self._close_overlay("#usage")
        self._close_overlay("#models")
        lg = self.query_one("#logs")
        if "on" in (lg.classes or []):
            lg.remove_class("on")
        else:
            self._refresh_logs()
            lg.add_class("on")

    def _refresh_logs(self):
        t = Text()
        t.append(f"BASALT LOG  ({LAUNCH_LOG})\n\n", style=f"bold {ACC}")
        if os.path.isfile(LAUNCH_LOG):
            try:
                with open(LAUNCH_LOG, "r", errors="replace") as f:
                    lines = f.readlines()[-35:]
                for ln in lines:
                    s = ln.rstrip("\n")
                    low = s.lower()
                    if "error" in low or "failed" in low:
                        col = C("#f7768e", "red")
                    elif "warning" in low:
                        col = C("#e0af68", "yellow")
                    elif "ready" in low or "loaded" in low:
                        col = C("#9ece6a", "green")
                    else:
                        col = FG
                    t.append(s + "\n", style=col)
            except Exception as e:
                t.append(f"Error reading log: {e}\n", style=C("#f7768e", "red"))
        else:
            t.append("(No log file present—Basalt may have been started externally)\n", style=DIM)
        t.append("\n[esc / g] close", style=DIM)
        try:
            self.query_one("#logs-body").update(t)
        except Exception:
            pass

    def _refresh_usage(self):
        t = Text()
        try:
            con = _usage_db()
        except Exception as e:
            self.query_one("#usage-body").update(f"Usage database error: {e}")
            return
        try:
            today = time.strftime("%Y-%m-%d")
            agg = (
                "SELECT COALESCE(SUM(requests),0),COALESCE(SUM(prompt),0),COALESCE(SUM(reused),0),"
                "COALESCE(SUM(written),0),COALESCE(SUM(prompt_ms),0),COALESCE(SUM(decode_ms),0) "
            )
            sess_row = con.execute(agg + "FROM usage WHERE ts>=?", (self._app_start,)).fetchone()
            day_row = con.execute(agg + "FROM usage WHERE day=?", (today,)).fetchone()
            t.append("USAGE  (tokens recorded while Clochan runs)\n\n", style=f"bold {ACC}")
            t.append(f"Today ({today})\n", style=f"bold {FG}")
            self._usage_line(t, day_row)
            t.append(
                f"\nSession (since {time.strftime('%H:%M', time.localtime(self._app_start))})\n",
                style=f"bold {FG}",
            )
            self._usage_line(t, sess_row)
            t.append("\nLast 7 days\n", style=f"bold {FG}")
            rows = con.execute(
                "SELECT day,SUM(requests),SUM(prompt),SUM(written) FROM usage"
                " GROUP BY day ORDER BY day DESC LIMIT 7"
            ).fetchall()
            for day, rq, pr, wr in rows:
                t.append(f"  {day}  ", style=DIM)
                t.append(f"prompt {pr / 1e6:6.2f}M   out {wr / 1e3:7.1f}K   req {rq}\n", style=FG)
        finally:
            con.close()
        t.append("\n[esc / u] close", style=DIM)
        try:
            self.query_one("#usage-body").update(t)
        except Exception:
            pass

    @staticmethod
    def _usage_line(t, row):
        rq, pr, reused, wr, pms, dms = row
        t.append(f"  req {rq}   prompt {pr / 1e6:.2f}M   out {wr / 1e3:.1f}K   ", style=FG)
        t.append(f"cache {reused / 1e6:.2f}M\n", style=DIM)
        t.append(f"  read {pms / 3.6e6:.2f}h   gen {dms / 3.6e6:.2f}h   ", style=DIM)
        rs = (pr - reused) * 1000.0 / pms if pms > 0 else 0.0
        gs = wr * 1000.0 / dms if dms > 0 else 0.0
        t.append(f"read {rs:,.0f} tok/s   gen {gs:,.1f} tok/s\n", style=FG)

    # ---- Asynchronous polling (no UI freeze) ----
    def poll(self):
        self._poll_worker()

    @work(thread=True, exclusive=True)
    def _poll_worker(self):
        m, h, err = None, None, None
        local_hw = None
        disk_info = None
        try:
            target = CFG.get("models_dir", MODELS_DIR)
            if not os.path.isdir(target):
                target = os.path.expanduser("~")
            du = shutil.disk_usage(target)
            disk_info = {"path": target, "total": du.total, "used": du.used, "free": du.free}
        except Exception:
            pass

        try:
            m, h = _fetch_snapshot(self.url)
        except Exception as e:
            err = str(e)
            local_hw = _collect_local_hw(CFG.get("models_dir", MODELS_DIR))

        pid_now = _port_pid(self.port) if self.proc is None else None
        self.call_from_thread(self._apply_snapshot, m, h, err, local_hw, disk_info, pid_now)

    def _set(self, title: str, content):
        w = self.p.get(title)
        if w is not None:
            w.update(content)

    def _apply_snapshot(self, m, h, err, local_hw, disk_info, pid_now):
        if pid_now and self.proc is None:
            self.ext_pid = pid_now

        # Update live log if overlay is open
        if "on" in (self.query_one("#logs").classes or []):
            self._refresh_logs()

        W = self.screen.size.width or 80
        colw = (W // 2 - 6) if self.two else (W - 6)
        bar_w = max(8, colw - 34)
        map_cols = max(20, colw - 2)
        chart_w = max(20, colw - 6)

        # ---- OFFLINE / UNREACHABLE (with local hardware fallback) ----
        if err is not None:
            self._models_online = False
            self.models = []
            self._model_live = {}
            self._model_swap = None
            self._model_startup = None
            self._model_engine = {}
            self._model_health = {}
            self._model_active = None
            if self.active_model is not None:
                self.active_model = None
                try:
                    self.query_one("#title").update(self._title_text())
                except Exception:
                    pass
            ids = self._model_display_ids()
            if self.selected_model not in ids:
                self.selected_model = ids[0] if ids else None

            ov = Text()
            pid = self._owned_pid()
            if pid:
                ov.append("STARTING / SWAPPING…\n", style=f"bold {C('#e0af68', 'yellow')}")
                ov.append(f"Process active (PID {pid}), waiting for {self.url}/metrics\n", style=FG)
            else:
                ov.append("OFFLINE\n", style=f"bold {C('#f7768e', 'red')}")
                ov.append(f"Basalt unreachable ({err})\n", style=DIM)
                ov.append("Press [l] to start with basalt_config.json\n", style=ACC)
            cfg_models = _configured_model_names()
            if cfg_models:
                ov.append(f"Configured models: {', '.join(cfg_models)}", style=DIM)
            self._set("OVERVIEW", ov)

            if local_hw:
                mem = Text()
                vram_tot = sum(g["mem_total"] for g in local_hw["gpus"])
                mem.append(f"total: VRAM {_gib(vram_tot)}  RAM {_gib(local_hw['ram_total'])}\n", style=DIM)
                for g in local_hw["gpus"]:
                    mem.append_text(
                        mem_line(f"GPU{g['index']}", g["mem_total"], [], g["mem_used"],
                                 width=bar_w, base=C("#9ece6a", "green"))
                    )
                    mem.append("\n")
                mem.append_text(
                    mem_line("SYSTEM RAM", local_hw["ram_total"], [], local_hw["ram_used"],
                             width=bar_w, base=C("#7aa2f7", "blue"))
                )
                self._set("MEMORY", mem)

                gp = Text()
                for idx, g in enumerate(local_hw["gpus"]):
                    if idx:
                        gp.append("─" * 44 + "\n", style=DIM)
                    gp.append(f"GPU{g['index']}  {short_name(g['name'])}  ", style=f"bold {FG}")
                    gp.append(f"load {g['util']}%  ", style=FG)
                    gp.append(f"{g['power']:.0f}/{g['power_limit']:.0f}W  ", style=DIM)
                    gp.append(f"{g['temp']}°C\n", style=C("#e0af68", "yellow"))
                    gp.append(f"  vram {_gib(g['mem_used'])}/{_gib(g['mem_total'])} (via nvidia-smi)", style=DIM)
                self._set("HARDWARE", gp if local_hw["gpus"] else Text(
                    "Offline GPU display unavailable (nvidia-smi missing; online display uses Basalt metrics)",
                    style=DIM,
                ))

                ram = Text()
                ram.append(
                    f"used {_gib(local_hw['ram_used'])} / {_gib(local_hw['ram_total'])}  "
                    f"(free {_gib(local_hw['ram_avail'])})\n",
                    style=FG,
                )
                if disk_info:
                    ram.append(
                        f"NVMe ({disk_info['path']}): {_gib(disk_info['free'])} free / {_gib(disk_info['total'])}",
                        style=DIM,
                    )
                self._set("RAM", ram)
            self._refresh_model_views()
            return

        # ---- ONLINE: BASALT METRICS ----
        live = m.get("live") or {}
        hw = m.get("hardware") or {}
        eng = m.get("engine") or {}
        tot = m.get("totals") or {}
        reqs = m.get("requests") or []

        models_raw = m.get("models")
        self._models_online = isinstance(models_raw, list)
        self.models = [x for x in models_raw if isinstance(x, dict)] if self._models_online else []
        self._model_live = live
        self._model_swap = m.get("swap") or (h.get("swap") if isinstance(h, dict) else None)
        self._model_startup = m.get("startup") if isinstance(m.get("startup"), dict) else None
        self._model_health = h if isinstance(h, dict) else {}
        self._model_engine = eng
        ids = self._model_display_ids()
        active_row = next((row for row in self.models if _model_status(row) == "loaded"), None)
        if active_row is None:
            active_row = next((row for row in self.models if _model_status_raw(row) == "loaded"), None)
        self._model_active = _model_key(active_row) if active_row is not None else None
        if self.selected_model not in ids:
            pref = self._preferred_active_id()
            self.selected_model = pref if pref in ids else (ids[0] if ids else None)

        ver = eng.get("version")
        mname = _model_name(m, h)
        if str(ver) != str(self.basalt_ver) or mname != self.active_model:
            self.basalt_ver = ver
            self.active_model = mname
            try:
                self.query_one("#title").update(self._title_text())
            except Exception:
                pass

        self._cur_totals = tot
        if self._last_totals is None:
            self._last_totals = dict(tot)

        st0 = str(live.get("state", "-")).lower()
        su_raw = self._model_startup.get("state") if self._model_startup else None
        su = su_raw
        swap_info = self._model_swap if isinstance(self._model_swap, dict) and self._model_swap else None
        any_loading = any(_model_status(row) == "loading" for row in self.models)
        h_loading = bool(self._model_health.get("loading"))
        pending = self._model_pending or {}
        pending_load = pending.get("action") == "load"
        pending_unload = pending.get("action") == "unload"
        busy = (
            st0 in ("reading", "loading", "warmup", "swapping")
            or (su is not None and su != "ready")
            or any_loading
            or bool(swap_info)
            or bool(self._model_pending)
        )
        if not busy and su == "ready" and not self._ready_notified:
            self._ready_notified = True
            self.notify(f"Basalt ready ({mname})")

        name_by_index = {
            g.get("index"): (g.get("name") or "gpu")
            for g in ((m.get("hardware_static") or {}).get("gpus") or [])
        }
        gpus = sorted(
            enumerate(hw.get("gpus") or []),
            key=lambda t: (t[1].get("index") if t[1].get("index") is not None else float("inf")),
        )

        # ---- OVERVIEW ----
        last = reqs[0] if reqs else {}
        dec = last.get("decode_tok_s")
        pre = live.get("prefill_tok_s_mean")
        if pre is None:
            pre = (m.get("best") or {}).get("prefill", {}).get("tok_s")
        load = live.get("load")
        load_s = "-" if load is None else load
        cached = (tot.get("reused") or 0) / (tot.get("prompt") or 1) * 100

        any_loaded_raw = any(_model_status_raw(row) == "loaded" for row in self.models)
        any_awake_loaded = any(_model_status(row) == "loaded" for row in self.models)
        if swap_info:
            head_label, head_col = "SWAPPING…", C("#e0af68", "yellow")
        elif pending_unload:
            head_label, head_col = "UNLOADING…", C("#e0af68", "yellow")
        elif any_loading or h_loading or st0 == "loading" or pending_load:
            head_label, head_col = "LOADING…", C("#e0af68", "yellow")
        elif su is not None and su != "ready":
            head_label, head_col = "STARTING…", C("#e0af68", "yellow")
        elif not any_loaded_raw:
            head_label, head_col = "UNLOADED", C("#565f89", "bright_black")
        elif not any_awake_loaded:
            head_label, head_col = "ASLEEP", C("#7dcfff", "cyan")
        else:
            head_label, head_col = "READY", C("#9ece6a", "green")

        ov = Text()
        ov.append(f"{head_label}  ", style=f"bold {head_col}")
        ov.append(f"{mname}\n", style=f"bold {FG}")
        swap_txt = self._model_swap_text()
        if swap_txt:
            ov.append("SWAP  ", style=DIM)
            ov.append(swap_txt + "\n", style=C("#e0af68", "yellow"))
        if self._model_pending:
            ptxt = self._model_pending_text()
            ov.append_text(ptxt)
            ov.append("\n")
        ov.append("DECODE  ", style=DIM)
        ov.append(f"{_f1(dec) if dec is not None else '-'}", style=f"bold {C('#9ece6a', 'green')}")
        ov.append(" tok/s   ", style=DIM)
        ov.append("PREFILL ", style=DIM)
        ov.append(f"{_f1(pre) if pre is not None else '-'}", style=f"bold {C('#7aa2f7', 'blue')}")
        ov.append(" tok/s\n", style=DIM)

        sl = live.get("slots") or {}
        slots_s = f"{sl.get('active', '-')}/{sl.get('total', '-')}" if isinstance(sl, dict) else str(sl)
        if "prefill" in st0:
            st_col = C("#7aa2f7", "blue")
        elif "decode" in st0 or "generat" in st0:
            st_col = C("#9ece6a", "green")
        elif "error" in st0:
            st_col = C("#f7768e", "red")
        elif "reading" in st0 or "swap" in st0:
            st_col = C("#ff9e64", "yellow")
        elif "loading" in st0:
            st_col = C("#e0af68", "magenta")
        elif "warmup" in st0:
            st_col = C("#bb9af7", "cyan")
        elif "ready" in st0:
            st_col = C("#7dcfff", "white")
        else:
            st_col = FG
        ov.append("state ", style=DIM)
        ov.append(st0, style=f"bold {st_col}")
        ov.append(f"  queued {live.get('queued', '-')}  slots {slots_s}  load {load_s}\n", style=FG)
        ov.append(
            f"cached {cached:.0f}%  best decode "
            f"{_f1((m.get('best') or {}).get('decode', {}).get('tok_s'))} tok/s",
            style=DIM,
        )
        self._set("OVERVIEW", ov)

        # ---- MEMORY ----
        mem = Text()
        vram_total = sum((g.get("mem_total") or 0) for _, g in gpus)
        mem.append(f"total: VRAM {_gib(vram_total)}  RAM {_gib(hw.get('ram_total') or 0)}\n", style=DIM)
        for _, g in gpus:
            idx = g.get("index")
            total, zones = _gpu_mem_zones(g)
            label = f"GPU{idx}" if idx is not None else short_name(g.get("name") or "gpu")
            mem.append_text(
                mem_line(label, total, zones, g.get("mem_used") or 0, width=bar_w,
                         base=C("#9ece6a", "green"))
            )
            mem.append("\n")
        rtotal, rzones = _ram_zones(hw)
        mem.append_text(
            mem_line("SYSTEM RAM", rtotal, rzones, hw.get("ram_used") or 0,
                     width=bar_w, base=C("#7aa2f7", "blue"))
        )
        self._set("MEMORY", mem)

        # ---- HARDWARE ----
        gp = Text()
        for _idx, (_, g) in enumerate(gpus):
            if _idx:
                gp.append("─" * 46 + "\n", style=DIM)
            gidx = g.get("index")
            nm = short_name(name_by_index.get(gidx, g.get("name") or "gpu"))
            tag = f"GPU{gidx}  " if gidx is not None else ""
            parts = g.get("vram_parts") or {}
            gp.append(f"{tag}{nm}  ", style=f"bold {FG}")
            gp.append(f"load {g.get('util', '-')}%  ", style=FG)
            pw, pl = g.get("power"), g.get("power_limit")
            gp.append(
                f"{round(pw, 1) if isinstance(pw, (int, float)) else pw}/"
                f"{round(pl, 1) if isinstance(pl, (int, float)) else pl}W  ",
                style=DIM,
            )
            gp.append(f"{g.get('temp', '-')}°C\n", style=C("#e0af68", "yellow"))
            rx, tx = g.get("pcie_rx_mb"), g.get("pcie_tx_mb")
            w_link, gen = g.get("pcie_width"), g.get("pcie_gen")
            link = f"x{w_link} Gen{gen}" if w_link is not None else "-"
            gp.append(
                f"  gfx {g.get('sm_clock', '-')}MHz  mem {g.get('mem_clock', '-')}MHz  "
                f"pcie {link}  "
                f"rx {round(rx, 1) if isinstance(rx, (int, float)) else rx} "
                f"tx {round(tx, 1) if isinstance(tx, (int, float)) else tx}MB\n",
                style=DIM,
            )
            gp.append(
                f"  vram {_gib(g.get('mem_used') or 0)}/{_gib(g.get('mem_total') or 0)}  "
                f"exp {parts.get('experts', 0) / 2 ** 20:.0f}M "
                f"kv {parts.get('kv', 0) / 2 ** 20:.0f}M "
                f"oth {parts.get('other', 0) / 2 ** 20:.0f}M\n",
                style=FG,
            )
        self._set("HARDWARE", gp)

        # ---- EXPERTS ----
        hit = last.get("hit_rate")
        peer = last.get("pcie_share") or 0
        ssd = last.get("ssd_share") or 0
        spill = eng.get("spill") or {}
        ex = Text()
        if hit is None:
            ex.append("no request yet\n", style=DIM)
        else:
            vram = hit * (1 - peer)
            cpu = max(0.0, (1 - hit) * (1 - peer) - ssd)
            ent = [
                (0, "VRAM", vram),
                (1, "peer/PCIe", peer),
                (2, "CPU·RAM", cpu),
                (3, "SSD", ssd),
            ]

            def cell(tier_id, nm, val):
                return [("■ ", TIER_COL[tier_id]), (f"{nm:<10}", FG), (f"{val * 100:5.1f}%", FG)]

            for a, b in ((ent[0], ent[1]), (ent[2], ent[3])):
                for part, col in cell(*a):
                    ex.append(part, style=col)
                ex.append("    ", style=DIM)
                for part, col in cell(*b):
                    ex.append(part, style=col)
                ex.append("\n")

        freeram = max(0, (hw.get("ram_total") or 0) - (hw.get("ram_used") or 0))
        spill_exp = spill.get("experts") or 0
        if spill_exp > 0:
            ex.append(
                f"⚠ {spill_exp} experts on SSD ({_gib(spill.get('bytes'))}) · free {_gib(freeram)} RAM",
                style=C("#f7768e", "red"),
            )
        else:
            ex.append(f"✓ 0 experts on SSD · free {_gib(freeram)} RAM", style=C("#9ece6a", "green"))
        self._set("EXPERTS", ex)

        # ---- EXPERT MAP ----
        self._set("EXPERT MAP", expert_map_text(m, cols=map_cols))

        # ---- RAM & NVMe ----
        rp = hw.get("ram_parts") or {}
        ram = Text()
        ram.append(
            f"used {_gib(hw.get('ram_used') or 0)} / {_gib(hw.get('ram_total') or 0)}  "
            f"(free {_gib(freeram)})\n",
            style=FG,
        )
        for k in ("experts", "page_cache", "other"):
            if k in rp:
                ram.append(f"  {k:<11} {rp[k] / 2 ** 30:6.1f}G\n", style=DIM)
        if disk_info:
            ram.append(
                f"NVMe ({os.path.basename(disk_info['path']) or '/'}): "
                f"{_gib(disk_info['free'])} free / {_gib(disk_info['total'])}",
                style=DIM,
            )
        self._set("RAM", ram)

        # ---- REQUESTS ----
        rq = Text()
        rq.append(f"{'id':<8}{'slot':<5}{'prompt':>9}{'out':>6}{'dec':>7}{'dur':>6}{'hit':>6}\n", style=DIM)
        for r in reqs[:8]:
            rq.append(
                f"{str(r.get('id', '')):<8}{str(r.get('slot', '')):<5}"
                f"{_fi(r.get('prompt_tokens')):>9}{_fi(r.get('output_tokens')):>6}"
                f"{_f1(r.get('decode_tok_s')):>7}{_f1(r.get('duration_s')):>6}"
                f"{(r.get('hit_rate') or 0) * 100:>5.0f}%\n",
                style=FG,
            )
        self._set("REQUESTS", rq)

        # ---- GRAPHS ----
        hist = m.get("history") or {}
        tok_hist = [v for v in (hist.get("tok_s") or []) if isinstance(v, (int, float))]
        gh = hist.get("gpus") or []
        g0 = [v for v in (gh[0] if gh and isinstance(gh[0], (list, tuple)) else []) if isinstance(v, (int, float))]

        gr = Text()
        if tok_hist:
            gr.append(
                f"decode tok/s   min {min(tok_hist):.1f} · now {tok_hist[-1]:.1f} · max {max(tok_hist):.1f}\n",
                style=DIM,
            )
        else:
            gr.append("decode tok/s\n", style=DIM)
        gr.append_text(area_chart(tok_hist, chart_w, 6, C("#9ece6a", "green")))

        if g0:
            gr.append(
                f"\ngpu0 util %    min {min(g0):.0f} · now {g0[-1]:.0f} · max {max(g0):.0f}\n",
                style=DIM,
            )
        else:
            gr.append("\ngpu0 util %\n", style=DIM)
        gr.append_text(area_chart(g0, chart_w, 6, C("#7aa2f7", "blue")))
        self._set("GRAPHS", gr)

        # ---- TOTALS ----
        cfg_models = _configured_model_names()
        tl = Text()
        tl.append(
            f"requests {_fi(tot.get('requests'))}  prompt {_fi(tot.get('prompt'))}  "
            f"reused {_fi(tot.get('reused'))}\n",
            style=FG,
        )
        tl.append(f"uptime   {_uptime_str(m)}  v{eng.get('version', '-')}\n", style=DIM)
        tl.append(f"active   {mname}", style=f"bold {FG}")
        if cfg_models:
            tl.append(f"\nconfig   {', '.join(cfg_models)}", style=DIM)
        self._set("TOTALS", tl)

        # ---- SLOT ----
        cur = reqs[0] if reqs else {}
        sl_txt = Text()
        sl_txt.append("CURRENT  ", style=DIM)
        sl_txt.append(
            f"{_f1(dec) if dec is not None else '-'} tok/s",
            style=f"bold {C('#9ece6a', 'green')}",
        )
        sl_txt.append(f"   ttft {_f1(cur.get('ttft_s'))}s   elapsed {_f1(live.get('elapsed_s'))}s\n", style=FG)
        sl_txt.append(
            f"output   {_fi(live.get('generated'))} tok   "
            f"prompt {_fi(live.get('prompt_tokens') or cur.get('prompt_tokens') or 0)} tok\n",
            style=FG,
        )
        eng_max = eng.get("max_context") or 0
        ptok = live.get("prompt_tokens") or cur.get("prompt_tokens") or 0
        if eng_max:
            sl_txt.append_text(ctx_line(ptok, eng_max, width=max(8, colw - 30)))

        reused = cur.get("reused") or 0
        cptok = cur.get("prompt_tokens") or ptok
        if cptok:
            sl_txt.append(f"cache    {reused / cptok * 100:.0f}% hit   prefix {reused / 1000:.0f}K\n", style=FG)
        sl_txt.append(
            f"read     {max(0, cptok - reused)} tok in {_f1((cur.get('prompt_ms') or 0) / 1000)}s\n",
            style=FG,
        )
        dacc, doff = cur.get("drafts_accepted"), cur.get("drafts_offered")
        if doff:
            sl_txt.append(
                f"draft    {dacc / doff * 100:.0f}% accepted · win {_f1(cur.get('draft_len'))} · "
                f"{dacc}/{doff} · rej {doff - dacc}\n",
                style=FG,
            )
        sl_txt.append("lookups  ", style=DIM)
        sl_txt.append(f"{(cur.get('hit_rate') or 0) * 100:.1f}% vram · ", style=C("#9ece6a", "green"))
        sl_txt.append(f"{(cur.get('pcie_share') or 0) * 100:.1f}% peer · ", style=C("#7aa2f7", "blue"))
        sl_txt.append(f"{(cur.get('ssd_share') or 0) * 100:.1f}% disk", style=C("#f7768e", "red"))
        self._set("SLOT", sl_txt)
        self._refresh_model_views()


def main():
    global THEME_I
    ap = argparse.ArgumentParser(description="Clochan - Basalt Launcher, Monitor & Model Control")
    ap.add_argument("--url", default=None, help=f"Basalt Server URL (default: {URL_DEFAULT})")
    ap.add_argument("--launch", action="store_true", help="Start Basalt detached and monitor it")
    ap.add_argument("--setup", action="store_true", help="Run the configuration wizard again")
    args = ap.parse_args()

    saved = load_config()
    for k in ("basalt_bin", "basalt_config", "url", "models_dir", "theme"):
        if saved.get(k):
            CFG[k] = os.path.expanduser(saved[k]) if k in ("basalt_bin", "basalt_config", "models_dir") else saved[k]

    # Restore saved theme
    for idx, th in enumerate(THEMES):
        if th["name"] == CFG.get("theme"):
            THEME_I = idx
            break

    # Smart first run: only prompt when --setup is set or default paths do not exist
    if args.setup:
        first_run_wizard()
    elif not saved:
        if os.path.isfile(CFG["basalt_bin"]) and os.path.isfile(CFG["basalt_config"]):
            save_config()
        else:
            first_run_wizard()

    url = args.url or CFG.get("url", URL_DEFAULT)
    app = Clochan(url)

    if args.launch:
        proc, err = launch_basalt()
        if err:
            print(f"[clochan] {err}", file=sys.stderr)
        elif proc:
            app.proc = proc
            print(f"[clochan] Basalt started (PID {proc.pid}), waiting for /health ...", file=sys.stderr)
            if not wait_ready(url, timeout=120):
                print("[clochan] Basalt is still loading – opening the TUI anyway.", file=sys.stderr)

    app.run()


if __name__ == "__main__":
    main()
