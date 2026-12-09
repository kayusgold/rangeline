#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"

mkdir -p "$BIN_DIR"
chmod +x "$REPO_DIR/cli/dl" "$REPO_DIR/host/dl_host.py"
ln -sf "$REPO_DIR/cli/dl" "$BIN_DIR/dl"

python3 "$REPO_DIR/host/install_host.py"

if [[ "$(uname -s)" == "Darwin" ]]; then
  python3 "$REPO_DIR/host/build_macos_notifier.py" || true
  echo ""
  echo "Optional (macOS): To run the background daemon as a persistent LaunchAgent:"
  echo "  python3 \"$REPO_DIR/host/install_launchagent.py\""
fi

echo ""
echo "Done! Make sure $BIN_DIR is in your PATH."
echo "  - Chrome / Edge / Brave / Chromium: Load unpacked -> $REPO_DIR/extension"
echo "  - Firefox: Load Temporary Add-on -> $REPO_DIR/extension-firefox/manifest.json"
