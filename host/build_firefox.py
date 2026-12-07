#!/usr/bin/env python3
"""
Generates extension-firefox/ from extension/ with Firefox MV3 manifest fields
(browser_specific_settings.gecko.id and background.scripts).
"""

import json
import shutil
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_DIR / "extension"
DST_DIR = PROJECT_DIR / "extension-firefox"
FIREFOX_ID = "dl-grabber@kayusgold.dev"


def main() -> None:
    if DST_DIR.exists():
        shutil.rmtree(DST_DIR)
    shutil.copytree(SRC_DIR, DST_DIR)

    manifest_path = DST_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.pop("key", None)
    manifest["background"] = {"scripts": ["service-worker.js"]}
    manifest["browser_specific_settings"] = {
        "gecko": {
            "id": FIREFOX_ID,
            "strict_min_version": "128.0",
        }
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Built Firefox extension at: {DST_DIR}")


if __name__ == "__main__":
    main()
