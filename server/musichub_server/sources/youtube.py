"""YouTube Music (the song's audio track) and YouTube (any video's audio).

Lookups use ytmusicapi without signing in. Downloads use yt-dlp with the user's own Premium
cookies, which unlock the 256 kbit/s AAC stream, and a proof-of-origin token from a
bgutil-ytdlp-pot-provider server (YouTube refuses the audio without one)."""
from __future__ import annotations

import re
import shutil
import tempfile
import threading
from pathlib import Path

from ytmusicapi import YTMusic

from ..config import Config
from ..match import split_video_title
from . import Downloaded, Unavailable

_dl_lock = threading.Lock()     # one yt-dlp download at a time: they share (and rewrite) the cookie file


def _seconds(text: str | None) -> float | None:
    if not text:
        return None
    total = 0
    for part in str(text).split(":"):
        if not part.isdigit():
            return None
        total = total * 60 + int(part)
    return float(total)


def _art(thumbs: list[dict] | None) -> str | None:
    if not thumbs:
        return None
    url = max(thumbs, key=lambda t: t.get("width") or 0).get("url") or ""
    url = re.sub(r"=w\d+-h\d+", "=w1200-h1200", url)
    return url or None


class YouTube:
    """One class, two sources: 'ytmusic' downloads songs, 'youtube' downloads video audio."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.yt = YTMusic()

    enabled = True

    def _cand(self, item: dict, source: str) -> dict:
        artists = item.get("artists") or []
        album = item.get("album") or {}
        title = item.get("title", "")
        artist = " / ".join(a.get("name", "") for a in artists if a.get("name"))
        if item.get("videoType") == "MUSIC_VIDEO_TYPE_UGC" or (source == "youtube" and not artist):
            title, artist = split_video_title(title, artist)
        return {
            "source": source, "source_id": item.get("videoId"), "title": title, "artist": artist,
            "album": album.get("name", "") if isinstance(album, dict) else "",
            "duration": item.get("duration_seconds") or _seconds(item.get("length") or item.get("duration")),
            "year": int(item["year"]) if str(item.get("year") or "").isdigit() else None,
            "track_no": None, "artwork_url": _art(item.get("thumbnails") or item.get("thumbnail")),
            "extra": {"video_type": item.get("videoType")},
        }

    # ---- lookups --------------------------------------------------------------------------
    def search(self, query: str, source: str, limit: int = 8) -> list[dict]:
        results = self.yt.search(query, filter="songs" if source == "ytmusic" else "videos", limit=limit)
        return [self._cand(r, source) for r in results if r.get("videoId")][:limit]

    def details(self, video_id: str, source: str) -> dict:
        """The song behind a video. For 'ytmusic', a music video is swapped for its audio-only
        counterpart when YouTube Music has one."""
        try:
            tracks = self.yt.get_watch_playlist(videoId=video_id, limit=1).get("tracks") or []
        except Exception as e:  # noqa: BLE001 (ytmusicapi raises plain exceptions)
            raise Unavailable(f"YouTube: {e}")
        if not tracks:
            raise Unavailable("YouTube: no such video")
        t = tracks[0]
        if source == "ytmusic" and t.get("videoType") != "MUSIC_VIDEO_TYPE_ATV" and t.get("counterpart"):
            t = {**t, **t["counterpart"]}
        return self._cand(t, source)

    def radio(self, video_id: str, limit: int = 15) -> list[dict]:
        """Songs YouTube Music plays after this one (its "radio"): music like it."""
        tracks = self.yt.get_watch_playlist(videoId=video_id, radio=True, limit=limit + 1).get("tracks") or []
        return [self._cand(t, "ytmusic") for t in tracks if t.get("videoId") and t.get("videoId") != video_id][:limit]

    def lyrics(self, video_id: str) -> str | None:
        """YouTube Music's lyrics for the song (plain text: synced ones need a signed-in session)."""
        browse = self.yt.get_watch_playlist(videoId=video_id, limit=1).get("lyrics")
        if not browse:
            return None
        body = self.yt.get_lyrics(browse) or {}
        text = body.get("lyrics")
        return text.strip() if isinstance(text, str) and text.strip() else None

    def playlist(self, playlist_id: str, source: str) -> tuple[str, list[dict]]:
        try:
            pl = self.yt.get_playlist(playlist_id, limit=None)
        except Exception as e:  # noqa: BLE001
            raise Unavailable(f"YouTube: can't read the playlist ({e})")
        return pl.get("title") or "YouTube playlist", [self._cand(t, source) for t in pl.get("tracks") or []
                                                         if t.get("videoId")]

    # ---- download -------------------------------------------------------------------------
    def download(self, cand: dict, dest: Path) -> Downloaded:
        import yt_dlp

        opts: dict = {
            "format": "141/bestaudio[ext=m4a]/bestaudio",     # 141 = 256k AAC, Premium only
            "outtmpl": str(dest) + ".%(ext)s",
            "quiet": True, "no_warnings": True, "noplaylist": True, "noprogress": True,
            "retries": 3, "socket_timeout": 30,
        }
        if self.cfg.pot_provider:
            opts["extractor_args"] = {"youtubepot-bgutilhttp": {"base_url": [self.cfg.pot_provider]}}
        url = f"https://music.youtube.com/watch?v={cand['source_id']}"
        info = self._ytdlp(url, opts, download=True)
        files = info.get("requested_downloads") or [{}]
        path = Path(files[0].get("filepath") or f"{dest}.{info.get('ext', 'm4a')}")
        if not path.is_file():
            raise Unavailable("YouTube: the download produced no file")
        return Downloaded(path, path.suffix.lstrip("."))

    def stream(self, video_id: str) -> tuple[str, dict]:
        """A direct audio URL for the video and the headers to fetch it with (valid for hours, from
        this server's address only)."""
        opts: dict = {"format": "141/bestaudio[ext=m4a]/bestaudio", "quiet": True, "no_warnings": True,
                      "noplaylist": True, "socket_timeout": 30}
        if self.cfg.pot_provider:
            opts["extractor_args"] = {"youtubepot-bgutilhttp": {"base_url": [self.cfg.pot_provider]}}
        info = self._ytdlp(f"https://music.youtube.com/watch?v={video_id}", opts, download=False, shared=False)
        if not info.get("url"):
            raise Unavailable("YouTube: no audio stream")
        return info["url"], dict(info.get("http_headers") or {})

    def fetch_audio(self, video_id: str, dest_dir: Path) -> Path:
        """The song's audio downloaded by yt-dlp itself (in pieces, as YouTube wants), for when a
        direct address from stream() is refused (403)."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        for old in dest_dir.glob(f"{video_id}.*"):
            if not old.name.endswith(".part"):
                return old
        opts: dict = {"format": "141/140/bestaudio[ext=m4a]/bestaudio", "quiet": True, "no_warnings": True,
                      "noprogress": True, "noplaylist": True, "socket_timeout": 30,
                      "outtmpl": str(dest_dir / "%(id)s.%(ext)s")}
        if self.cfg.pot_provider:
            opts["extractor_args"] = {"youtubepot-bgutilhttp": {"base_url": [self.cfg.pot_provider]}}
        self._ytdlp(f"https://music.youtube.com/watch?v={video_id}", opts, download=True, shared=False)
        got = [f for f in dest_dir.glob(f"{video_id}.*") if not f.name.endswith(".part")]
        if not got:
            raise Unavailable("YouTube: the download made no file")
        return got[0]

    def _ytdlp(self, url: str, opts: dict, download: bool, shared: bool = True) -> dict:
        """Run yt-dlp with a copy of the cookies. `shared`: one at a time, and keep the cookies it
        rotated; a quick lookup for a preview (shared=False) neither waits for downloads nor writes."""
        import contextlib

        import yt_dlp

        with _dl_lock if shared else contextlib.nullcontext():
            tmp_cookies = None
            if self.cfg.youtube_cookies.is_file():
                # yt-dlp writes rotated cookies back on exit: give it a copy, then keep its result
                tmp_cookies = Path(tempfile.mkstemp(suffix=".txt")[1])
                shutil.copyfile(self.cfg.youtube_cookies, tmp_cookies)
                opts = {**opts, "cookiefile": str(tmp_cookies)}
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    return ydl.extract_info(url, download=download)
            except yt_dlp.utils.DownloadError as e:
                raise Unavailable(f"YouTube: {str(e).removeprefix('ERROR: ')[:200]}")
            finally:
                if tmp_cookies:
                    try:
                        if shared and tmp_cookies.stat().st_size > 0:
                            shutil.copyfile(tmp_cookies, self.cfg.youtube_cookies)
                    finally:
                        tmp_cookies.unlink(missing_ok=True)
