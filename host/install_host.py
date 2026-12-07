#!/usr/bin/env python3
"""Installs the Chrome Native Messaging host manifest for dl-chrome-grabber."""

import json
import os
from pathlib import Path

HOST_NAME = "com.kayusgold.dl_grabber"
PROJECT_DIR = Path(__file__).resolve().parent.parent
HOST_SCRIPT = PROJECT_DIR / "host" / "dl_host.py"
EXT_ID_FILE = PROJECT_DIR / "host" / "extension_id.txt"

BROWSER_TARGETS = [
    Path.home() / "Library/Application Support/Google/Chrome/NativeMessagingHosts",
    Path.home() / "Library/Application Support/Chromium/NativeMessagingHosts",
    Path.home() / "Library/Application Support/BraveSoftware/Brave-Browser/NativeMessagingHosts",
    Path.home() / "Library/Application Support/Microsoft Edge/NativeMessagingHosts",
    Path.home() / "Library/Application Support/Arc/User Data/NativeMessagingHosts",
]


def main() -> None:
    ext_id = EXT_ID_FILE.read_text(encoding="utf-8").strip()
    os.chmod(HOST_SCRIPT, 0o755)

    manifest = {
        "name": HOST_NAME,
        "description": "dl Chrome Download Grabber Native Messaging Host",
        "path": str(HOST_SCRIPT),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{ext_id}/"],
    }

    installed = []
    for target_dir in BROWSER_TARGETS:
        # Always install for Google Chrome; for others, install if browser profile dir exists
        if target_dir.parent.exists() or "Google/Chrome" in str(target_dir):
            target_dir.mkdir(parents=True, exist_ok=True)
            manifest_path = target_dir / f"{HOST_NAME}.json"
            manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            installed.append(str(manifest_path))

    print(f"Extension ID: {ext_id}")
    for path in installed:
        print(f"Installed host manifest: {path}")


if __name__ == "__main__":
    main()
