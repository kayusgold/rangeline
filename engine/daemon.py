#!/usr/bin/env python3
"""
Background HTTP/JSON daemon for dl-grabber using RangeDownloader.
Bound strictly to 127.0.0.1 with a random per-session token.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.range_engine import RangeDownloader
from engine.social_engine import SocialDownloader, is_social_url, probe_social_formats

STATE_DIR = Path.home() / ".local" / "share" / "dl-grabber"
DAEMON_FILE = STATE_DIR / "native_daemon.json"
JOBS_FILE = STATE_DIR / "jobs.json"
REMOTE_TOKEN_FILE = STATE_DIR / "remote_token.txt"
WEB_UI_FILE = PROJECT_ROOT / "engine" / "web_ui.html"
ICON_FILE = PROJECT_ROOT / "extension" / "icons" / "icon-128.png"
DEFAULT_DOWNLOAD_DIR = Path.home() / "Downloads"


class JobRecord:
    def __init__(self, gid: str, dl: RangeDownloader, referer: str = "", auto_unpack: bool = False) -> None:
        self.gid = gid
        self.dl = dl
        self.referer = referer or dl.headers.get("Referer", "")
        self.auto_unpack = auto_unpack
        self.unpack_status = ""
        self.thread: threading.Thread | None = None
        self.last_bytes = dl.completed_bytes
        self.last_time = time.monotonic()
        self.speed = 0

    def to_dict(self) -> dict:
        now = time.monotonic()
        cur_bytes = self.dl.completed_bytes
        dt = now - self.last_time
        if dt >= 0.4:
            if isinstance(self.dl, SocialDownloader) and self.dl.current_speed > 0:
                self.speed = self.dl.current_speed
            else:
                self.speed = max(0, int((cur_bytes - self.last_bytes) / dt))
            self.last_bytes = cur_bytes
            self.last_time = now

        status_map = {
            "connecting": "waiting",
            "downloading": "active",
            "paused": "paused",
            "completed": "complete",
            "error": "error",
        }
        return {
            "gid": self.gid,
            "status": status_map.get(self.dl.status, self.dl.status),
            "filename": self.dl.filename,
            "dir": self.dl.dest_dir,
            "path": str(self.dl.final_path),
            "url": self.dl.url,
            "referer": self.referer,
            "totalLength": self.dl.total_size,
            "completedLength": cur_bytes,
            "downloadSpeed": self.speed if self.dl.status == "downloading" else 0,
            "connections": self.dl.active_workers,
            "targetConns": self.dl.target_conns,
            "autoMode": self.dl.auto_mode,
            "expired": self.dl.expired,
            "sha256": self.dl.sha256,
            "autoUnpack": self.auto_unpack,
            "unpackStatus": self.unpack_status,
            "errorCode": "1" if self.dl.status == "error" else "0",
            "errorMessage": self.dl.error_message,
        }


def send_notification(subtitle: str, message: str, sound: str = "Glass", file_path: str = "") -> None:
    system = platform.system()
    try:
        if system == "Darwin":
            notifier_bin = STATE_DIR / "Rangeline.app" / "Contents" / "MacOS" / "Rangeline"
            if notifier_bin.exists():
                subprocess.Popen(
                    [str(notifier_bin), subtitle, message, file_path, sound],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                script = (
                    f'display notification {json.dumps(message)} '
                    f'with title "Rangeline" subtitle {json.dumps(subtitle)} '
                    f'sound name {json.dumps(sound)}'
                )
                subprocess.Popen(["/usr/bin/osascript", "-e", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif system == "Linux" and shutil.which("notify-send"):
            subprocess.Popen(["notify-send", f"Rangeline — {subtitle}", message], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def unpack_archive(file_path: Path) -> str:
    """Safely extract .zip, .tar.*, or .rar into a subfolder next to the archive."""
    if not file_path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")
    name_low = file_path.name.lower()
    out_dir = file_path.parent / file_path.stem
    out_dir.mkdir(parents=True, exist_ok=True)
    out_resolved = out_dir.resolve()

    if name_low.endswith(".zip"):
        if platform.system() == "Darwin" and os.path.exists("/usr/bin/ditto"):
            subprocess.run(["/usr/bin/ditto", "-x", "-k", str(file_path), str(out_dir)], check=True)
        else:
            with zipfile.ZipFile(file_path, "r") as zf:
                for member in zf.infolist():
                    target = (out_dir / member.filename).resolve()
                    if not str(target).startswith(str(out_resolved)):
                        raise RuntimeError(f"Blocked unsafe zip path: {member.filename}")
                zf.extractall(out_dir)
        return f"Extracted to {out_dir.name}/"

    if name_low.endswith((".tar.gz", ".tgz", ".tar.bz2", ".tar.xz", ".tar")):
        with tarfile.open(file_path, "r:*") as tf:
            tf.extractall(out_dir, filter="data")
        return f"Extracted to {out_dir.name}/"

    if name_low.endswith(".rar"):
        for tool in ("unar", "unrar", "7z"):
            bin_path = shutil.which(tool) or (f"/opt/homebrew/bin/{tool}" if os.path.exists(f"/opt/homebrew/bin/{tool}") else None)
            if bin_path:
                if tool == "unar":
                    subprocess.run([bin_path, "-o", str(out_dir), str(file_path)], check=True)
                elif tool == "unrar":
                    subprocess.run([bin_path, "x", "-o+", str(file_path), str(out_dir) + os.sep], check=True)
                else:
                    subprocess.run([bin_path, "x", str(file_path), f"-o{out_dir}", "-y"], check=True)
                return f"Extracted to {out_dir.name}/"
        raise RuntimeError("No .rar extractor found (install unar / unrar / 7z)")
    raise RuntimeError(f"Unsupported archive format: {file_path.suffix}")


class DaemonState:
    def __init__(self, secret: str) -> None:
        self.secret = secret
        self.lock = threading.Lock()
        self.jobs: dict[str, JobRecord] = {}
        self.speed_limit_kbps = 0
        self.load_jobs()

    def _hydrate_from_dlstate(self, dl: RangeDownloader) -> None:
        """Populate total_size and completed_bytes from .dlstate.json when paused/restarted."""
        if dl.state_path.exists():
            try:
                saved = json.loads(dl.state_path.read_text(encoding="utf-8"))
                total = int(saved.get("total_size") or 0)
                segs = saved.get("segments") or []
                remaining = sum(max(0, int(b) - int(c) + 1) for _, b, c in segs)
                dl.total_size = total
                dl.completed_bytes = max(0, total - remaining) if total > 0 else 0
            except Exception:
                pass

    def save_jobs(self) -> None:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with self.lock:
            serialized = []
            for gid, rec in self.jobs.items():
                dl = rec.dl
                serialized.append({
                    "gid": gid,
                    "url": dl.url,
                    "dest_dir": dl.dest_dir,
                    "filename": dl.filename,
                    "concurrency": "auto" if dl.auto_mode else dl.target_conns,
                    "headers": dl.headers,
                    "status": dl.status,
                    "total_size": dl.total_size,
                    "completed_bytes": dl.completed_bytes,
                    "error_message": dl.error_message,
                    "referer": rec.referer,
                    "sha256": dl.sha256,
                    "expired": dl.expired,
                    "auto_unpack": rec.auto_unpack,
                    "unpack_status": rec.unpack_status,
                    "engine": "social" if isinstance(dl, SocialDownloader) else "native",
                    "quality": getattr(dl, "quality", "best"),
                })
        tmp = Path(f"{JOBS_FILE}.tmp")
        tmp.write_text(json.dumps(serialized, indent=2), encoding="utf-8")
        os.replace(tmp, JOBS_FILE)

    def load_jobs(self) -> None:
        known_paths: set[str] = set()
        if JOBS_FILE.exists():
            try:
                entries = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
                for item in entries:
                    gid = item["gid"]
                    eng = item.get("engine") or ("social" if is_social_url(item["url"]) else "native")
                    if eng == "social":
                        dl = SocialDownloader(
                            url=item["url"],
                            dest_dir=item["dest_dir"],
                            filename=item.get("filename"),
                            quality=item.get("quality", "best"),
                            headers=item.get("headers") or {},
                            concurrency=item.get("concurrency", 4),
                        )
                    else:
                        dl = RangeDownloader(
                            url=item["url"],
                            dest_dir=item["dest_dir"],
                            filename=item.get("filename"),
                            concurrency=item.get("concurrency", "auto"),
                            headers=item.get("headers") or {},
                        )
                    saved_status = item.get("status", "paused")
                    if saved_status == "completed" and dl.final_path.exists():
                        dl.status = "completed"
                        dl.total_size = int(item.get("total_size") or dl.final_path.stat().st_size)
                        dl.completed_bytes = dl.total_size
                    elif saved_status == "error":
                        dl.status = "error"
                        dl.error_message = item.get("error_message", "")
                        self._hydrate_from_dlstate(dl)
                    else:
                        dl.status = "paused"
                        dl.total_size = int(item.get("total_size") or 0)
                        dl.completed_bytes = int(item.get("completed_bytes") or 0)
                        self._hydrate_from_dlstate(dl)
                    dl.sha256 = item.get("sha256", "")
                    dl.expired = bool(item.get("expired", False))
                    rec = JobRecord(
                        gid,
                        dl,
                        referer=item.get("referer", ""),
                        auto_unpack=bool(item.get("auto_unpack", False)),
                    )
                    rec.unpack_status = item.get("unpack_status", "")
                    self.jobs[gid] = rec
                    known_paths.add(str(dl.final_path))
            except Exception:
                pass

        # Auto-recover any orphaned .dlstate.json + .dlpart files in ~/Downloads
        if DEFAULT_DOWNLOAD_DIR.exists():
            for st_file in sorted(DEFAULT_DOWNLOAD_DIR.glob("*.dlstate.json")):
                try:
                    final_name = st_file.name[:-len(".dlstate.json")]
                    final_path = DEFAULT_DOWNLOAD_DIR / final_name
                    part_path = Path(f"{final_path}.dlpart")
                    if str(final_path) in known_paths or not part_path.exists():
                        continue
                    saved = json.loads(st_file.read_text(encoding="utf-8"))
                    url = saved.get("url")
                    if not url:
                        continue
                    gid = secrets.token_hex(8)
                    dl = RangeDownloader(
                        url=url,
                        dest_dir=str(DEFAULT_DOWNLOAD_DIR),
                        filename=final_name,
                        concurrency="auto",
                    )
                    dl.status = "paused"
                    self._hydrate_from_dlstate(dl)
                    rec = JobRecord(gid, dl)
                    self.jobs[gid] = rec
                    known_paths.add(str(final_path))
                except Exception:
                    pass

        if self.jobs:
            self.save_jobs()

    def _run_and_persist(self, rec: JobRecord) -> None:
        try:
            ok = rec.dl.run()
            if ok:
                if rec.auto_unpack:
                    try:
                        rec.unpack_status = unpack_archive(rec.dl.final_path)
                    except Exception as exc:
                        rec.unpack_status = f"Unpack failed: {exc}"
                send_notification("Download complete", rec.dl.filename, sound="Glass", file_path=str(rec.dl.final_path))
            elif rec.dl.expired:
                send_notification("Link expired — click Refresh", rec.dl.filename, sound="Basso")
            elif rec.dl.status == "error":
                send_notification("Download failed", rec.dl.filename, sound="Basso")
        finally:
            self.save_jobs()

    def start_job(
        self,
        *,
        url: str,
        dest_dir: str,
        filename: str | None = None,
        concurrency: str | int = "auto",
        headers: dict[str, str] | None = None,
        referer: str = "",
        auto_unpack: bool = False,
        quality: str = "best",
        engine: str | None = None,
    ) -> str:
        gid = secrets.token_hex(8)
        use_social = (engine == "social") or (engine is None and is_social_url(url))
        if use_social:
            dl = SocialDownloader(
                url=url,
                dest_dir=dest_dir,
                filename=filename or None,
                quality=quality,
                headers=headers,
                max_speed_kbps=self.speed_limit_kbps,
                concurrency=concurrency,
            )
        else:
            dl = RangeDownloader(
                url=url,
                dest_dir=dest_dir,
                filename=filename or None,
                concurrency=concurrency,
                headers=headers,
                max_speed_kbps=self.speed_limit_kbps,
            )
        rec = JobRecord(gid, dl, referer=referer, auto_unpack=auto_unpack)
        with self.lock:
            self.jobs[gid] = rec
        self.save_jobs()
        t = threading.Thread(target=self._run_and_persist, args=(rec,), daemon=True)
        rec.thread = t
        t.start()
        return gid

    def resume_job(self, gid: str, new_url: str | None = None, new_headers: dict[str, str] | None = None) -> bool:
        with self.lock:
            rec = self.jobs.get(gid)
            if not rec:
                return False
            old = rec.dl
            merged_headers = dict(old.headers)
            if new_headers:
                merged_headers.update(new_headers)
                if new_headers.get("Referer"):
                    rec.referer = new_headers["Referer"]
            target_url = new_url or old.url
            if isinstance(old, SocialDownloader) or is_social_url(target_url):
                new_dl = SocialDownloader(
                    url=target_url,
                    dest_dir=old.dest_dir,
                    filename=old.requested_filename,
                    quality=getattr(old, "quality", "best"),
                    headers=merged_headers,
                    max_speed_kbps=self.speed_limit_kbps,
                    concurrency=old.target_conns,
                )
            else:
                new_dl = RangeDownloader(
                    url=target_url,
                    dest_dir=old.dest_dir,
                    filename=old.requested_filename or old.filename,
                    concurrency="auto" if old.auto_mode else old.target_conns,
                    headers=merged_headers,
                    max_speed_kbps=self.speed_limit_kbps,
                )
                self._hydrate_from_dlstate(new_dl)
            rec.dl = new_dl
            rec.last_bytes = new_dl.completed_bytes
            rec.last_time = time.monotonic()
            t = threading.Thread(target=self._run_and_persist, args=(rec,), daemon=True)
            rec.thread = t
            t.start()
        self.save_jobs()
        return True


def make_handler(state: DaemonState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _auth_ok(self) -> bool:
            if self.headers.get("X-DL-Token") == state.secret:
                return True
            auth = self.headers.get("Authorization") or ""
            if auth.startswith("Bearer ") and auth[7:].strip() == state.secret:
                return True
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if (qs.get("token") or [""])[0] == state.secret:
                return True
            return False

        def _send_bytes(self, code: int, content_type: str, data: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _send_json(self, code: int, obj: dict) -> None:
            self._send_bytes(code, "application/json", json.dumps(obj).encode("utf-8"))

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            route = parsed.path

            # Public static UI & PWA assets (API calls still require token)
            if route == "/" and WEB_UI_FILE.exists():
                self._send_bytes(200, "text/html; charset=utf-8", WEB_UI_FILE.read_bytes())
                return
            if route == "/icon.png" and ICON_FILE.exists():
                self._send_bytes(200, "image/png", ICON_FILE.read_bytes())
                return
            if route == "/manifest.webmanifest":
                manifest = {
                    "name": "Rangeline",
                    "short_name": "Rangeline",
                    "start_url": "/",
                    "display": "standalone",
                    "background_color": "#101820",
                    "theme_color": "#101820",
                    "icons": [{"src": "/icon.png", "sizes": "128x128", "type": "image/png"}],
                    "share_target": {
                        "action": "/",
                        "method": "GET",
                        "params": {"url": "url", "text": "url", "title": "title"},
                    },
                }
                self._send_bytes(200, "application/manifest+json", json.dumps(manifest).encode("utf-8"))
                return

            if not self._auth_ok():
                self._send_json(401, {"ok": False, "error": "Unauthorized"})
                return
            if route == "/health":
                self._send_json(200, {"ok": True, "version": "2.0.0"})
                return
            if route == "/status":
                with state.lock:
                    items = [rec.to_dict() for rec in reversed(list(state.jobs.values()))]
                self._send_json(200, {"ok": True, "items": items})
                return
            if route.startswith("/status/"):
                gid = route.split("/status/", 1)[1]
                with state.lock:
                    rec = state.jobs.get(gid)
                if not rec:
                    self._send_json(404, {"ok": False, "error": "Not found"})
                    return
                self._send_json(200, {"ok": True, "item": rec.to_dict()})
                return
            if route.startswith("/download/"):
                gid = route.split("/download/", 1)[1]
                with state.lock:
                    rec = state.jobs.get(gid)
                if not rec or not rec.dl.final_path.exists():
                    self._send_json(404, {"ok": False, "error": "File not found"})
                    return
                fp = rec.dl.final_path
                ctype, _ = mimetypes.guess_type(str(fp))
                self.send_response(200)
                self.send_header("Content-Type", ctype or "application/octet-stream")
                self.send_header("Content-Length", str(fp.stat().st_size))
                self.send_header("Content-Disposition", f'attachment; filename="{fp.name}"')
                self.end_headers()
                with open(fp, "rb") as f:
                    while True:
                        buf = f.read(256 * 1024)
                        if not buf:
                            break
                        self.wfile.write(buf)
                return
            self._send_json(404, {"ok": False, "error": "Unknown endpoint"})

        def do_POST(self) -> None:
            if not self._auth_ok():
                self._send_json(401, {"ok": False, "error": "Unauthorized"})
                return
            body = self._read_json()

            if self.path == "/probe":
                url = (body.get("url") or "").strip()
                if not url:
                    self._send_json(400, {"ok": False, "error": "Missing url"})
                    return
                self._send_json(200, probe_social_formats(url))
                return

            if self.path == "/enqueue":
                url = (body.get("url") or "").strip()
                if not url:
                    self._send_json(400, {"ok": False, "error": "Missing url"})
                    return
                gid = state.start_job(
                    url=url,
                    dest_dir=body.get("dir") or str(Path.home() / "Downloads"),
                    filename=body.get("filename"),
                    concurrency=body.get("concurrency") or "auto",
                    headers=body.get("headers") or {},
                    referer=body.get("referer") or "",
                    auto_unpack=bool(body.get("autoUnpack", False)),
                    quality=body.get("quality") or "best",
                    engine=body.get("engine"),
                )
                self._send_json(200, {"ok": True, "gid": gid})
                return

            if self.path.startswith("/pause/"):
                gid = self.path.split("/pause/", 1)[1]
                with state.lock:
                    rec = state.jobs.get(gid)
                if rec:
                    rec.dl.pause()
                    state.save_jobs()
                self._send_json(200, {"ok": True})
                return

            if self.path.startswith("/resume/"):
                gid = self.path.split("/resume/", 1)[1]
                ok = state.resume_job(gid)
                self._send_json(200 if ok else 404, {"ok": ok})
                return

            if self.path.startswith("/remove/"):
                gid = self.path.split("/remove/", 1)[1]
                with state.lock:
                    rec = state.jobs.pop(gid, None)
                if rec:
                    rec.dl.stop()
                    for p in (rec.dl.part_path, rec.dl.state_path):
                        if p.exists():
                            try:
                                p.unlink()
                            except Exception:
                                pass
                    state.save_jobs()
                self._send_json(200, {"ok": True})
                return

            if self.path == "/clear":
                with state.lock:
                    for gid in [k for k, v in state.jobs.items() if v.dl.status in ("completed", "error")]:
                        del state.jobs[gid]
                state.save_jobs()
                self._send_json(200, {"ok": True})
                return

            if self.path == "/concurrency":
                conc = body.get("concurrency", "auto")
                with state.lock:
                    for rec in state.jobs.values():
                        if rec.dl.status in ("connecting", "downloading", "paused"):
                            rec.dl.set_concurrency(conc)
                self._send_json(200, {"ok": True})
                return

            if self.path == "/speed_limit":
                kbps = max(0, int(body.get("kbps") or 0))
                state.speed_limit_kbps = kbps
                with state.lock:
                    for rec in state.jobs.values():
                        rec.dl.set_speed_limit(kbps)
                self._send_json(200, {"ok": True, "kbps": kbps})
                return

            if self.path.startswith("/swap_url/"):
                gid = self.path.split("/swap_url/", 1)[1]
                new_url = (body.get("url") or "").strip()
                if not new_url:
                    self._send_json(400, {"ok": False, "error": "Missing url"})
                    return
                ok = state.resume_job(gid, new_url=new_url, new_headers=body.get("headers") or {})
                self._send_json(200 if ok else 404, {"ok": ok})
                return

            if self.path.startswith("/verify/"):
                gid = self.path.split("/verify/", 1)[1]
                with state.lock:
                    rec = state.jobs.get(gid)
                if not rec:
                    self._send_json(404, {"ok": False, "error": "Not found"})
                    return
                digest = rec.dl.compute_sha256()
                state.save_jobs()
                self._send_json(200, {"ok": bool(digest), "sha256": digest})
                return

            if self.path.startswith("/unpack/"):
                gid = self.path.split("/unpack/", 1)[1]
                with state.lock:
                    rec = state.jobs.get(gid)
                if not rec:
                    self._send_json(404, {"ok": False, "error": "Not found"})
                    return
                try:
                    msg_txt = unpack_archive(rec.dl.final_path)
                    rec.unpack_status = msg_txt
                    state.save_jobs()
                    self._send_json(200, {"ok": True, "message": msg_txt})
                except Exception as exc:
                    rec.unpack_status = f"Unpack failed: {exc}"
                    state.save_jobs()
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            self._send_json(404, {"ok": False, "error": "Unknown endpoint"})

    return Handler


def get_or_create_remote_token() -> str:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if REMOTE_TOKEN_FILE.exists():
        tok = REMOTE_TOKEN_FILE.read_text(encoding="utf-8").strip()
        if tok:
            return tok
    tok = secrets.token_hex(16)
    REMOTE_TOKEN_FILE.write_text(tok, encoding="utf-8")
    return tok


def main() -> None:
    parser = argparse.ArgumentParser(description="Rangeline background daemon")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=0, help="Bind port (default: 0 ephemeral)")
    parser.add_argument("--token", default="", help="API secret token")
    args = parser.parse_args()

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    bind_port = args.port
    if bind_port == 0:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((args.host, 0))
            bind_port = s.getsockname()[1]

    secret = args.token or (get_or_create_remote_token() if args.host != "127.0.0.1" else secrets.token_hex(16))
    state = DaemonState(secret)
    server = ThreadingHTTPServer((args.host, bind_port), make_handler(state))

    DAEMON_FILE.write_text(
        json.dumps({"port": bind_port, "secret": secret, "pid": os.getpid(), "host": args.host}),
        encoding="utf-8",
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
