"""Music videos: a song's video on YouTube (the official one when there is one), found by title and
artist, downloaded when first played (up to 720p MP4 with its sound) and kept a few days.

The phone can't play YouTube's own stream: its address only works from this server. So the video
is fetched here and served from here, like the songs."""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from . import match
from .sources import Unavailable

log = logging.getLogger("musichub")
KEEP_S = 7 * 86400
KEEP_BYTES = 4 * 1024**3
FOUND_KEEP_S = 86400
OFFICIAL = ("official", "官方", "mv", "m/v", "music video")

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_found: dict[tuple, tuple[float, dict | None]] = {}


def _lock(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def find(youtube, title: str, artist: str, duration: float | None) -> dict | None:
    """The song's video: {video_id, title, channel, duration, thumbnail}, or None."""
    key = (match.norm(title), match.norm(artist))
    hit = _found.get(key)
    if hit and time.time() - hit[0] < FOUND_KEEP_S:
        return hit[1]
    first_artist = (artist or "").split(" / ")[0]
    results = youtube.yt.search(f"{title} {first_artist}", filter="videos", limit=10)
    want = {"title": title, "artist": artist, "duration": duration}
    best, best_score = None, 0.0
    for r in results:
        vid = r.get("videoId")
        if not vid:
            continue
        cand = youtube._cand(r, "youtube")
        raw = (r.get("title") or "").lower()
        score = match.score(want, cand)
        if r.get("videoType") == "MUSIC_VIDEO_TYPE_OMV" or any(w in raw for w in OFFICIAL):
            score += 0.08          # the official video rather than a fan's upload
        if score > best_score:
            channel = " / ".join(a.get("name", "") for a in r.get("artists") or [] if a.get("name"))
            best, best_score = {"video_id": vid, "title": r.get("title") or cand["title"], "channel": channel,
                                "duration": cand.get("duration"),
                                "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"}, score
    found = best if best_score >= match.REVIEW else None
    _found[key] = (time.time(), found)
    return found


def file(youtube, video_id: str, dest_dir: Path) -> Path:
    """The video as an MP4 here, downloaded the first time (one download per video at a time)."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / f"{video_id}.mp4"
    with _lock(video_id):
        if out.is_file():
            out.touch()
            return out
        opts: dict = {
            "format": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[ext=mp4]",
            "merge_output_format": "mp4",
            "postprocessor_args": {"merger": ["-movflags", "+faststart"]},
            "outtmpl": str(dest_dir / f"{video_id}.part.%(ext)s"),
            "quiet": True, "no_warnings": True, "noplaylist": True, "noprogress": True,
            "retries": 3, "socket_timeout": 30,
        }
        if youtube.cfg.pot_provider:
            opts["extractor_args"] = {"youtubepot-bgutilhttp": {"base_url": [youtube.cfg.pot_provider]}}
        started = time.time()
        info = youtube._ytdlp(f"https://www.youtube.com/watch?v={video_id}", opts, download=True)
        got = Path((info.get("requested_downloads") or [{}])[0].get("filepath") or "")
        if not got.is_file():
            got = next(dest_dir.glob(f"{video_id}.part*.mp4"), Path())
        if not got.is_file():
            raise Unavailable("YouTube: the video download produced no file")
        got.replace(out)
        log.info("music video %s: %.1f MB in %.1f s", video_id, out.stat().st_size / 1e6, time.time() - started)
    _sweep(dest_dir)
    return out


def _sweep(dest_dir: Path) -> None:
    """Drop videos not played for a week, and the oldest ones past 4 GB."""
    now = time.time()
    files = sorted((p for p in dest_dir.glob("*.mp4") if ".part" not in p.name), key=lambda p: p.stat().st_mtime,
                   reverse=True)
    total = 0
    for p in files:
        total += p.stat().st_size
        if now - p.stat().st_mtime > KEEP_S or total > KEEP_BYTES:
            p.unlink(missing_ok=True)
    for p in dest_dir.glob("*.part*"):
        if now - p.stat().st_mtime > 3600:
            p.unlink(missing_ok=True)
