# Clochan

```
       .##.
      .####.
     ########               ▄▀▒░  ▀█                █▀▀
    ##########            ▄█   ▒█ ▒█                █▒
   ############          █▓▌  ▄▀  ▓█     ▄█     ▄█  █▓ ▄░     ▄▄▄▄ ▀█ ▄█
  ##############         ██       █░   ▄▀ ▓█  ▄▀ ▀  ██▀ ▒░  ▄▀ █▒  ▒█▀ █▒
  ##############         █░    ▄   ▒  ░▒  ██ █▒     ░█  ░▒ █▒  ▒░  ▓█  ▒░
  ###        ###          ▀▄  ▄▓▌ ▒░  ▀░   ▀ ▀░  ▄█ ▒░  ▒▀ ▀░ ▄█▀  ██  ░▀
  ###        ###            ▀▀▀▀   ▀▀   ▀▀▀    ▀▀▀█ ▀▀▀ ▀▀   ▀ ▀▀  ▀▀▀ ▀▀
  ###        ###
 ################
```

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

`clochan` is a console dashboard and launcher for the local **Basalt** inference engine.
It combines Basalt's web UI tabs into one Textual TUI with btop-like area charts, a
multi-model-aware title/overview, process control, offline hardware fallback, usage
tracking, theme persistence and a log viewer.

This repository is a fork of the original project by Mike Deblin:
**https://github.com/mikedeblin/Clochan**. The fork is distributed under the same MIT
license; see [License](#license).

The fork was developed and tested in a local Ubuntu setup (both desktop terminals and
plain CLI-only TTYs) with a multi-model `$HOME/basalt/basalt_config.json`; the reference
test machine used an RTX 5090. This is only the tested reference setup, not a hardware
requirement: Clochan is not tied to an RTX 5090 or any particular GPU vendor. When
Basalt is reachable, Clochan displays the GPUs and metrics Basalt reports for whatever
hardware/backend it supports; only the optional offline GPU fallback relies on NVIDIA
telemetry via `nvidia-smi`. By default Clochan uses `$HOME/basalt/bin/basalt` and
supports the `/tmp/basalt-server.{pid,log}` convention.

![Dashboard](clochan.png)

## Fork highlights (v0.2.0)

Compared with the upstream baseline, this fork adds or changes:

- **New default layout**: binary at `~/basalt/bin/basalt`, config at
  `~/basalt/basalt_config.json`, model directory at `~/models`, launch log at
  `/tmp/basalt-server.log`, PID file at `/tmp/basalt-server.pid`.
- **Richer first-run setup**: saves `basalt_bin`, `basalt_config`, `url`, `models_dir`
  and `theme` to `~/.config/clochan/config.json`. With existing default paths it can
  auto-save without prompting; `--setup` forces the wizard again.
- **New `start-clochan.sh` bootstrap**: checks the Python environment, installs `uv` if
  needed, creates `$HOME/clochan/.venv`, installs `textual` and `rich`, warns about
  optional tools and Basalt paths, then starts `clochan.py`.
- **Detached launcher and robust process control**: `--launch` and `[l]` start
  `basalt serve --config <file>` in a new session, log to `/tmp/basalt-server.log`,
  write/read `/tmp/basalt-server.pid` and detect existing listeners via `ss`, `lsof` or
  the PID file. `[k]` and the exit dialog stop the owned or external process with
  `SIGTERM`, then `SIGKILL` as fallback.
- **Offline/startup visibility**: when `/metrics` is unreachable, Clochan shows
  `OFFLINE` or `STARTING / SWAPPING…` (if a Basalt PID is alive) and falls back to local
  RAM/disk data plus NVIDIA GPU telemetry via `nvidia-smi` where available. Online
  monitoring is independent of GPU vendor because it uses Basalt's `/metrics`.
- **Multi-model awareness**: the active model is shown in the title, OVERVIEW and
  TOTALS; configured model names from `basalt_config.json` are shown in OFFLINE/TOTALS.
  Model entries may use `alias`, `name` or `id` (in that priority); a dict of models
  uses its keys.
- **NVMe and expert-spill visibility**: RAM & NVMe shows free/total space for
  `models_dir`; EXPERTS uses a red warning when experts are spilled to SSD and a green
  check when none are spilled, plus free RAM.
- **Upgraded TUI layout**: scrollable page (`VerticalScroll`), two columns at terminal
  widths >= 110 columns and a single-column stack below that; min/now/max captions for
  both area charts; GPU blocks sorted by GPU index; PCIe link width/generation,
  clocks and traffic retained.
- **Theme persistence and wider palette support**: 8 themes (`tokyo`, `nord`,
  `dracula`, `gruvbox`, `monokai`, `contrast`, `light`, `neon`) style panels, header,
  footer, dialogs and overlays. The selected theme is saved in `config.json`.
  Truecolor terminals (`COLORTERM=truecolor` or `24bit`) get hex gradients; plain
  TTYs use named 16-color fallbacks without forcing `COLORTERM`.
- **Logs overlay `[g]`**: shows the last 35 lines of `/tmp/basalt-server.log` with
  red/yellow/green highlighting for errors, warnings and ready/loaded messages; refreshes
  while open.
- **Asynchronous polling**: network reads run in a Textual worker thread every second,
  so a slow or unreachable engine does not freeze the UI; `[r]` refreshes immediately.
- **Usage tracking improvements**: SQLite storage at `~/.config/clochan/usage.db`,
  flushing every 15 seconds and when opening Usage/exiting, plus Basalt-restart
  detection (when the request counter drops) so deltas do not go negative.
- **Version string**: title bar shows `clochan v0.2.0` next to the BASALT version,
  active model and endpoint URL.

Clochan remains read-only against the engine: it only issues `GET /metrics` and
`GET /health` and never writes to Basalt itself.

## Requirements and file layout

The documented default installation expects these paths:

| Path | Needed for | Notes |
|---|---|---|
| `$HOME/clochan/clochan.py` | Clochan application | Single-file Textual TUI; required. |
| `$HOME/clochan/start-clochan.sh` | Convenience launcher | Required only for the one-command start; script hardcodes `CLOCHAN_DIR="$HOME/clochan"`. |
| `$HOME/clochan/.venv/` | Python environment | Created by `start-clochan.sh` with `textual` and `rich` installed. |
| `$HOME/basalt/bin/basalt` | Basalt engine binary | Must exist and be executable (`chmod +x`). |
| `$HOME/basalt/basalt_config.json` | Basalt configuration | Must be readable JSON; default and multi-model example below. |
| `$HOME/models/` | Model files and disk display | Directory can be changed via `models_dir` in `config.json`; falls back to `$HOME` if missing. |
| `$HOME/.config/clochan/config.json` | Clochan settings | Created by the wizard or auto-created with existing defaults. |
| `$HOME/.config/clochan/usage.db` | Usage history | SQLite database created when usage is first recorded. |
| `/tmp/basalt-server.log` | Launch log | Appended by `clochan --launch`/`[l]`; read by `[g]`. |
| `/tmp/basalt-server.pid` | PID file | Written by Clochan launcher, read as PID fallback, cleared on stop. |

Runtime requirements:

- Linux (documented and tested setup: Ubuntu desktop or CLI-only TTY).
- Python >= 3.10 and network access for the first dependency installation, unless the
  `.venv` already contains `textual` and `rich`. `start-clochan.sh` installs `uv` via
  `curl` when `uv` is missing.
- `bash`, `curl` (only for bootstrapping `uv` if absent).
- GPU hardware: no specific GPU model or vendor is required. In online mode Clochan
  renders whatever GPUs Basalt exposes via `/metrics`; the reference machine used an
  RTX 5090, but other hardware supported by Basalt works the same way.
- Optional: `ss` from `iproute2` or `lsof` for external Basalt PID detection; without
  either, detection relies on `/tmp/basalt-server.pid`.
- Optional: `nvidia-smi` (NVIDIA driver) for the offline GPU fallback. Without it, the
  offline GPU panel shows that NVIDIA telemetry is unavailable, while online monitoring
  via Basalt metrics remains unaffected.

The Basalt model files referenced in `basalt_config.json` must exist locally. `models_dir`
is used by Clochan only to show free/total disk space; the actual model paths are read by
Basalt from its own config.

## Step-by-step setup and commissioning

### 1. Install basic tools

On Ubuntu/Debian:

```bash
sudo apt update
sudo apt install -y curl iproute2 python3 python3-venv
```

`nvidia-smi` normally comes with the NVIDIA driver and is used only by the optional
offline GPU fallback; online monitoring works without it and independently of GPU
vendor. `lsof` is optional:

```bash
sudo apt install -y lsof
```

### 2. Put the fork in `$HOME/clochan`

```bash
cd "$HOME"
git clone https://github.com/Heidemann-Consulting-GmbH/clochan.git clochan
cd "$HOME/clochan"
chmod +x start-clochan.sh clochan.py
```

If you already have the checkout elsewhere (for example under another working
directory), either copy/move it to `$HOME/clochan` or edit `CLOCHAN_DIR` at the top of
`start-clochan.sh`; alternatively start it manually with
`python clochan.py` from inside the checkout's venv. The application itself only needs
`clochan.py`; the script's convenience paths are what assume `$HOME/clochan`.

### 3. Prepare Basalt and model files

Place the Basalt binary and configuration at the default locations:

```bash
mkdir -p "$HOME/basalt/bin" "$HOME/models"
# copy the Basalt binary to $HOME/basalt/bin/basalt
chmod +x "$HOME/basalt/bin/basalt"
# place basalt_config.json at $HOME/basalt/basalt_config.json
# and place the referenced model files under $HOME/models/
```

Check that they are present and executable/readable:

```bash
test -x "$HOME/basalt/bin/basalt" && echo "basalt binary OK"
test -r "$HOME/basalt/basalt_config.json" && echo "basalt config OK"
```

Example multi-model configuration (the setup used with this fork; adjust paths and model
entries for your machine):

```json
{
  "version": 2,
  "models": [
    {
      "alias": "qwen4-worker",
      "model": "~/models/qwen4-unbound/Qwen4-35B-A3B-Unbound-NVFP4-PLE-Q8_0.basalt",
      "gpu": "0",
      "kv": "int8",
      "max-context": 262144,
      "ple-io": "ram",
      "max-running": 4,
      "vision": "dynamic"
    },
    {
      "alias": "deepseek-planer",
      "model": "~/models/deepseek-v4.1-flash/DeepSeek-V4.1-Flash-1214-UD-IQ1_M.basalt",
      "gpu": "0",
      "kv": "fp8",
      "max-context": 1048576,
      "max-running": 1,
      "vision": "dynamic"
    }
  ],
  "server": {
    "host": "0.0.0.0",
    "port": 8080
  }
}
```

With `server.port` set to `8080`, the default Clochan URL
`http://127.0.0.1:8080` works. If Basalt listens on another port or host, set it in the
wizard (`Basalt URL`) or pass `--url` when starting Clochan.

### 4. Create the Clochan configuration wizard

```bash
cd "$HOME/clochan"
./start-clochan.sh --setup
```

`start-clochan.sh` first ensures `uv` is available, creates `.venv` with Python
`>=3.10` if needed, and installs `textual` and `rich`. It then runs the setup wizard.
The wizard asks for:

- **Basalt Binary** — default `$HOME/basalt/bin/basalt`
- **Basalt Config** — default `$HOME/basalt/basalt_config.json`
- **Basalt URL** — default `http://127.0.0.1:8080`
- **Models-Ordner (für NVMe-Anzeige)** — default `$HOME/models`

Press Enter to accept a default; tilde paths (`~/...`) are expanded. Answers are saved to
`$HOME/.config/clochan/config.json`, alongside the default `theme` (`tokyo`):

```json
{
  "basalt_bin": "/home/<user>/basalt/bin/basalt",
  "basalt_config": "/home/<user>/basalt/basalt_config.json",
  "url": "http://127.0.0.1:8080",
  "models_dir": "/home/<user>/models",
  "theme": "tokyo"
}
```

If `config.json` does not exist yet, the normal first launch checks whether the default
binary and config both exist; if so it saves the defaults automatically. If they do not
exist, it runs the wizard interactively. You can always rerun the wizard with `--setup`.

### 5. Start and commission

Monitor an already-running Basalt:

```bash
cd "$HOME/clochan"
./start-clochan.sh
```

Or let Clochan launch Basalt detached and then monitor it:

```bash
./start-clochan.sh --launch
```

`--launch` starts `basalt serve --config <basalt_config.json>` with the config's
directory as working directory, writes output to `/tmp/basalt-server.log` and saves the
PID to `/tmp/basalt-server.pid`. It waits up to 120 seconds for `/health` to report
`loaded`; if loading takes longer, the TUI opens anyway. The process runs in its own
session, so it can outlive the TUI. If Basalt is already running (detected via `ss`/
`lsof`/PID file or a reachable `/health`), no duplicate is started.

Other supported launch forms:

```bash
./start-clochan.sh --url http://127.0.0.1:8081   # monitor another endpoint/port
./start-clochan.sh --setup                       # rerun the wizard
# manual equivalent:
.venv/bin/python clochan.py --launch --url http://127.0.0.1:8080
```

`--url` overrides the configured URL for that run only; change `url` in the wizard or
edit `config.json` to make it persistent.

### 6. Verify the running dashboard

```bash
curl -fsS http://127.0.0.1:8080/health
```

Expected commissioning sequence in the TUI:

1. `OFFLINE` while nothing is running (with config model names and local hardware data if
   `nvidia-smi` is available).
2. `STARTING / SWAPPING…` while a Basalt PID is alive but `/metrics` is not ready yet.
3. `READY` with the active model name once metrics arrive; a desktop notification
   reports `Basalt bereit (<model>)`.
4. Press `g` to inspect `/tmp/basalt-server.log`, `u` for usage and `r` to force a
   refresh. If an external Basalt was started outside Clochan, the log viewer says
   that no launch log file is present.

## Controls

| Key | Action |
|---|---|
| `q` | Quit. If a Basalt process is owned/detected, an in-screen dialog asks **Leave running** or **Stop Basalt**; move with left/right arrows and confirm with Enter. If Usage or Logs is open, `q` closes it first; press `q` again to exit. |
| `t` | Cycle through the 8 themes and save the choice in `config.json`. |
| `l` | Launch Basalt detached if not already running (same checks as `--launch`). |
| `k` | Stop the owned or detected Basalt process (`SIGTERM`, then `SIGKILL` fallback after 5 seconds); clears the PID file. |
| `u` | Toggle the Usage panel (today, current session, last 7 days). |
| `g` | Toggle the Basalt log overlay (last 35 lines of `/tmp/basalt-server.log`, live-refreshed while open). |
| `r` | Refresh metrics immediately. |
| Arrow keys | Move between dialog buttons while an overlay dialog is open. |
| `Esc` | Close Usage/Logs/dialog overlays. |

The page is scrollable; on terminals at least 110 columns wide panels are arranged in two
columns, otherwise they stack vertically. Mouse/terminal scrolling is handled by
Textual's scroll container, and the terminal's native copy selection remains available.

## Panels

| Panel | Content |
|---|---|
| **OVERVIEW** | Ready/loading state, active model, decode and prefill tok/s, engine state (including swapping), queued/slots/load, cached percentage and best decode. In offline mode: error, config model names and `[l]` hint. |
| **SLOT** | Current request speed, TTFT/elapsed, generated prompt tokens, gradient context-usage bar, cache hit/prefix, read time, draft statistics and lookup split. |
| **MEMORY** | Per-GPU VRAM bars and SYSTEM RAM bar, with gradient shading in truecolor terminals and used/total/percent totals. |
| **HARDWARE** | GPU blocks sorted by GPU index: load, power/limit, temperature, SM/memory clocks, PCIe width/generation, RX/TX traffic and VRAM breakdown (`experts`, `kv`, `other`). Offline fallback uses `nvidia-smi`. |
| **EXPERTS** | Last request's VRAM / peer-PCIe / CPU-RAM / SSD lookup split; red warning if experts spill to SSD and green check if zero spill, plus free RAM. |
| **EXPERT MAP** | Tier map from metrics using colored square glyphs. |
| **RAM & NVMe** | Basalt RAM breakdown (`experts`, `page_cache`, `other`) plus free/total NVMe space for `models_dir`; offline mode shows local RAM and disk capacity. |
| **REQUESTS** | Last 8 requests with id, slot, prompt/output tokens, decode speed, duration and hit rate. |
| **GRAPHS** | btop-like area charts for decode tok/s and GPU0 utilization, with min/now/max captions; newest values on the right. |
| **TOTALS** | Requests, prompt and reused totals, uptime, Basalt version, active model and configured model names/aliases from `basalt_config.json`. |

Online hardware panels are model- and vendor-agnostic: they render the GPU list and
fields that Basalt reports in `/metrics`, sorted by GPU index. (The GRAPHS panel
currently plots GPU0 from Basalt's history.) Only the optional offline fallback queries
`nvidia-smi` directly.

## Configuration and runtime behavior

- **`config.json` keys**: `basalt_bin`, `basalt_config`, `url`, `models_dir`, `theme`.
  The theme is updated automatically when pressing `t`; `--setup` rewrites the whole
  file from the wizard answers with the currently active theme.
- **Offline fallback**: `/proc/meminfo` supplies RAM total/available/used, `nvidia-smi`
  supplies NVIDIA GPU utilization/memory/temperature/power where available, and
  `shutil.disk_usage` reports disk space. On systems without `nvidia-smi`, RAM/disk data
  still appears and online monitoring via Basalt metrics is unaffected. If `models_dir`
  does not exist, disk display falls back to `$HOME`.
- **PID handling**: listener lookup prefers `ss -ltnp`, then `lsof -ti tcp:<port>`, then
  `/tmp/basalt-server.pid`. The port comes from the configured/`--url` endpoint. This
  also lets `[k]` and the quit dialog handle an externally started Basalt.
- **Usage accounting**: Clochan stores deltas of `requests`, `prompt`, `reused`,
  `written`, `prompt_ms` and `decode_ms` in `~/.config/clochan/usage.db` every 15
  seconds and on Usage open/exit. Usage counts only what is observed while Clochan runs.
  The panel reports today, current session since launch, and the last 7 days with
  prompt/output/cache tokens, elapsed read/gen time and average tok/s speeds. A drop in
  the engine's request counter is treated as a Basalt restart so new totals start from
  zero rather than producing negative deltas. Delete `usage.db` to reset history.
- **Logs overlay**: reads `tail`-like last 35 lines of `/tmp/basalt-server.log` on demand
  and refreshes while open; only this file is watched, so externally started engines
  without that log show a placeholder message.
- **Terminal color behavior**: `COLORTERM=truecolor` or `24bit` enables the hex palettes
  and gradient bars; otherwise named 16-color styles are used for compatibility with
  plain TTYs. `COLORTERM` is intentionally not overwritten.
- **Read-only**: only `GET /metrics` and `GET /health` are sent to Basalt. Local files
  written are `~/.config/clochan/config.json`, `~/.config/clochan/usage.db`,
  `/tmp/basalt-server.log` and `/tmp/basalt-server.pid` when started through Clochan.

## License

MIT License — see [LICENSE](LICENSE).

Copyright (c) 2026 Mike Deblin (original project:
https://github.com/mikedeblin/Clochan). This fork retains the same MIT license.

## Disclaimer

This software is provided "as is", without warranty of any kind, express or implied,
including but not limited to the warranties of merchantability and fitness for a
particular purpose. The authors and copyright holders disclaim all liability for any
direct, indirect, incidental or consequential damages arising from the use or
inability to use this software.
