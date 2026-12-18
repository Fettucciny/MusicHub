"""30-second clips to compare versions by ear (the app's "Check Song" screen): from a file in the
library, or from any source's stream. Cut by ffmpeg to AAC, kept on disk for a day."""
from __future__ import annotations

import hashlib
import subprocess
import threading
import time
from pathlib import Path

LENGTH = 30
# One ffmpeg per clip: the player asks for the same song several times at once (the song queued
# next, then again on a skip, plus its own range requests), and two ffmpegs writing one file
# broke both. The others wait for the first and get its file.
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(name: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(name, threading.Lock())


MEDIA_TYPES = {".m4a": "audio/mp4", ".mp3": "audio/mpeg"}


def _stem(key: str, start: float, length: float | None) -> str:
    return hashlib.sha1(f"{key}@{start:.0f}/{length}".encode()).hexdigest()[:20]


def cached(dest_dir: Path, key: str, start: float = 0.0, length: float | None = LENGTH) -> Path | None:
    """The clip if it's made already (asked before looking up the source: that takes a second)."""
    for ext in MEDIA_TYPES:
        f = dest_dir / (_stem(key, start, length) + ext)
        if f.is_file() and f.stat().st_size > 0:
            return f
    return None


def make(dest_dir: Path, key: str, src: str, start: float, headers: dict | None = None,
         length: float | None = LENGTH, copy: str | None = None) -> Path:
    """The clip of `src` (a file path or an http URL) from `start` seconds, as .m4a; `length`
    None: all of it (a whole song to listen to). `copy` ("m4a" or "mp3", what `src` is): keep its
    audio as it is rather than converting it (seconds faster; the phone plays either)."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    _sweep(dest_dir)
    stem = _stem(key, start, length)
    with _lock(stem):
        if done := cached(dest_dir, key, start, length):      # made while this request waited
            return done
        return _make(dest_dir / (stem + "." + (copy or "m4a")), src, start, headers, length, bool(copy))


def _make(out: Path, src: str, start: float, headers: dict | None, length: float | None, copy: bool) -> Path:
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
    if headers:
        ua = headers.get("User-Agent")
        rest = "".join(f"{k}: {v}\r\n" for k, v in headers.items() if k != "User-Agent")
        if ua:
            cmd += ["-user_agent", ua]
        if rest:
            cmd += ["-headers", rest]
    if start > 0:
        cmd += ["-ss", f"{start:.1f}"]
    tmp = out.with_suffix(".part" + out.suffix)
    cmd += ["-i", src] + (["-t", str(length)] if length else []) + ["-vn", "-map", "0:a:0"]
    cmd += ["-c:a", "copy"] if copy else ["-c:a", "aac", "-b:a", "160k"]
    cmd += (["-movflags", "+faststart"] if out.suffix == ".m4a" else ["-write_xing", "1"]) + [str(tmp)]
    r = subprocess.run(cmd, capture_output=True, timeout=90 if length else 300)
    if r.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("couldn't cut the clip: " + r.stderr.decode(errors="replace")[-300:])
    tmp.replace(out)
    return out


def start_for(duration: float | None, wanted: float = 45.0) -> float:
    """Where a clip starts: about 45 s in (past the intro), earlier for short songs."""
    if not duration:
        return wanted
    return max(0.0, min(wanted, duration - LENGTH - 1))


def _sweep(folder: Path, max_age: float = 86400) -> None:
    now = time.time()
    for f in [*folder.glob("*.m4a"), *folder.glob("*.mp3")]:
        try:
            if now - f.stat().st_mtime > max_age:
                f.unlink()
        except OSError:
            pass
