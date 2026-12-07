#!/usr/bin/env python3
"""
Installs and loads a macOS LaunchAgent for the dl-grabber background daemon
so downloads survive Chrome restarts and Mac sleep/wake seamlessly.
"""

import os
import plistlib
import subprocess
import sys
from pathlib import Path

LABEL = "com.kayusgold.dl_grabber.daemon"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DAEMON_SCRIPT = PROJECT_ROOT / "engine" / "daemon.py"
STATE_DIR = Path.home() / ".local" / "share" / "dl-grabber"
PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def main() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)

    py_bin = "/opt/homebrew/bin/python3" if os.path.isfile("/opt/homebrew/bin/python3") else sys.executable

    plist_data = {
        "Label": LABEL,
        "ProgramArguments": [py_bin, str(DAEMON_SCRIPT)],
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(STATE_DIR / "daemon.log"),
        "StandardErrorPath": str(STATE_DIR / "daemon.log"),
        "EnvironmentVariables": {
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        },
    }

    with open(PLIST_PATH, "wb") as f:
        plistlib.dump(plist_data, f)

    uid = os.getuid()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(PLIST_PATH)], stderr=subprocess.DEVNULL)
    res = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(PLIST_PATH)], capture_output=True, text=True)
    if res.returncode != 0:
        print(f"Warning: launchctl bootstrap returned {res.returncode}: {res.stderr.strip()}")
    else:
        print(f"LaunchAgent installed and running: {PLIST_PATH}")


if __name__ == "__main__":
    main()
