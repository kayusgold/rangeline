# dl-grabber

Resumable, multi-connection download manager for macOS (`dl` CLI + Chrome Manifest V3 extension) powered by `aria2c` and `curl`.

## Structure

- `cli/dl` — Standalone Python CLI with live terminal UI, `--interactive` setup, auto-resume, macOS DNS fix, and `caffeinate` sleep prevention (symlinked to `~/.local/bin/dl`).
- `host/` — Chrome Native Messaging host (`dl_host.py`) managing a persistent background `aria2c` RPC daemon, plus `install_host.py`.
- `extension/` — Chrome Manifest V3 extension with auto-intercept, right-click `"Download with dl"`, cookie/referer forwarding, and live popup progress UI.

## Setup

1. Ensure `aria2` is installed:
   ```bash
   brew install aria2
   ```
2. Install/update the Chrome Native Messaging host:
   ```bash
   python3 host/install_host.py
   ```
3. Load the extension in Chrome:
   - Open `chrome://extensions`
   - Enable **Developer mode**
   - Click **Load unpacked** and select `/Users/kayusgold/Projects/dl-grabber/extension`

## CLI Usage

```bash
dl --interactive
dl -c 4 -d ~/Downloads "https://example.com/file.rar"
```
