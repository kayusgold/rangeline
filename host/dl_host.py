#!/usr/bin/env python3
"""
Chrome Native Messaging host for dl-chrome-grabber.
Manages the background dl-grabber work-stealing HTTP daemon (engine/daemon.py)
and exposes download enqueue/status/pause/resume/remove/Finder/Terminal actions.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

VERSION = "2.0.0"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.social_engine import probe_social_formats
DAEMON_SCRIPT = PROJECT_ROOT / "engine" / "daemon.py"
STATE_DIR = Path.home() / ".local" / "share" / "dl-grabber"
DAEMON_FILE = STATE_DIR / "native_daemon.json"
DEFAULT_DOWNLOAD_DIR = Path.home() / "Downloads"

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def daemon_request(port: int, secret: str, method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"X-DL-Token": secret}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=data,
        headers=headers,
        method=method,
    )
    with _NO_PROXY_OPENER.open(req, timeout=3.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def load_daemon_state() -> dict | None:
    if not DAEMON_FILE.exists():
        return None
    try:
        data = json.loads(DAEMON_FILE.read_text(encoding="utf-8"))
        res = daemon_request(int(data["port"]), data["secret"], "GET", "/health")
        if res.get("ok"):
            return data
    except Exception:
        pass
    return None


def ensure_daemon() -> dict:
    state = load_daemon_state()
    if state is not None:
        return state

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    DEFAULT_DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k.lower() not in ("http_proxy", "https_proxy", "all_proxy", "ftp_proxy")
    }

    py_bin = "/opt/homebrew/bin/python3" if os.path.isfile("/opt/homebrew/bin/python3") else sys.executable
    popen_kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "env": clean_env,
    }
    if platform.system() == "Windows":
        popen_kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200
        )
    else:
        popen_kwargs["start_new_session"] = True

    subprocess.Popen([py_bin, str(DAEMON_SCRIPT)], **popen_kwargs)

    for _ in range(40):
        state = load_daemon_state()
        if state is not None:
            return state
        time.sleep(0.1)

    raise RuntimeError("Timed out starting background dl-grabber daemon.")


def handle_message(msg: dict) -> dict:
    action = msg.get("action")

    if action == "ping":
        return {
            "ok": True,
            "version": VERSION,
            "engine": "work-steal",
            "defaultDir": str(DEFAULT_DOWNLOAD_DIR),
        }

    if action == "probe_formats":
        url = (msg.get("url") or "").strip()
        if not url:
            return {"ok": False, "error": "Missing URL"}
        return probe_social_formats(
            url=url,
            cookie_header=msg.get("cookies") or "",
            user_agent=msg.get("userAgent") or "",
            referer=msg.get("referer") or "",
        )

    if action == "enqueue":
        url = (msg.get("url") or "").strip()
        if not url:
            return {"ok": False, "error": "Missing URL"}

        state = ensure_daemon()
        conc = msg.get("concurrency") or "auto"
        if str(conc).lower() != "auto":
            try:
                conc = max(1, min(16, int(conc)))
            except ValueError:
                conc = "auto"

        dest_dir = os.path.expanduser(msg.get("dir") or str(DEFAULT_DOWNLOAD_DIR))
        headers = {}
        if msg.get("cookies"):
            headers["Cookie"] = msg["cookies"]
        if msg.get("referer"):
            headers["Referer"] = msg["referer"]
        if msg.get("userAgent"):
            headers["User-Agent"] = msg["userAgent"]

        return daemon_request(
            int(state["port"]),
            state["secret"],
            "POST",
            "/enqueue",
            {
                "url": url,
                "filename": (msg.get("filename") or "").strip() or None,
                "dir": dest_dir,
                "concurrency": conc,
                "headers": headers,
                "referer": msg.get("referer") or "",
                "autoUnpack": bool(msg.get("autoUnpack", False)),
                "quality": msg.get("quality") or "best",
                "engine": msg.get("engine"),
            },
        )

    if action == "status":
        state = ensure_daemon()
        res = daemon_request(int(state["port"]), state["secret"], "GET", "/status")
        res["daemonRunning"] = True
        return res

    if action in ("pause", "resume", "remove"):
        gid = msg.get("gid")
        if not gid:
            return {"ok": False, "error": "Missing gid"}
        state = ensure_daemon()
        return daemon_request(int(state["port"]), state["secret"], "POST", f"/{action}/{gid}", {})

    if action == "clear_completed":
        state = load_daemon_state()
        if state:
            daemon_request(int(state["port"]), state["secret"], "POST", "/clear", {})
        return {"ok": True}

    if action == "set_concurrency":
        state = load_daemon_state()
        if state:
            conc = msg.get("concurrency", "auto")
            daemon_request(int(state["port"]), state["secret"], "POST", "/concurrency", {"concurrency": conc})
        return {"ok": True}

    if action == "set_speed_limit":
        state = ensure_daemon()
        kbps = max(0, int(msg.get("kbps") or 0))
        return daemon_request(int(state["port"]), state["secret"], "POST", "/speed_limit", {"kbps": kbps})

    if action == "swap_url":
        gid = msg.get("gid")
        url = (msg.get("url") or "").strip()
        if not gid or not url:
            return {"ok": False, "error": "Missing gid or url"}
        state = ensure_daemon()
        headers = {}
        if msg.get("cookies"):
            headers["Cookie"] = msg["cookies"]
        if msg.get("referer"):
            headers["Referer"] = msg["referer"]
        if msg.get("userAgent"):
            headers["User-Agent"] = msg["userAgent"]
        return daemon_request(int(state["port"]), state["secret"], "POST", f"/swap_url/{gid}", {"url": url, "headers": headers})

    if action in ("verify", "unpack"):
        gid = msg.get("gid")
        if not gid:
            return {"ok": False, "error": "Missing gid"}
        state = ensure_daemon()
        return daemon_request(int(state["port"]), state["secret"], "POST", f"/{action}/{gid}", {})

    if action == "open_folder":
        path = msg.get("path") or ""
        dir_path = msg.get("dir") or str(DEFAULT_DOWNLOAD_DIR)
        system = platform.system()
        if system == "Darwin":
            if path and os.path.exists(path):
                subprocess.Popen(["open", "-R", path])
            else:
                subprocess.Popen(["open", dir_path])
        elif system == "Windows":
            if path and os.path.exists(path):
                subprocess.Popen(["explorer", "/select,", path])
            else:
                subprocess.Popen(["explorer", dir_path])
        else:
            subprocess.Popen(["xdg-open", dir_path])
        return {"ok": True}

    if action == "open_terminal":
        gid = (msg.get("gid") or "").strip()
        url = msg.get("url") or ""
        dir_path = msg.get("dir") or str(DEFAULT_DOWNLOAD_DIR)
        dl_bin = shutil.which("dl") or str(PROJECT_ROOT / "cli" / "dl")
        py_bin = "/opt/homebrew/bin/python3" if os.path.isfile("/opt/homebrew/bin/python3") else sys.executable
        if gid:
            args_str = f"--attach {json.dumps(gid)}"
        elif url:
            args_str = f"-d {json.dumps(dir_path)} {json.dumps(url)}"
        else:
            return {"ok": False, "error": "Missing gid or url"}

        system = platform.system()
        if system == "Darwin":
            cmd = f"{dl_bin} {args_str}"
            apple_script = f'tell application "Terminal" to do script {json.dumps(cmd)}'
            subprocess.Popen(["osascript", "-e", apple_script])
            subprocess.Popen(["open", "-a", "Terminal"])
        elif system == "Windows":
            cmd = f'"{py_bin}" "{PROJECT_ROOT / "cli" / "dl"}" {args_str}'
            subprocess.Popen(["cmd", "/c", "start", "cmd", "/k", cmd])
        else:
            cmd = f"{py_bin} {dl_bin} {args_str}"
            for term in ("x-terminal-emulator", "gnome-terminal", "konsole", "xfce4-terminal", "xterm"):
                tbin = shutil.which(term)
                if tbin:
                    if term == "gnome-terminal":
                        subprocess.Popen([tbin, "--", "bash", "-lc", f"{cmd}; exec bash"])
                    else:
                        subprocess.Popen([tbin, "-e", f"bash -lc '{cmd}; exec bash'"])
                    break
        return {"ok": True}

    return {"ok": False, "error": f"Unknown action: {action}"}


def read_native_message() -> dict | None:
    raw_len = sys.stdin.buffer.read(4)
    if not raw_len or len(raw_len) < 4:
        return None
    msg_len = struct.unpack("<I", raw_len)[0]
    raw_msg = sys.stdin.buffer.read(msg_len)
    if not raw_msg:
        return None
    return json.loads(raw_msg.decode("utf-8"))


def write_native_message(obj: dict) -> None:
    encoded = json.dumps(obj).encode("utf-8")
    sys.stdout.buffer.write(struct.pack("<I", len(encoded)))
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()


def main() -> int:
    while True:
        msg = read_native_message()
        if msg is None:
            break
        try:
            resp = handle_message(msg)
        except Exception as exc:
            resp = {"ok": False, "error": str(exc)}
        write_native_message(resp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
