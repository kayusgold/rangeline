#!/usr/bin/env python3
"""
Background HTTP/JSON daemon for dl-grabber using RangeDownloader.
Bound strictly to 127.0.0.1 with a random per-session token.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.range_engine import RangeDownloader

STATE_DIR = Path.home() / ".local" / "share" / "dl-grabber"
DAEMON_FILE = STATE_DIR / "native_daemon.json"
JOBS_FILE = STATE_DIR / "jobs.json"
DEFAULT_DOWNLOAD_DIR = Path.home() / "Downloads"


class JobRecord:
    def __init__(self, gid: str, dl: RangeDownloader) -> None:
        self.gid = gid
        self.dl = dl
        self.thread: threading.Thread | None = None
        self.last_bytes = dl.completed_bytes
        self.last_time = time.monotonic()
        self.speed = 0

    def to_dict(self) -> dict:
        now = time.monotonic()
        cur_bytes = self.dl.completed_bytes
        dt = now - self.last_time
        if dt >= 0.4:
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
            "totalLength": self.dl.total_size,
            "completedLength": cur_bytes,
            "downloadSpeed": self.speed if self.dl.status == "downloading" else 0,
            "connections": self.dl.active_workers,
            "targetConns": self.dl.target_conns,
            "autoMode": self.dl.auto_mode,
            "errorCode": "1" if self.dl.status == "error" else "0",
            "errorMessage": self.dl.error_message,
        }


class DaemonState:
    def __init__(self, secret: str) -> None:
        self.secret = secret
        self.lock = threading.Lock()
        self.jobs: dict[str, JobRecord] = {}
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
                    self.jobs[gid] = JobRecord(gid, dl)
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
                    self.jobs[gid] = JobRecord(gid, dl)
                    known_paths.add(str(final_path))
                except Exception:
                    pass

        if self.jobs:
            self.save_jobs()

    def _run_and_persist(self, rec: JobRecord) -> None:
        try:
            rec.dl.run()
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
    ) -> str:
        gid = secrets.token_hex(8)
        dl = RangeDownloader(
            url=url,
            dest_dir=dest_dir,
            filename=filename or None,
            concurrency=concurrency,
            headers=headers,
        )
        rec = JobRecord(gid, dl)
        with self.lock:
            self.jobs[gid] = rec
        self.save_jobs()
        t = threading.Thread(target=self._run_and_persist, args=(rec,), daemon=True)
        rec.thread = t
        t.start()
        return gid

    def resume_job(self, gid: str) -> bool:
        with self.lock:
            rec = self.jobs.get(gid)
            if not rec:
                return False
            old = rec.dl
            new_dl = RangeDownloader(
                url=old.url,
                dest_dir=old.dest_dir,
                filename=old.requested_filename or old.filename,
                concurrency="auto" if old.auto_mode else old.target_conns,
                headers=old.headers,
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
            return self.headers.get("X-DL-Token") == state.secret

        def _send_json(self, code: int, obj: dict) -> None:
            data = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def do_GET(self) -> None:
            if not self._auth_ok():
                self._send_json(401, {"ok": False, "error": "Unauthorized"})
                return
            if self.path == "/health":
                self._send_json(200, {"ok": True, "version": "2.0.0"})
                return
            if self.path == "/status":
                with state.lock:
                    items = [rec.to_dict() for rec in reversed(list(state.jobs.values()))]
                self._send_json(200, {"ok": True, "items": items})
                return
            if self.path.startswith("/status/"):
                gid = self.path.split("/status/", 1)[1]
                with state.lock:
                    rec = state.jobs.get(gid)
                if not rec:
                    self._send_json(404, {"ok": False, "error": "Not found"})
                    return
                self._send_json(200, {"ok": True, "item": rec.to_dict()})
                return
            self._send_json(404, {"ok": False, "error": "Unknown endpoint"})

        def do_POST(self) -> None:
            if not self._auth_ok():
                self._send_json(401, {"ok": False, "error": "Unauthorized"})
                return
            body = self._read_json()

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

            self._send_json(404, {"ok": False, "error": "Unknown endpoint"})

    return Handler


def main() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    secret = secrets.token_hex(16)
    state = DaemonState(secret)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state))

    DAEMON_FILE.write_text(
        json.dumps({"port": port, "secret": secret, "pid": os.getpid()}),
        encoding="utf-8",
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
