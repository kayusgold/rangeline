# dl-grabber

A fast, resumable, multi-connection download manager for **macOS, Linux, and Windows**—featuring a live Terminal UI (`dl`) and browser extensions for **Chrome, Microsoft Edge, Brave, Chromium, and Mozilla Firefox**.

Zero external Python dependencies required for the core work-stealing HTTP/HTTPS engine.

---

## Features

- **IDM-Style Dynamic Work-Stealing (`-c auto`)**
  - Starts at 2 connections and scales `+1` at a time only while throughput improves (≥ 5% gain) without ever dropping or resetting healthy connections.
  - Dynamically bisects the largest remaining in-flight byte range when a worker finishes early, preventing the "stuck at 99% on one slow stream" problem.
  - Live concurrency upgrades and graceful downgrades mid-download from the browser popup.
- **Bulletproof Resume & ETag Safety**
  - Persists `.dlpart` + `.dlstate.json` every second and validates `total_size`, `ETag`, and `Last-Modified` before resuming.
  - Persists all jobs in `~/.local/share/dl-grabber/jobs.json` across browser restarts, daemon restarts, and reboots.
- **Expired Signed-Link Recovery (`401` / `403` / `410`)**
  - Preserves your `.dlpart` progress when a presigned URL expires and offers **Refresh Link** (auto-swap from the source tab or inline paste).
- **Browser Integration (Chrome, Edge, Brave, Chromium, Firefox)**
  - Auto-intercepts downloads above a configurable size threshold (`All`, `10 MB`, `50 MB`, `100 MB`), forwards cookies/referer/user-agent, and adds a right-click **"Download with dl"** context menu.
  - Clean popup UI with collapsible **⚙ Settings**, **`⋮` overflow menu**, **Speed Cap**, **SHA-256** verification, **Auto-Unpack** (`.zip`, `.tar.*`, `.rar`), **Copy URL**, and **Open Terminal TUI** (`dl --attach <gid>`).
  - In-tab floating pill toast when a download is grabbed + native OS notifications on completion/errors.
- **Terminal CLI (`dl`)**
  - Live TUI with colored progress bar, speed sparkline (`▁▂▃▄▅▆▇█`), ETA, interactive wizard (`dl -i`), and optional `aria2` / `curl` engines (`--engine aria2|curl`).

---

## Quick Install

### macOS & Linux
```bash
git clone https://github.com/kayusgold/dl-grabber.git
cd dl-grabber
./install.sh
```
*(On macOS, you can also run `python3 host/install_launchagent.py` to keep the background daemon running via `launchd`.)*

### Windows (PowerShell)
```powershell
git clone https://github.com/kayusgold/dl-grabber.git
cd dl-grabber
.\install.ps1
```

---

## Browser Extension Setup

### Chrome / Microsoft Edge / Brave / Chromium
1. Open `chrome://extensions` (or `edge://extensions` / `brave://extensions`).
2. Enable **Developer mode**.
3. Click **Load unpacked** and select the `extension/` folder inside `dl-grabber`.

### Mozilla Firefox
1. Run `./install.sh` (or `python3 host/install_host.py`), which generates `extension-firefox/` and registers the Firefox Native Messaging host.
2. Open `about:debugging#/runtime/this-firefox`.
3. Click **Load Temporary Add-on…** and select `extension-firefox/manifest.json`.

---

## CLI Usage

```bash
# Interactive setup wizard
dl -i

# Download with automatic IDM-style concurrency
dl "https://example.com/large-file.dmg"

# Custom folder, filename, and fixed concurrency
dl -d ~/Downloads -o archive.rar -c 6 "https://example.com/?download_file=123"

# Attach Terminal TUI to an active browser download
dl --attach <gid>

# Use optional aria2 or curl engine
dl --engine aria2 "https://example.com/file.iso"
```

---

## License

[MIT](LICENSE)
