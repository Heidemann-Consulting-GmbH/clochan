#!/usr/bin/env bash
set -euo pipefail

CLOCHAN_DIR="$HOME/clochan"
CLOCHAN_PY="$CLOCHAN_DIR/clochan.py"
VENV_DIR="$CLOCHAN_DIR/.venv"
VENV_PY="$VENV_DIR/bin/python"

BASALT_BIN="$HOME/basalt/bin/basalt"
BASALT_CONFIG="$HOME/basalt/basalt_config.json"

export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

log()  { printf "\033[1;36m[clochan]\033[0m %s\n" "$*"; }
warn() { printf "\033[1;33m[warn]\033[0m %s\n" "$*"; }
err()  { printf "\033[1;31m[error]\033[0m %s\n" "$*" >&2; }

# 1. Prüfen, ob clochan.py existiert
if [[ ! -f "$CLOCHAN_PY" ]]; then
    err "clochan.py nicht gefunden unter: $CLOCHAN_PY"
    exit 1
fi

# 2. Sicherstellen, dass uv verfügbar ist (sonst nachinstallieren)
if ! command -v uv >/dev/null 2>&1; then
    warn "uv nicht gefunden – installiere uv..."
    if ! command -v curl >/dev/null 2>&1; then
        err "curl fehlt. Bitte zuerst installieren: sudo apt update && sudo apt install -y curl"
        exit 1
    fi
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
fi

# 3. Isolierte Python-Umgebung + Abhängigkeiten (textual, rich) sicherstellen
if [[ ! -x "$VENV_PY" ]] || ! "$VENV_PY" -c "import textual, rich" >/dev/null 2>&1; then
    log "Richte Python-Umgebung in $VENV_DIR ein (textual + rich)..."
    mkdir -p "$CLOCHAN_DIR"
    uv venv --python ">=3.10" "$VENV_DIR"
    uv pip install --python "$VENV_PY" --upgrade textual rich
fi

# 4. Optionale Ubuntu-Werkzeuge prüfen (PID-Erkennung & GPU-Fallback)
if ! command -v ss >/dev/null 2>&1 && ! command -v lsof >/dev/null 2>&1; then
    warn "Weder 'ss' (iproute2) noch 'lsof' gefunden – externe Basalt-PID-Erkennung eingeschränkt."
    warn "Tipp: sudo apt install -y iproute2"
fi

if ! command -v nvidia-smi >/dev/null 2>&1; then
    warn "nvidia-smi nicht gefunden – nur der optionale Offline-GPU-Fallback fehlt; Online-Betrieb über Basalt-Metriken funktioniert herstellerunabhängig."
fi

# 5. Basalt-Setup prüfen (nur Warnung, damit reines Monitoring immer möglich bleibt)
if [[ ! -x "$BASALT_BIN" ]]; then
    warn "Basalt-Binary nicht gefunden/ausführbar: $BASALT_BIN"
fi
if [[ ! -f "$BASALT_CONFIG" ]]; then
    warn "Basalt-Config nicht gefunden: $BASALT_CONFIG"
fi

# 6. Clochan starten (COLORTERM bewusst nicht überschreiben für sauberen TTY-Modus)
chmod +x "$CLOCHAN_PY" 2>/dev/null || true
exec "$VENV_PY" "$CLOCHAN_PY" "$@"
