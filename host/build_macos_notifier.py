#!/usr/bin/env python3
"""
Builds a lightweight, Dock-hidden macOS helper app (~/.local/share/dl-grabber/Rangeline.app)
so completion/error notifications display the Rangeline icon and clicking "Show"
reveals the downloaded file in Finder.
"""

import os
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
ICON_SRC = PROJECT_DIR / "extension" / "icons" / "icon-128.png"
APP_DIR = Path.home() / ".local" / "share" / "dl-grabber" / "Rangeline.app"

SWIFT_SRC = r"""
import Cocoa
import Foundation

class NotifierDelegate: NSObject, NSApplicationDelegate, NSUserNotificationCenterDelegate {
    let subtitle: String
    let message: String
    let filePath: String?
    let soundName: String?

    init(subtitle: String, message: String, filePath: String?, soundName: String?) {
        self.subtitle = subtitle
        self.message = message
        self.filePath = filePath
        self.soundName = soundName
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let center = NSUserNotificationCenter.default
        center.delegate = self

        let note = NSUserNotification()
        note.title = "Rangeline"
        note.subtitle = subtitle
        note.informativeText = message
        if let s = soundName, !s.isEmpty {
            note.soundName = s
        }
        if let fp = filePath, !fp.isEmpty {
            note.hasActionButton = true
            note.actionButtonTitle = "Show"
            note.userInfo = ["filePath": fp]
        }
        center.deliver(note)

        // Stay alive briefly if user clicks immediately, otherwise exit cleanly
        DispatchQueue.main.asyncAfter(deadline: .now() + 8.0) {
            NSApp.terminate(nil)
        }
    }

    func userNotificationCenter(_ center: NSUserNotificationCenter, shouldPresent notification: NSUserNotification) -> Bool {
        return true
    }

    func userNotificationCenter(_ center: NSUserNotificationCenter, didActivate notification: NSUserNotification) {
        if let fp = notification.userInfo?["filePath"] as? String, !fp.isEmpty {
            let url = URL(fileURLWithPath: fp)
            if FileManager.default.fileExists(atPath: fp) {
                NSWorkspace.shared.activateFileViewerSelecting([url])
            } else {
                NSWorkspace.shared.open(url.deletingLastPathComponent())
            }
        }
        NSApp.terminate(nil)
    }
}

let args = CommandLine.arguments
if args.count >= 3 {
    let subtitle = args[1]
    let message = args[2]
    let filePath = args.count >= 4 && !args[3].isEmpty ? args[3] : nil
    let soundName = args.count >= 5 && !args[4].isEmpty ? args[4] : nil

    let app = NSApplication.shared
    app.setActivationPolicy(.prohibited)
    let delegate = NotifierDelegate(subtitle: subtitle, message: message, filePath: filePath, soundName: soundName)
    app.delegate = delegate
    app.run()
}
"""


def build_icns(out_icns: Path) -> None:
    tmp = Path(tempfile.mkdtemp())
    try:
        iconset = tmp / "Rangeline.iconset"
        iconset.mkdir()
        for sz in (16, 32, 128):
            subprocess.run(
                ["sips", "-z", str(sz), str(sz), str(ICON_SRC), "--out", str(iconset / f"icon_{sz}x{sz}.png")],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )
            if sz * 2 <= 128:
                subprocess.run(
                    ["sips", "-z", str(sz * 2), str(sz * 2), str(ICON_SRC), "--out", str(iconset / f"icon_{sz}x{sz}@2x.png")],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=True,
                )
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out_icns)], check=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    if not shutil.which("swiftc") or not shutil.which("iconutil") or not ICON_SRC.exists():
        print("Skipping macOS notifier app build (swiftc/iconutil/icon missing).")
        return

    contents = APP_DIR / "Contents"
    macos_dir = contents / "MacOS"
    res_dir = contents / "Resources"
    macos_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)

    build_icns(res_dir / "Rangeline.icns")

    plist = {
        "CFBundleIdentifier": "com.kayusgold.rangeline.notifier",
        "CFBundleName": "Rangeline",
        "CFBundleDisplayName": "Rangeline",
        "CFBundleExecutable": "Rangeline",
        "CFBundleIconFile": "Rangeline",
        "CFBundlePackageType": "APPL",
        "CFBundleVersion": "2.0.0",
        "LSUIElement": True,
    }
    with open(contents / "Info.plist", "wb") as f:
        plistlib.dump(plist, f)

    with tempfile.NamedTemporaryFile("w", suffix=".swift", delete=False) as tf:
        tf.write(SWIFT_SRC)
        swift_path = tf.name

    try:
        bin_path = macos_dir / "Rangeline"
        subprocess.run(["swiftc", swift_path, "-O", "-o", str(bin_path)], check=True)
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(APP_DIR)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(f"Built macOS notifier app: {APP_DIR}")
    finally:
        os.unlink(swift_path)


if __name__ == "__main__":
    main()
