"""
Social media downloader engine for Rangeline using yt-dlp + ffmpeg.
Supports YouTube, X (Twitter), TikTok, Instagram, Facebook, Reddit, Vimeo, Twitch, etc.
"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import tempfile
import threading
import urllib.parse
from pathlib import Path

SOCIAL_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "x.com",
    "twitter.com",
    "tiktok.com",
    "instagram.com",
    "facebook.com",
    "fb.watch",
    "reddit.com",
    "v.redd.it",
    "vimeo.com",
    "twitch.tv",
    "threads.net",
)

DIRECT_MEDIA_EXTS = (
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg",
    ".mp4", ".mov", ".m4v", ".webm", ".mkv", ".mp3", ".m4a",
    ".zip", ".rar", ".tar", ".gz", ".dmg", ".exe", ".pkg", ".iso", ".pdf",
)


def is_social_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        path_low = parsed.path.lower()
    except Exception:
        return False

    if any(path_low.endswith(ext) for ext in DIRECT_MEDIA_EXTS):
        return False

    return any(host == d or host.endswith("." + d) for d in SOCIAL_DOMAINS)


def find_yt_dlp() -> str | None:
    candidates = [
        shutil.which("yt-dlp"),
        str(Path.home() / ".local" / "bin" / "yt-dlp"),
        "/opt/homebrew/bin/yt-dlp",
        "/usr/local/bin/yt-dlp",
    ]
    candidates.extend(glob.glob(str(Path.home() / "Library" / "Python" / "*" / "bin" / "yt-dlp")))
    for c in candidates:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def find_ffmpeg() -> str | None:
    for c in (
        shutil.which("ffmpeg"),
        "/opt/homebrew/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
    ):
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def _write_netscape_cookies(cookie_header: str, url: str) -> str | None:
    if not cookie_header.strip():
        return None
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or ""
    if not host:
        return None
    # Use parent domain (e.g. .youtube.com, .x.com, .instagram.com)
    parts = host.split(".")
    domain = "." + ".".join(parts[-2:]) if len(parts) >= 2 else host

    fd, path = tempfile.mkstemp(prefix="rangeline_cookies_", suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("# Netscape HTTP Cookie File\n")
        for pair in cookie_header.split(";"):
            pair = pair.strip()
            if "=" not in pair:
                continue
            name, val = pair.split("=", 1)
            f.write(f"{domain}\tTRUE\t/\tTRUE\t0\t{name.strip()}\t{val.strip()}\n")
    return path


class SocialDownloader:
    """
    yt-dlp + ffmpeg downloader implementing the same interface as RangeDownloader
    so daemon.py, popup.js, and `dl --attach` work seamlessly.
    """

    def __init__(
        self,
        url: str,
        dest_dir: str,
        filename: str | None = None,
        quality: str = "best",
        headers: dict[str, str] | None = None,
        cookies_from_browser: str | None = None,
        max_speed_kbps: int = 0,
        concurrency: str | int = 4,
    ) -> None:
        self.url = url
        self.dest_dir = str(Path(dest_dir).expanduser().resolve())
        self.requested_filename = filename
        self.quality = (quality or "best").lower()
        self.headers = dict(headers or {})
        self.cookies_from_browser = cookies_from_browser
        self.max_speed_bps = max(0, int(max_speed_kbps)) * 1024

        self.auto_mode = False
        self.target_conns = 1 if str(concurrency).lower() == "auto" else max(1, int(concurrency))
        self.active_workers = 0

        self.status = "connecting"
        self.error_message = ""
        self.expired = False
        self.sha256 = ""
        self.total_size = 0
        self.completed_bytes = 0
        self.current_speed = 0

        slug = urllib.parse.urlparse(url).netloc or "social"
        self.filename = filename or f"{slug}_media"
        self.final_path = Path(self.dest_dir) / self.filename
        self.part_path = Path(f"{self.final_path}.part")
        self.state_path = Path(f"{self.final_path}.dlstate.json")

        self._proc: subprocess.Popen | None = None
        self._pause_event = threading.Event()
        self._stop_event = threading.Event()

    def set_concurrency(self, concurrency: str | int) -> None:
        # yt-dlp uses -N at launch; keep attribute in sync
        if str(concurrency).lower() != "auto":
            self.target_conns = max(1, int(concurrency))

    def set_speed_limit(self, kbps: int) -> None:
        self.max_speed_bps = max(0, int(kbps)) * 1024

    def compute_sha256(self) -> str:
        import hashlib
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
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()

    def stop(self) -> None:
        self._stop_event.set()
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()

    def _build_format_args(self) -> list[str]:
        q = self.quality
        if q == "audio":
            return ["-x", "--audio-format", "mp3", "--audio-quality", "0"]
        if q == "1080p":
            return ["-f", "bv*[height<=1080]+ba/b[height<=1080]/b", "--merge-output-format", "mp4"]
        if q == "720p":
            return ["-f", "bv*[height<=720]+ba/b[height<=720]/b", "--merge-output-format", "mp4"]
        if q == "480p":
            return ["-f", "bv*[height<=480]+ba/b[height<=480]/b", "--merge-output-format", "mp4"]
        return ["-f", "bv*+ba/b", "--merge-output-format", "mp4"]

    def run(self) -> bool:
        yt_dlp = find_yt_dlp()
        if not yt_dlp:
            self.status = "error"
            self.error_message = "yt-dlp not found. Install with: brew install yt-dlp (or pip install yt-dlp)"
            return False

        os.makedirs(self.dest_dir, exist_ok=True)
        out_tmpl = (
            str(Path(self.dest_dir) / self.requested_filename)
            if self.requested_filename
            else str(Path(self.dest_dir) / "%(title).80s [%(id)s].%(ext)s")
        )

        cmd = [
            yt_dlp,
            "--no-playlist",
            "--continue",
            "--newline",
            "--no-warnings",
            "--concurrent-fragments", str(max(1, min(8, self.target_conns))),
            "--progress-template",
            "download:PROG|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|%(progress.speed)s|%(info.title)s",
            "--print", "after_move:FINAL|%(filepath)s",
            "-o", out_tmpl,
            *self._build_format_args(),
        ]

        ffmpeg_bin = find_ffmpeg()
        if ffmpeg_bin:
            cmd.extend(["--ffmpeg-location", ffmpeg_bin])

        if self.max_speed_bps > 0:
            cmd.extend(["--limit-rate", str(self.max_speed_bps)])

        if self.headers.get("User-Agent"):
            cmd.extend(["--user-agent", self.headers["User-Agent"]])
        if self.headers.get("Referer"):
            cmd.extend(["--referer", self.headers["Referer"]])

        cookie_file = None
        if self.cookies_from_browser:
            cmd.extend(["--cookies-from-browser", self.cookies_from_browser])
        elif self.headers.get("Cookie"):
            cookie_file = _write_netscape_cookies(self.headers["Cookie"], self.url)
            if cookie_file:
                cmd.extend(["--cookies", cookie_file])

        cmd.append(self.url)

        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k.lower() not in ("http_proxy", "https_proxy", "all_proxy", "ftp_proxy")
        }

        self.status = "downloading"
        self.active_workers = 1
        last_err_line = ""

        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env=clean_env,
            )

            assert self._proc.stdout is not None
            for raw_line in self._proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue

                if line.startswith("PROG|"):
                    parts = line.split("|", 5)
                    if len(parts) == 6:
                        dl_b, tot_b, est_b, spd, title = parts[1:]
                        if dl_b.isdigit():
                            self.completed_bytes = int(dl_b)
                        if tot_b.isdigit():
                            self.total_size = int(tot_b)
                        elif est_b.isdigit():
                            self.total_size = int(est_b)
                        try:
                            self.current_speed = int(float(spd)) if spd not in ("NA", "None", "") else 0
                        except ValueError:
                            pass
                        if title and title not in ("NA", "None") and not self.requested_filename:
                            self.filename = title[:80]
                elif line.startswith("FINAL|"):
                    fp = line.split("|", 1)[1].strip()
                    if fp:
                        self.final_path = Path(fp)
                        self.filename = self.final_path.name
                elif "ERROR:" in line:
                    last_err_line = line.split("ERROR:", 1)[1].strip()

            rc = self._proc.wait()
            self.active_workers = 0

            if self._pause_event.is_set():
                self.status = "paused"
                return False
            if self._stop_event.is_set():
                return False

            if rc == 0:
                if self.final_path.exists():
                    sz = self.final_path.stat().st_size
                    self.total_size = sz
                    self.completed_bytes = sz
                self.status = "completed"
                return True

            self.status = "error"
            self.error_message = last_err_line or f"yt-dlp exited with code {rc}"
            return False
        except Exception as exc:
            self.active_workers = 0
            self.status = "error"
            self.error_message = str(exc)
            return False
        finally:
            if cookie_file and os.path.exists(cookie_file):
                try:
                    os.unlink(cookie_file)
                except Exception:
                    pass
