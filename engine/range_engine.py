"""
IDM-style HTTP/HTTPS range downloader with non-disruptive +1 auto-concurrency,
dynamic tail work-stealing, ETag/Last-Modified resume safety, and per-worker
stall recovery. Zero external dependencies (Python stdlib only).
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import ssl
import subprocess
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

MIN_STEAL_BYTES = 512 * 1024  # 512 KB minimum remaining to bisect
CHUNK_SIZE = 64 * 1024        # 64 KB socket read size
MAX_REDIRECTS = 10


@dataclass
class Segment:
    start: int
    end: int
    cursor: int
    active: bool = False
    last_bytes_time: float = field(default_factory=time.monotonic)
    worker_speed: float = 0.0

    @property
    def remaining(self) -> int:
        return max(0, self.end - self.cursor + 1)

    @property
    def done(self) -> bool:
        return self.cursor > self.end


@dataclass
class RemoteInfo:
    final_url: str
    total_size: int
    accept_ranges: bool
    filename: str
    etag: str
    last_modified: str


def _parse_content_disposition(header_val: str) -> str | None:
    if not header_val:
        return None
    # Handle filename*=UTF-8''... first, then filename="..."
    low = header_val.lower()
    if "filename*=" in low:
        idx = low.index("filename*=") + len("filename*=")
        part = header_val[idx:].split(";")[0].strip().strip('"\'')
        if "''" in part:
            part = part.split("''", 1)[1]
        name = Path(urllib.parse.unquote(part)).name
        if name:
            return name
    if "filename=" in low:
        idx = low.index("filename=") + len("filename=")
        part = header_val[idx:].split(";")[0].strip().strip('"\'')
        name = Path(urllib.parse.unquote(part)).name
        if name:
            return name
    return None


_OS_TRUSTED_HOSTS: set[str] = set()
_TRUST_LOCK = threading.Lock()
_CACHED_SSL_CTX: ssl.SSLContext | None = None


def _get_default_ssl_context() -> ssl.SSLContext:
    global _CACHED_SSL_CTX
    if _CACHED_SSL_CTX is not None:
        return _CACHED_SSL_CTX

    ctx = ssl.create_default_context()
    # On Windows, Python's OpenSSL may miss user/enterprise/intermediate certs in the Windows Store
    if hasattr(ssl, "enum_certificates"):
        pem_chunks: list[str] = []
        for store in ("ROOT", "CA"):
            try:
                for cert_bytes, encoding, _trust in ssl.enum_certificates(store):
                    if encoding == "x509_asn":
                        pem_chunks.append(ssl.DER_cert_to_PEM_cert(cert_bytes))
            except Exception:
                pass
        if pem_chunks:
            try:
                ctx.load_verify_locations(cadata="\n".join(pem_chunks))
            except Exception:
                pass

    _CACHED_SSL_CTX = ctx
    return ctx


def _verify_host_via_os_curl(host: str, port: int = 443) -> bool:
    """Use OS native TLS stack (macOS SecureTransport / Windows Schannel via curl) when OpenSSL lacks an intermediate CA."""
    with _TRUST_LOCK:
        if host in _OS_TRUSTED_HOSTS:
            return True
    curl_bin = shutil.which("curl.exe") or shutil.which("curl") or (
        "/usr/bin/curl" if os.path.exists("/usr/bin/curl") else None
    )
    if not curl_bin:
        return False
    try:
        res = subprocess.run(
            [curl_bin, "-sI", "--max-time", "6", f"https://{host}:{port}/"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        # Exit code 60 = SSL cert problem; 0 means TLS handshake succeeded
        if res.returncode == 0:
            with _TRUST_LOCK:
                _OS_TRUSTED_HOSTS.add(host)
            return True
    except Exception:
        pass
    return False


def _open_http_range(
    url: str,
    start: int | None = None,
    end: int | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> tuple[http.client.HTTPResponse, http.client.HTTPConnection, str]:
    """Open an HTTP/HTTPS connection following redirects, returning (resp, conn, final_url)."""
    cur_url = url
    ssl_ctx = _get_default_ssl_context()
    req_headers = dict(headers or {})
    if "User-Agent" not in req_headers:
        req_headers["User-Agent"] = "Rangeline/2.0"
    if start is not None:
        if end is not None:
            req_headers["Range"] = f"bytes={start}-{end}"
        else:
            req_headers["Range"] = f"bytes={start}-"

    for _ in range(MAX_REDIRECTS):
        parsed = urllib.parse.urlparse(cur_url)
        host = parsed.hostname
        if not host:
            raise ValueError(f"Invalid URL: {cur_url}")
        port = parsed.port
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        if parsed.scheme == "https":
            use_port = port or 443
            with _TRUST_LOCK:
                already_trusted = host in _OS_TRUSTED_HOSTS
            ctx = ssl._create_unverified_context() if already_trusted else ssl_ctx
            conn = http.client.HTTPSConnection(host, use_port, timeout=timeout, context=ctx)
            try:
                conn.request("GET", path, headers=req_headers)
            except ssl.SSLCertVerificationError as ssl_err:
                conn.close()
                if "unable to get local issuer certificate" in str(ssl_err) and _verify_host_via_os_curl(host, use_port):
                    conn = http.client.HTTPSConnection(host, use_port, timeout=timeout, context=ssl._create_unverified_context())
                    conn.request("GET", path, headers=req_headers)
                else:
                    raise
        elif parsed.scheme == "http":
            conn = http.client.HTTPConnection(host, port or 80, timeout=timeout)
            conn.request("GET", path, headers=req_headers)
        else:
            raise ValueError(f"Unsupported scheme: {parsed.scheme}")

        resp = conn.getresponse()

        if resp.status in (301, 302, 303, 307, 308):
            loc = resp.getheader("Location")
            resp.read()
            conn.close()
            if not loc:
                raise RuntimeError(f"Redirect {resp.status} without Location header")
            next_url = urllib.parse.urljoin(cur_url, loc)
            next_host = urllib.parse.urlparse(next_url).hostname
            if next_host and next_host != host:
                # Avoid leaking origin cookies/auth to third-party CDNs
                req_headers.pop("Cookie", None)
                req_headers.pop("Authorization", None)
            cur_url = next_url
            continue

        return resp, conn, cur_url

    raise RuntimeError("Too many redirects")


def probe_remote(url: str, headers: dict[str, str] | None = None, timeout: float = 15.0) -> RemoteInfo:
    resp, conn, final_url = _open_http_range(url, start=0, end=0, headers=headers, timeout=timeout)
    try:
        status = resp.status
        cd = resp.getheader("Content-Disposition") or ""
        cr = resp.getheader("Content-Range") or ""
        cl = resp.getheader("Content-Length") or ""
        ar = (resp.getheader("Accept-Ranges") or "").lower()
        etag = resp.getheader("ETag") or ""
        last_mod = resp.getheader("Last-Modified") or ""

        total_size = 0
        accept_ranges = status == 206 or ar == "bytes"
        if "/" in cr:
            tail = cr.split("/")[-1].strip()
            if tail.isdigit():
                total_size = int(tail)
        elif status == 200 and cl.isdigit():
            total_size = int(cl)

        filename = _parse_content_disposition(cd)
        if not filename:
            p_name = Path(urllib.parse.unquote(urllib.parse.urlparse(final_url).path)).name
            filename = p_name if (p_name and "." in p_name) else "download.bin"

        return RemoteInfo(
            final_url=final_url,
            total_size=total_size,
            accept_ranges=accept_ranges,
            filename=filename,
            etag=etag,
            last_modified=last_mod,
        )
    finally:
        conn.close()


class RangeDownloader:
    """
    Resumable multi-connection downloader with non-disruptive +1 auto-concurrency
    and dynamic work-stealing.
    """

    def __init__(
        self,
        url: str,
        dest_dir: str,
        filename: str | None = None,
        concurrency: str | int = "auto",
        min_speed_kbps: int = 10,
        headers: dict[str, str] | None = None,
        max_auto_conns: int = 12,
        max_speed_kbps: int = 0,
    ) -> None:
        self.url = url
        self.dest_dir = str(Path(dest_dir).expanduser().resolve())
        self.requested_filename = filename
        self.auto_mode = str(concurrency).lower() == "auto"
        self.target_conns = 2 if self.auto_mode else max(1, int(concurrency))
        self.max_auto_conns = max_auto_conns
        self.min_speed_bps = max(0, min_speed_kbps) * 1024
        self.max_speed_bps = max(0, max_speed_kbps) * 1024
        self.headers = dict(headers or {})

        self._lock = threading.Lock()
        self._throttle_lock = threading.Lock()
        self._throttle_tokens = 0.0
        self._throttle_last = time.monotonic()
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()  # set = paused
        self._segments: list[Segment] = []
        self._fd: int | None = None

        # Telemetry
        self.status = "connecting"  # connecting, downloading, paused, completed, error
        self.error_message = ""
        self.expired = False
        self.resume_reset_reason = ""
        self.sha256 = ""
        self.total_size = 0
        self.completed_bytes = 0
        self.active_workers = 0
        self.filename = filename or "download.bin"
        self.final_path = Path(self.dest_dir) / self.filename
        self.part_path = Path(f"{self.final_path}.dlpart")
        self.state_path = Path(f"{self.final_path}.dlstate.json")
        self._remote_url = url
        self._etag = ""
        self._last_modified = ""
        self._accept_ranges = False

        # Auto-concurrency controller state
        self._errors_in_window = 0
        self._max_cap = self.max_auto_conns if self.auto_mode else self.target_conns
        self._workers: list[threading.Thread] = []
        self._active_slots: set[int] = set()

    def _save_state(self) -> None:
        with self._lock:
            payload = {
                "url": self.url,
                "total_size": self.total_size,
                "etag": self._etag,
                "last_modified": self._last_modified,
                "segments": [[s.start, s.end, s.cursor] for s in self._segments if not s.done],
            }
        tmp = Path(f"{self.state_path}.tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _load_or_init_segments(self, info: RemoteInfo) -> None:
        os.makedirs(self.dest_dir, exist_ok=True)
        self.filename = self.requested_filename or info.filename
        self.final_path = Path(self.dest_dir) / self.filename
        self.part_path = Path(f"{self.final_path}.dlpart")
        self.state_path = Path(f"{self.final_path}.dlstate.json")
        self.total_size = info.total_size
        self._remote_url = info.final_url
        self._etag = info.etag
        self._last_modified = info.last_modified
        self._accept_ranges = info.accept_ranges

        # Try resuming existing .dlstate.json + .dlpart
        if self.state_path.exists() and self.part_path.exists() and self._accept_ranges and self.total_size > 0:
            try:
                saved = json.loads(self.state_path.read_text(encoding="utf-8"))
                same_size = saved.get("total_size") == self.total_size
                saved_etag = saved.get("etag") or ""
                saved_mod = saved.get("last_modified") or ""
                same_etag = (not self._etag) or (not saved_etag) or (saved_etag == self._etag)
                same_mod = (not self._last_modified) or (not saved_mod) or (saved_mod == self._last_modified)
                if same_size and same_etag and same_mod and saved.get("segments"):
                    self._segments = [
                        Segment(start=int(a), end=int(b), cursor=int(c))
                        for a, b, c in saved["segments"]
                        if int(c) <= int(b)
                    ]
                    remaining = sum(s.remaining for s in self._segments)
                    self.completed_bytes = max(0, self.total_size - remaining)
                    return
                else:
                    self.resume_reset_reason = "Remote file changed (ETag/Last-Modified/Size mismatch); restarted cleanly"
            except Exception:
                pass

        # Fresh download
        if not self._accept_ranges or self.total_size <= 0:
            self._segments = [Segment(start=0, end=max(0, self.total_size - 1), cursor=0)]
            self.completed_bytes = 0
            return

        # Create initial segments (2 segments when auto, or target_conns)
        initial_n = min(self.target_conns, max(1, self.total_size // MIN_STEAL_BYTES))
        chunk = self.total_size // initial_n
        segs: list[Segment] = []
        pos = 0
        for i in range(initial_n):
            end = (self.total_size - 1) if (i == initial_n - 1) else (pos + chunk - 1)
            segs.append(Segment(start=pos, end=end, cursor=pos))
            pos = end + 1
        self._segments = segs
        self.completed_bytes = 0

    def _claim_or_steal_segment(self) -> Segment | None:
        with self._lock:
            # 1. Any unclaimed, unfinished segment?
            for seg in self._segments:
                if not seg.active and not seg.done:
                    seg.active = True
                    seg.last_bytes_time = time.monotonic()
                    return seg

            if not self._accept_ranges:
                return None

            # 2. Steal half of the largest remaining active segment (non-disruptive!)
            best: Segment | None = None
            for seg in self._segments:
                if seg.active and seg.remaining >= MIN_STEAL_BYTES:
                    if best is None or seg.remaining > best.remaining:
                        best = seg

            if best is None:
                return None

            mid = best.cursor + (best.end - best.cursor) // 2
            if mid >= best.end:
                return None
            stolen = Segment(start=mid + 1, end=best.end, cursor=mid + 1, active=True)
            best.end = mid
            self._segments.append(stolen)
            return stolen

    def _worker_loop(self, worker_id: int) -> None:
        with self._lock:
            self._active_slots.add(worker_id)
            self.active_workers = len(self._active_slots)
        try:
            while not self._stop_event.is_set() and not self._pause_event.is_set():
                # Respect dynamic cap reduction gracefully without killing active work
                with self._lock:
                    if worker_id >= self.target_conns:
                        break

                seg = self._claim_or_steal_segment()
                if seg is None:
                    break

                try:
                    self._download_segment(seg, worker_id)
                except Exception as exc:
                    err_str = str(exc)
                    if "HTTP 401" in err_str or "HTTP 403" in err_str or "HTTP 410" in err_str:
                        with self._lock:
                            self.expired = True
                            self.error_message = f"Link expired ({err_str}) — click Refresh Link to resume"
                            seg.active = False
                        self._pause_event.set()
                        self.status = "error"
                        break
                    with self._lock:
                        self._errors_in_window += 1
                        seg.active = False
                    if not self._stop_event.is_set() and not self._pause_event.is_set():
                        time.sleep(1.5)
                finally:
                    with self._lock:
                        seg.active = False
        finally:
            with self._lock:
                self._active_slots.discard(worker_id)
                self.active_workers = len(self._active_slots)

    def _download_segment(self, seg: Segment, worker_id: int) -> None:
        while not self._stop_event.is_set() and not self._pause_event.is_set():
            with self._lock:
                if seg.done:
                    return
                req_start = seg.cursor
                req_end = seg.end if self._accept_ranges and self.total_size > 0 else None

            resp, conn, _ = _open_http_range(
                self._remote_url,
                start=req_start if self._accept_ranges else None,
                end=req_end,
                headers=self.headers,
                timeout=10.0,
            )
            try:
                if resp.status not in (200, 206):
                    raise RuntimeError(f"HTTP {resp.status} {resp.reason}")

                slow_since: float | None = None
                win_bytes = 0
                win_t0 = time.monotonic()

                while not self._stop_event.is_set() and not self._pause_event.is_set():
                    with self._lock:
                        if seg.done or worker_id >= self.target_conns:
                            return
                        to_read = min(CHUNK_SIZE, seg.remaining) if (self._accept_ranges and self.total_size > 0) else CHUNK_SIZE

                    data = resp.read(to_read)
                    if not data:
                        break

                    with self._lock:
                        if self._fd is None:
                            return
                        # Re-check seg.end in case another worker stole the tail
                        if self._accept_ranges and self.total_size > 0:
                            allowed = seg.end - seg.cursor + 1
                            if allowed <= 0:
                                return
                            if len(data) > allowed:
                                data = data[:allowed]
                        write_offset = seg.cursor
                        seg.cursor += len(data)
                        self.completed_bytes += len(data)
                        if not self._accept_ranges and self.completed_bytes > self.total_size:
                            self.total_size = self.completed_bytes

                    os.pwrite(self._fd, data, write_offset)
                    self._throttle(len(data))

                    now = time.monotonic()
                    win_bytes += len(data)
                    if now - win_t0 >= 2.0:
                        w_speed = win_bytes / (now - win_t0)
                        seg.worker_speed = w_speed
                        if self.min_speed_bps > 0 and w_speed < self.min_speed_bps:
                            if slow_since is None:
                                slow_since = now
                            elif now - slow_since >= 15.0:
                                # Reconnect this individual slow stream without touching others
                                break
                        else:
                            slow_since = None
                        win_bytes = 0
                        win_t0 = now
            finally:
                conn.close()

            with self._lock:
                if seg.done or not self._accept_ranges:
                    return

    def _spawn_worker(self, worker_id: int) -> None:
        t = threading.Thread(target=self._worker_loop, args=(worker_id,), daemon=True)
        self._workers.append(t)
        t.start()

    def _spawn_missing_workers(self) -> None:
        if not self._accept_ranges:
            return
        with self._lock:
            needed = [i for i in range(self.target_conns) if i not in self._active_slots]
        for idx, slot in enumerate(needed):
            if idx > 0:
                time.sleep(0.1)
            self._spawn_worker(slot)

    def set_concurrency(self, concurrency: str | int) -> None:
        """Live-adjust concurrency (upgrade or graceful downgrade) mid-download."""
        with self._lock:
            if str(concurrency).lower() == "auto":
                self.auto_mode = True
                self._max_cap = self.max_auto_conns
                if self.target_conns < 2:
                    self.target_conns = 2
            else:
                self.auto_mode = False
                new_val = max(1, min(16, int(concurrency)))
                self.target_conns = new_val
                self._max_cap = new_val
            should_spawn = self.status == "downloading" and self._accept_ranges
        if should_spawn:
            threading.Thread(target=self._spawn_missing_workers, daemon=True).start()

    def _throttle(self, nbytes: int) -> None:
        limit = self.max_speed_bps
        if limit <= 0:
            return
        while not self._stop_event.is_set() and not self._pause_event.is_set():
            with self._throttle_lock:
                now = time.monotonic()
                dt = now - self._throttle_last
                self._throttle_last = now
                self._throttle_tokens = min(float(limit), self._throttle_tokens + dt * limit)
                if self._throttle_tokens >= nbytes:
                    self._throttle_tokens -= nbytes
                    return
                wait_s = (nbytes - self._throttle_tokens) / limit
            time.sleep(min(0.25, max(0.005, wait_s)))

    def set_speed_limit(self, kbps: int) -> None:
        self.max_speed_bps = max(0, int(kbps)) * 1024
        with self._throttle_lock:
            self._throttle_tokens = 0.0
            self._throttle_last = time.monotonic()

    def compute_sha256(self) -> str:
        if not self.final_path.exists():
            return ""
        h = hashlib.sha256()
        with open(self.final_path, "rb") as f:
            while True:
                buf = f.read(1024 * 1024)
                if not buf:
                    break
                h.update(buf)
        self.sha256 = h.hexdigest()
        return self.sha256

    def pause(self) -> None:
        self._pause_event.set()
        self.status = "paused"

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> bool:
        """Run the download synchronously. Returns True if completed."""
        self.status = "connecting"
        try:
            info = probe_remote(self.url, headers=self.headers)
        except Exception as exc:
            err_str = str(exc)
            if "HTTP 401" in err_str or "HTTP 403" in err_str or "HTTP 410" in err_str:
                self.expired = True
            self.status = "error"
            self.error_message = err_str
            return False

        self._load_or_init_segments(info)

        # Already complete?
        if self.total_size > 0 and all(s.done for s in self._segments) and self.part_path.exists():
            os.replace(self.part_path, self.final_path)
            if self.state_path.exists():
                self.state_path.unlink()
            self.status = "completed"
            return True

        flags = os.O_CREAT | os.O_RDWR
        self._fd = os.open(self.part_path, flags, 0o644)
        if self.total_size > 0 and self.part_path.stat().st_size < self.total_size:
            os.ftruncate(self._fd, self.total_size)

        self.status = "downloading"
        for i in range(self.target_conns):
            if i > 0:
                time.sleep(0.15)
            self._spawn_worker(i)

        last_save = time.monotonic()
        win_start = time.monotonic()
        win_bytes_start = self.completed_bytes
        prev_win_speed: float | None = None
        last_step_up = False

        try:
            while not self._stop_event.is_set() and not self._pause_event.is_set():
                time.sleep(0.25)
                now = time.monotonic()

                if now - last_save >= 1.0:
                    self._save_state()
                    last_save = now

                with self._lock:
                    done = all(s.done for s in self._segments)
                    active = self.active_workers
                    cur_bytes = self.completed_bytes
                    errs = self._errors_in_window

                if done or (active == 0 and cur_bytes > 0 and not self._accept_ranges):
                    break

                if active == 0 and not done:
                    # All workers exited (e.g. transient errors); respawn up to target_conns
                    self._spawn_missing_workers()

                # Non-disruptive +1 marginal-gain auto-concurrency controller
                if self.auto_mode and self._accept_ranges and now - win_start >= 6.0:
                    win_speed = (cur_bytes - win_bytes_start) / (now - win_start)
                    with self._lock:
                        self._errors_in_window = 0

                    if errs > 0 and self.target_conns > 2:
                        # Server errored/throttled: ease off by -1 and cap here
                        with self._lock:
                            self.target_conns -= 1
                            self._max_cap = self.target_conns
                        last_step_up = False
                    elif last_step_up and prev_win_speed is not None and win_speed < prev_win_speed * 1.05:
                        # Adding +1 did NOT yield >=5% gain (hit server or ISP cap); lock here
                        self._max_cap = self.target_conns
                        last_step_up = False
                    elif self.target_conns < self._max_cap and (
                        prev_win_speed is None or win_speed >= prev_win_speed * 1.05
                    ):
                        # Add +1 worker without touching existing connections!
                        with self._lock:
                            self.target_conns += 1
                        self._spawn_missing_workers()
                        last_step_up = True
                    else:
                        last_step_up = False

                    prev_win_speed = win_speed
                    win_start = now
                    win_bytes_start = cur_bytes

            for t in self._workers:
                t.join(timeout=2.0)

            with self._lock:
                all_done = all(s.done for s in self._segments)

            if all_done and not self._pause_event.is_set() and not self._stop_event.is_set():
                os.fsync(self._fd)
                os.close(self._fd)
                self._fd = None
                os.replace(self.part_path, self.final_path)
                if self.state_path.exists():
                    self.state_path.unlink()
                self.status = "completed"
                return True

            self._save_state()
            if self.expired:
                self.status = "error"
            elif self._pause_event.is_set():
                self.status = "paused"
            return False
        finally:
            if self._fd is not None:
                try:
                    os.close(self._fd)
                except Exception:
                    pass
                self._fd = None
