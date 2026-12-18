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


def make(dest_dir: Path, key: str, src: str, start: float, headers: dict | None = None,
         length: float | None = LENGTH) -> Path:
    """The clip of `src` (a file path or an http URL) from `start` seconds, as .m4a; `length`
    None: all of it (a whole song to listen to)."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    _sweep(dest_dir)
    out = dest_dir / (hashlib.sha1(f"{key}@{start:.0f}/{length}".encode()).hexdigest()[:20] + ".m4a")
    if out.is_file() and out.stat().st_size > 0:
        return out
    with _lock(out.name):
        if out.is_file() and out.stat().st_size > 0:      # made while this request waited
            return out
        return _make(out, src, start, headers, length)


def _make(out: Path, src: str, start: float, headers: dict | None, length: float | None) -> Path:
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
    tmp = out.with_suffix(".part.m4a")
    cmd += ["-i", src] + (["-t", str(length)] if length else []) + ["-vn", "-map", "0:a:0", "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart", str(tmp)]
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
    for f in folder.glob("*.m4a"):
        try:
            if now - f.stat().st_mtime > max_age:
                f.unlink()
        except OSError:
            pass
