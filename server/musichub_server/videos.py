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
from .sources.youtube import _seconds as youtube_seconds

log = logging.getLogger("musichub")
KEEP_S = 7 * 86400
KEEP_BYTES = 4 * 1024**3
FOUND_KEEP_S = 86400
OFFICIAL = ("official", "官方", " mv", "mv)", "mv]", "mv】", "m/v", "music video")
# not the song's video: karaoke, covers, lyric videos, live, other versions (unless the song is one)
NOT_IT = ("伴奏", "karaoke", "ktv", "cover", "翻唱", "lyric", "歌词", "歌詞", "reaction", "drum", "piano", "guitar",
          "live", "现场", "現場", "remix", "instrumental", "合唱", "四语", "8d", "sped up", "slowed", "nightcore",
          "tutorial", "教学", "教學", "dance practice", "fancam", "直拍", "伴唱", "抖音", "1 hour", "1小时",
          "just dance", "原唱", "音频", "音頻", "audio", "teaser", "trailer", "preview", "shorts", "#")

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_found: dict[tuple, tuple[float, dict | None]] = {}


def _lock(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


_cc = None


def _n(text: str) -> str:
    """Compared as simplified Chinese, lower case, without punctuation (小幸運 is 小幸运)."""
    global _cc
    if _cc is None:
        from opencc import OpenCC
        _cc = OpenCC("t2s")
    return match.norm(_cc.convert(text or ""))


def find(youtube, title: str, artist: str, duration: float | None) -> dict | None:
    """The song's video: {video_id, title, channel, duration, thumbnail}, or None."""
    key = (match.norm(title), match.norm(artist))
    hit = _found.get(key)
    if hit and time.time() - hit[0] < FOUND_KEEP_S:
        return hit[1]
    first_artist = (artist or "").split(" / ")[0]
    results = youtube.yt.search(f"{title} {first_artist}", filter="videos", limit=10)
    name, singer = _n(title), _n(first_artist)
    best, best_rank = None, None
    for r in results:
        vid = r.get("videoId")
        raw = r.get("title") or ""
        low = f" {raw.lower()}"
        channel = " / ".join(a.get("name", "") for a in r.get("artists") or [] if a.get("name"))
        official = r.get("videoType") == "MUSIC_VIDEO_TYPE_OMV"
        if not vid or not name or name not in _n(raw):
            continue                                       # another song
        if any(w in low and w not in title.lower() for w in NOT_IT):
            continue
        if "版" in raw.replace("完整版", "").replace("官方版", "") and "版" not in title:
            continue                                       # 摇滚版, 钢琴版...: another version of the song
        if not official:
            # a channel's upload: only an official video, by the singer (named in the title or channel)
            if not any(w in low for w in OFFICIAL):
                continue
            if singer and singer not in _n(raw) and singer not in _n(channel):
                continue
        length = r.get("duration_seconds") or youtube_seconds(r.get("duration"))
        if duration and length and length < duration * 0.6:
            continue                                       # a clip or a short, not the video
        off_by = abs((length or 0) - duration) if duration and length else 60
        rank = (0 if official else 1, len(_n(raw)) - len(name), off_by)
        if best_rank is None or rank < best_rank:
            best_rank = rank
            best = {"video_id": vid, "title": raw, "channel": channel, "duration": length,
                    "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"}
    found = best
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
