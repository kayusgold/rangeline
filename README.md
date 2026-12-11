<p align="center">
  <img src="assets/rangeline-banner.png" alt="Rangeline — Every byte. At full speed." width="820" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/license-MIT-38D6A5?style=flat-square" alt="MIT License" />
  <img src="https://img.shields.io/badge/platforms-macOS%20%7C%20Linux%20%7C%20Windows-16BCE8?style=flat-square" alt="Platforms" />
  <img src="https://img.shields.io/badge/browsers-Chrome%20%7C%20Edge%20%7C%20Brave%20%7C%20Firefox-16BCE8?style=flat-square" alt="Browsers" />
  <img src="https://img.shields.io/badge/dependencies-zero%20(Python%20stdlib)-38D6A5?style=flat-square" alt="Zero Dependencies" />
</p>

**Rangeline** is a fast, resumable, multi-connection download manager for **macOS, Linux, and Windows**—pairing an adaptive work-stealing HTTP/HTTPS engine (`dl` CLI) with native browser extensions for **Chrome, Microsoft Edge, Brave, Chromium, and Mozilla Firefox**.

---

## Why Rangeline?

| Capability | Rangeline (`dl`) | Standard Browser | `curl` / `wget` | `aria2c` |
| :--- | :---: | :---: | :---: | :---: |
| **Adaptive `+1` work-stealing** | Yes (zero-drop ramp) | No | No | Static splits |
| **Safe resume (`ETag` / `Last-Modified` check)** | Yes | Partial | Basic | Yes |
| **Expired signed-link recovery (`401`/`403`/`410`)** | Yes (**Refresh Link**) | No | No | No |
| **Live browser → terminal attach (`dl --attach`)** | Yes | No | No | Manual RPC |
| **Live speed cap & concurrency adjustment** | Yes | No | Restart | Partial |
| **Zero external Python dependencies** | Yes (stdlib only) | — | C binary | C++ binary |

---

## Key Features

- **Adaptive Work-Stealing Engine (`-c auto`)**
  - Starts at `2` connections and steps up `+1` at a time only while throughput improves (≥ 5% gain) without ever dropping or resetting healthy streams.
  - Dynamically bisects the largest remaining in-flight byte range when a worker finishes early, preventing stalled tail connections at 99%.
  - Live concurrency upgrades and graceful downgrades mid-download from the browser popup.
- **Bulletproof Resume & Persistence**
  - Saves `.dlpart` + `.dlstate.json` every second and verifies `total_size`, `ETag`, and `Last-Modified` before resuming.
  - Persists all jobs in `~/.local/share/dl-grabber/jobs.json` across browser restarts, daemon restarts, and reboots.
- **Expired Link Recovery (`401` / `403` / `410`)**
  - Keeps your existing `.dlpart` progress when a presigned URL expires and provides **Refresh Link** (auto-swap from the source tab or inline paste).
- **Social Media & Video Downloads (`yt-dlp` + `ffmpeg`)**
  - Automatically detects **YouTube, X (Twitter), TikTok, Instagram, Facebook, Reddit, Vimeo, and Twitch** URLs.
  - Supports **Best, 1080p, 720p, 480p, and Audio MP3** quality presets, browser cookie forwarding for private/age-gated posts, right-click **"Download with Rangeline"** on pages/videos/images, and a one-click **This Tab** button in the popup.
- **Browser Integration (Chrome, Edge, Brave, Chromium, Firefox)**
  - Auto-intercepts downloads above a configurable size threshold (`All`, `10 MB`, `50 MB`, `100 MB`), forwards cookies/referer/user-agent, and adds a right-click **"Download with Rangeline"** menu.
  - Clean popup UI with Midnight + Electric Cyan theme (plus automatic light mode), collapsible **⚙ Settings**, **`⋮` overflow menu**, **Speed Cap**, **SHA-256** verification, **Auto-Unpack** (`.zip`, `.tar.*`, `.rar`), **Copy URL**, and **Open Terminal TUI**.
  - In-tab floating toast when a download is grabbed + native OS notifications on completion/errors.
- **Terminal CLI (`dl`)**
  - Live TUI with progress bar, speed sparkline (`▁▂▃▄▅▆▇█`), ETA, interactive wizard (`dl -i`), and optional `aria2` / `curl` engines (`--engine aria2|curl`).

---

## Quick Install

### macOS & Linux
```bash
git clone https://github.com/kayusgold/rangeline.git
cd rangeline
./install.sh
```
*(Optional on macOS: run `python3 host/install_launchagent.py` to keep the background daemon running via `launchd`.)*

### Windows (PowerShell)
```powershell
git clone https://github.com/kayusgold/rangeline.git
cd rangeline
.\install.ps1
```

---

## Browser Extension Setup

### Chrome / Microsoft Edge / Brave / Chromium
1. Open `chrome://extensions` (or `edge://extensions` / `brave://extensions`).
2. Enable **Developer mode**.
3. Click **Load unpacked** and select the `extension/` folder.

### Mozilla Firefox
1. Run `./install.sh` (or `python3 host/install_host.py`), which generates `extension-firefox/` and registers the Firefox Native Messaging host.
2. Open `about:debugging#/runtime/this-firefox`.
3. Click **Load Temporary Add-on…** and select `extension-firefox/manifest.json`.

---

## CLI Usage

```bash
# Interactive setup wizard
dl -i

# Download with adaptive work-stealing concurrency
dl "https://example.com/large-file.dmg"

# Custom folder, filename, and fixed concurrency
dl -d ~/Downloads -o archive.rar -c 6 "https://example.com/?download_file=123"

# Attach Terminal TUI to an active browser download
dl --attach <gid>

# Start Mobile Web UI & remote server for iPhone / Android
dl --serve --port 9696

# Use optional aria2 or curl engine
dl --engine aria2 "https://example.com/file.iso"
```

---

## iPhone & Android (Mobile Web UI & Share Sheet)

Run `dl --serve` on your Mac/PC/server to start the mobile-first PWA (`http://<LAN-IP>:9696/?token=...`):
- **iPhone (iOS Safari):** Open the URL → **Share → Add to Home Screen**, or create an Apple Shortcut (`Receive URLs from Share Sheet` → `Open URL` `http://<LAN-IP>:9696/?token=<TOKEN>&url=[Shortcut Input]`).
- **Android (Chrome):** Open the URL → **Install App** (registers as a native Android Share Target).
- Completed files can be downloaded directly to your phone with **Save to Device**.

---

## License

[MIT](LICENSE)
