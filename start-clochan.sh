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

# 1. Check whether clochan.py exists
if [[ ! -f "$CLOCHAN_PY" ]]; then
    err "clochan.py not found at: $CLOCHAN_PY"
    exit 1
fi

# 2. Ensure uv is available (install it if missing)
if ! command -v uv >/dev/null 2>&1; then
    warn "uv not found - installing uv..."
    if ! command -v curl >/dev/null 2>&1; then
        err "curl is missing. Please install it first: sudo apt update && sudo apt install -y curl"
        exit 1
    fi
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
fi

# 3. Ensure isolated Python environment + dependencies (textual, rich)
if [[ ! -x "$VENV_PY" ]] || ! "$VENV_PY" -c "import textual, rich" >/dev/null 2>&1; then
    log "Setting up Python environment in $VENV_DIR (textual + rich)..."
    mkdir -p "$CLOCHAN_DIR"
    uv venv --python ">=3.10" "$VENV_DIR"
    uv pip install --python "$VENV_PY" --upgrade textual rich
fi

# 4. Check optional Ubuntu tools (PID detection & GPU fallback)
if ! command -v ss >/dev/null 2>&1 && ! command -v lsof >/dev/null 2>&1; then
    warn "Neither 'ss' (iproute2) nor 'lsof' found - external Basalt PID detection is limited."
    warn "Tip: sudo apt install -y iproute2"
fi

if ! command -v nvidia-smi >/dev/null 2>&1; then
    warn "nvidia-smi not found - only the optional offline GPU fallback is unavailable; online mode via Basalt metrics works independently of GPU vendor."
fi

# 5. Check Basalt setup (warning only, so pure monitoring always remains possible)
if [[ ! -x "$BASALT_BIN" ]]; then
    warn "Basalt binary not found/executable: $BASALT_BIN"
fi
if [[ ! -f "$BASALT_CONFIG" ]]; then
    warn "Basalt config not found: $BASALT_CONFIG"
fi

# 6. Start Clochan (deliberately do not overwrite COLORTERM for proper TTY mode)
chmod +x "$CLOCHAN_PY" 2>/dev/null || true
exec "$VENV_PY" "$CLOCHAN_PY" "$@"
