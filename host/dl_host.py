#!/usr/bin/env python3
"""
Chrome Native Messaging host for dl-chrome-grabber.
Manages a persistent background aria2c RPC daemon and exposes download
enqueue/status/pause/resume/remove/Finder actions over stdin/stdout JSON.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

VERSION = "1.0.0"
STATE_DIR = Path.home() / ".local" / "share" / "dl-grabber"
DAEMON_FILE = STATE_DIR / "daemon.json"
SESSION_FILE = STATE_DIR / "aria2.session"
DEFAULT_DOWNLOAD_DIR = Path.home() / "Downloads"

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def find_aria2c() -> str | None:
    for candidate in (
        shutil.which("aria2c"),
        "/opt/homebrew/bin/aria2c",
        "/usr/local/bin/aria2c",
    ):
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def rpc_call(port: int, secret: str, method: str, params: list | None = None) -> dict:
    payload = {
        "jsonrpc": "2.0",
        "id": "dl-host",
        "method": method,
        "params": [f"token:{secret}"] + (params or []),
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/jsonrpc",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with _NO_PROXY_OPENER.open(req, timeout=2.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def load_daemon_state() -> dict | None:
    if not DAEMON_FILE.exists():
        return None
    try:
        data = json.loads(DAEMON_FILE.read_text(encoding="utf-8"))
        rpc_call(data["port"], data["secret"], "aria2.getVersion")
        return data
    except Exception:
        return None


def ensure_daemon() -> dict:
    state = load_daemon_state()
    if state is not None:
        return state

    aria2_bin = find_aria2c()
    if not aria2_bin:
        raise RuntimeError("aria2c not found. Install with: brew install aria2")

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    DEFAULT_DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    if not SESSION_FILE.exists():
        SESSION_FILE.write_text("", encoding="utf-8")

    port = find_free_port()
    secret = secrets.token_hex(12)

    cmd = [
        aria2_bin,
        "--enable-rpc=true",
        "--rpc-listen-all=false",
        f"--rpc-listen-port={port}",
        f"--rpc-secret={secret}",
        "--continue=true",
        "--async-dns=false",
        "--disable-ipv6=true",
        "--content-disposition-default-utf8=true",
        "--max-concurrent-downloads=5",
        "--max-connection-per-server=4",
        "--split=4",
        "--min-split-size=10M",
        "--max-tries=0",
        "--retry-wait=5",
        "--lowest-speed-limit=10K",
        "--connect-timeout=15",
        "--timeout=30",
        "--auto-file-renaming=false",
        "--allow-overwrite=false",
        f"--dir={DEFAULT_DOWNLOAD_DIR}",
        f"--input-file={SESSION_FILE}",
        f"--save-session={SESSION_FILE}",
        "--save-session-interval=10",
        "--quiet=true",
    ]

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k.lower() not in ("http_proxy", "https_proxy", "all_proxy", "ftp_proxy")
    }

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=clean_env,
        start_new_session=True,
    )

    for _ in range(40):
        try:
            rpc_call(port, secret, "aria2.getVersion")
            state = {"port": port, "secret": secret, "pid": proc.pid}
            DAEMON_FILE.write_text(json.dumps(state), encoding="utf-8")
            return state
        except Exception:
            time.sleep(0.1)

    raise RuntimeError("Timed out starting background aria2c daemon.")


def normalize_item(raw: dict) -> dict:
    files = raw.get("files") or []
    path = files[0].get("path", "") if files else ""
    uris = files[0].get("uris") or [] if files else []
    url = uris[0].get("uri", "") if uris else ""
    filename = Path(path).name if path else (Path(url.split("?")[0]).name or "download")
    dir_path = str(Path(path).parent) if path else str(DEFAULT_DOWNLOAD_DIR)
    return {
        "gid": raw.get("gid", ""),
        "status": raw.get("status", "waiting"),
        "filename": filename,
        "dir": dir_path,
        "path": path,
        "url": url,
        "totalLength": int(raw.get("totalLength", 0)),
        "completedLength": int(raw.get("completedLength", 0)),
        "downloadSpeed": int(raw.get("downloadSpeed", 0)),
        "connections": int(raw.get("connections", 0)),
        "errorCode": raw.get("errorCode", "0"),
        "errorMessage": raw.get("errorMessage", ""),
    }


def probe_filename(url: str) -> str | None:
    try:
        out = subprocess.check_output(
            ["curl", "-sL", "-D", "-", "-o", "/dev/null", "-r", "0-0", "--max-time", "5", url],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        for line in out.splitlines():
            low = line.lower()
            if low.startswith("content-disposition:") and "filename=" in low:
                part = line.split("filename=", 1)[1].strip().strip('"; ')
                if part:
                    return Path(part).name
    except Exception:
        pass
    return None


def handle_message(msg: dict) -> dict:
    action = msg.get("action")

    if action == "ping":
        return {
            "ok": True,
            "version": VERSION,
            "aria2": find_aria2c() is not None,
            "defaultDir": str(DEFAULT_DOWNLOAD_DIR),
        }

    if action == "enqueue":
        url = (msg.get("url") or "").strip()
        if not url:
            return {"ok": False, "error": "Missing URL"}
        state = ensure_daemon()
        conc = max(1, min(16, int(msg.get("concurrency") or 4)))
        dest_dir = os.path.expanduser(msg.get("dir") or str(DEFAULT_DOWNLOAD_DIR))
        os.makedirs(dest_dir, exist_ok=True)

        opts: dict[str, object] = {
            "dir": dest_dir,
            "max-connection-per-server": str(conc),
            "split": str(conc),
        }
        filename = (msg.get("filename") or "").strip() or (probe_filename(url) or "")
        if filename:
            opts["out"] = Path(filename).name

        headers = []
        if msg.get("cookies"):
            headers.append(f"Cookie: {msg['cookies']}")
        if msg.get("referer"):
            headers.append(f"Referer: {msg['referer']}")
        if msg.get("userAgent"):
            headers.append(f"User-Agent: {msg['userAgent']}")
        if headers:
            opts["header"] = headers

        res = rpc_call(state["port"], state["secret"], "aria2.addUri", [[url], opts])
        return {"ok": True, "gid": res.get("result")}

    if action == "status":
        state = load_daemon_state()
        if state is None:
            return {"ok": True, "items": [], "daemonRunning": False}
        port, secret = state["port"], state["secret"]
        active = rpc_call(port, secret, "aria2.tellActive").get("result", [])
        waiting = rpc_call(port, secret, "aria2.tellWaiting", [0, 50]).get("result", [])
        stopped = rpc_call(port, secret, "aria2.tellStopped", [0, 30]).get("result", [])
        items = [normalize_item(x) for x in (active + waiting + list(reversed(stopped)))]
        return {"ok": True, "items": items, "daemonRunning": True}

    if action in ("pause", "resume", "remove"):
        gid = msg.get("gid")
        if not gid:
            return {"ok": False, "error": "Missing gid"}
        state = ensure_daemon()
        port, secret = state["port"], state["secret"]
        if action == "pause":
            rpc_call(port, secret, "aria2.forcePause", [gid])
        elif action == "resume":
            rpc_call(port, secret, "aria2.unpause", [gid])
        elif action == "remove":
            try:
                rpc_call(port, secret, "aria2.forceRemove", [gid])
            except Exception:
                pass
            try:
                rpc_call(port, secret, "aria2.removeDownloadResult", [gid])
            except Exception:
                pass
        return {"ok": True}

    if action == "clear_completed":
        state = load_daemon_state()
        if state:
            rpc_call(state["port"], state["secret"], "aria2.purgeDownloadResult")
        return {"ok": True}

    if action == "open_folder":
        path = msg.get("path") or ""
        dir_path = msg.get("dir") or str(DEFAULT_DOWNLOAD_DIR)
        if path and os.path.exists(path):
            subprocess.Popen(["open", "-R", path])
        else:
            subprocess.Popen(["open", dir_path])
        return {"ok": True}

    if action == "open_terminal":
        gid = (msg.get("gid") or "").strip()
        url = msg.get("url") or ""
        dir_path = msg.get("dir") or str(DEFAULT_DOWNLOAD_DIR)
        dl_bin = shutil.which("dl") or str(Path.home() / ".local" / "bin" / "dl")
        if gid:
            cmd = f"{dl_bin} --attach {json.dumps(gid)}"
        elif url:
            cmd = f"{dl_bin} -d {json.dumps(dir_path)} {json.dumps(url)}"
        else:
            return {"ok": False, "error": "Missing gid or url"}
        apple_script = f'tell application "Terminal" to do script {json.dumps(cmd)}'
        subprocess.Popen(["osascript", "-e", apple_script])
        subprocess.Popen(["open", "-a", "Terminal"])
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
