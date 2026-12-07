#!/usr/bin/env python3
"""
Cross-platform Native Messaging host installer for dl-grabber.
Supports macOS, Linux, and Windows for Chrome, Edge, Brave, Chromium, Arc, and Firefox.
"""

import json
import os
import platform
import subprocess
import sys
from pathlib import Path

HOST_NAME = "com.kayusgold.dl_grabber"
FIREFOX_EXT_ID = "dl-grabber@kayusgold.dev"
PROJECT_DIR = Path(__file__).resolve().parent.parent
HOST_SCRIPT = PROJECT_DIR / "host" / "dl_host.py"
HOST_BAT = PROJECT_DIR / "host" / "dl_host.bat"
EXT_ID_FILE = PROJECT_DIR / "host" / "extension_id.txt"


def install_posix(ext_id: str, system: str) -> None:
    os.chmod(HOST_SCRIPT, 0o755)

    chromium_manifest = {
        "name": HOST_NAME,
        "description": "dl-grabber Native Messaging Host",
        "path": str(HOST_SCRIPT),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{ext_id}/"],
    }
    firefox_manifest = {
        "name": HOST_NAME,
        "description": "dl-grabber Native Messaging Host",
        "path": str(HOST_SCRIPT),
        "type": "stdio",
        "allowed_extensions": [FIREFOX_EXT_ID],
    }

    if system == "Darwin":
        chromium_dirs = [
            Path.home() / "Library/Application Support/Google/Chrome/NativeMessagingHosts",
            Path.home() / "Library/Application Support/Chromium/NativeMessagingHosts",
            Path.home() / "Library/Application Support/BraveSoftware/Brave-Browser/NativeMessagingHosts",
            Path.home() / "Library/Application Support/Microsoft Edge/NativeMessagingHosts",
            Path.home() / "Library/Application Support/Arc/User Data/NativeMessagingHosts",
        ]
        firefox_dirs = [
            Path.home() / "Library/Application Support/Mozilla/NativeMessagingHosts",
        ]
        always_first = "Google/Chrome"
    else:
        chromium_dirs = [
            Path.home() / ".config/google-chrome/NativeMessagingHosts",
            Path.home() / ".config/chromium/NativeMessagingHosts",
            Path.home() / ".config/BraveSoftware/Brave-Browser/NativeMessagingHosts",
            Path.home() / ".config/microsoft-edge/NativeMessagingHosts",
        ]
        firefox_dirs = [
            Path.home() / ".mozilla/native-messaging-hosts",
        ]
        always_first = "google-chrome"

    for d in chromium_dirs:
        if d.parent.exists() or always_first in str(d):
            d.mkdir(parents=True, exist_ok=True)
            p = d / f"{HOST_NAME}.json"
            p.write_text(json.dumps(chromium_manifest, indent=2) + "\n", encoding="utf-8")
            print(f"Installed Chromium host manifest: {p}")

    for d in firefox_dirs:
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{HOST_NAME}.json"
        p.write_text(json.dumps(firefox_manifest, indent=2) + "\n", encoding="utf-8")
        print(f"Installed Firefox host manifest:  {p}")


def install_windows(ext_id: str) -> None:
    import winreg  # type: ignore

    state_dir = Path.home() / ".local" / "share" / "dl-grabber"
    state_dir.mkdir(parents=True, exist_ok=True)

    chromium_json = state_dir / f"{HOST_NAME}.chromium.json"
    firefox_json = state_dir / f"{HOST_NAME}.firefox.json"

    chromium_json.write_text(
        json.dumps(
            {
                "name": HOST_NAME,
                "description": "dl-grabber Native Messaging Host",
                "path": str(HOST_BAT),
                "type": "stdio",
                "allowed_origins": [f"chrome-extension://{ext_id}/"],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    firefox_json.write_text(
        json.dumps(
            {
                "name": HOST_NAME,
                "description": "dl-grabber Native Messaging Host",
                "path": str(HOST_BAT),
                "type": "stdio",
                "allowed_extensions": [FIREFOX_EXT_ID],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    reg_targets = [
        (rf"Software\Google\Chrome\NativeMessagingHosts\{HOST_NAME}", str(chromium_json)),
        (rf"Software\Microsoft\Edge\NativeMessagingHosts\{HOST_NAME}", str(chromium_json)),
        (rf"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\{HOST_NAME}", str(chromium_json)),
        (rf"Software\Mozilla\NativeMessagingHosts\{HOST_NAME}", str(firefox_json)),
    ]
    for key_path, manifest_file in reg_targets:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, manifest_file)
        print(f"Registered HKCU\\{key_path} -> {manifest_file}")


def main() -> None:
    ext_id = EXT_ID_FILE.read_text(encoding="utf-8").strip()
    print(f"Chromium Extension ID: {ext_id}")
    print(f"Firefox Extension ID:  {FIREFOX_EXT_ID}")

    system = platform.system()
    if system == "Windows":
        install_windows(ext_id)
    else:
        install_posix(ext_id, system)

    # Also build extension-firefox/
    build_ff = PROJECT_DIR / "host" / "build_firefox.py"
    if build_ff.exists():
        subprocess.run([sys.executable, str(build_ff)], check=True)


if __name__ == "__main__":
    main()
