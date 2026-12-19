"""Bilibili videos: their audio track (Bilibili has no music section; any video can be a song).

Bilibili serves a video's sound as its own AAC stream, so only the audio is downloaded (yt-dlp);
an old video without one is downloaded whole and its audio taken out (ffmpeg). Video details and
the list of episodes (分P) come from Bilibili's web API, which wants the visitor cookie every
browser gets (buvid3), fetched once a day.

A video with several episodes is one song per episode: source_id "BV…_p3". Which episode is the
user's choice (asked in the app), never guessed."""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

from ..config import Config
from ..match import split_video_title
from . import UA, Downloaded, Unavailable

API = "https://api.bilibili.com"
HEADERS = {"User-Agent": UA, "Referer": "https://www.bilibili.com/"}


def split_id(source_id: str) -> tuple[str, int | None]:
    """"BV1xx_p3" -> ("BV1xx", 3); "BV1xx" -> ("BV1xx", None)."""
    m = re.fullmatch(r"(.+?)_p(\d+)", source_id)
    return (m.group(1), int(m.group(2))) if m else (source_id, None)


class Bilibili:
    enabled = True

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._cookie: tuple[float, str] | None = None
        self._lock = threading.Lock()

    # ---- the web API ----------------------------------------------------------------------
    def _get(self, url: str, cookie: str = "") -> dict:
        req = urllib.request.Request(url, headers={**HEADERS, **({"Cookie": cookie} if cookie else {})})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)

    def _visitor(self) -> str:
        with self._lock:
            if self._cookie and time.time() - self._cookie[0] < 86400:
                return self._cookie[1]
            spi = self._get(f"{API}/x/frontend/finger/spi").get("data") or {}
            cookie = f"buvid3={spi.get('b_3', '')}; buvid4={spi.get('b_4', '')}"
            self._cookie = (time.time(), cookie)
            return cookie

    def api(self, path: str, **params) -> dict:
        try:
            body = self._get(f"{API}{path}?{urlencode(params)}", self._visitor())
        except Exception as e:  # noqa: BLE001
            raise Unavailable(f"Bilibili: {e}")
        if body.get("code") != 0:
            raise Unavailable(f"Bilibili: {body.get('message') or 'no such video'}")
        return body.get("data") or {}

    def resolve_short(self, url: str) -> str:
        """Where a b23.tv link leads."""
        req = urllib.request.Request(url, headers=HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.geturl()
        except Exception as e:  # noqa: BLE001
            raise Unavailable(f"Bilibili: can't open this short link ({e})")

    # ---- videos ---------------------------------------------------------------------------
    def video(self, vid: str) -> dict:
        """The video's details and its episodes: {bvid, title, owner, pic, year, pages: [{page, part, duration}]}."""
        params = {"aid": vid[2:]} if vid.lower().startswith("av") else {"bvid": vid}
        d = self.api("/x/web-interface/view", **params)
        pic = (d.get("pic") or "").replace("http://", "https://", 1) or None
        year = time.gmtime(d["pubdate"]).tm_year if d.get("pubdate") else None
        pages = [{"page": p.get("page"), "part": p.get("part") or "", "duration": p.get("duration")}
                 for p in d.get("pages") or []]
        return {"bvid": d.get("bvid") or vid, "title": d.get("title") or "", "owner": (d.get("owner") or {}).get("name", ""),
                "pic": pic, "year": year, "duration": d.get("duration"), "pages": pages}

    def candidate(self, v: dict, page: int | None = None) -> dict:
        """One song: the whole video, or one episode of it (named by the episode)."""
        multi = len(v["pages"]) > 1
        part = next((p for p in v["pages"] if p["page"] == page), None) if multi else None
        name = (part["part"] if part and part["part"] else v["title"])
        title, artist = split_video_title(name, v["owner"])
        return {
            "source": "bilibili", "source_id": f"{v['bvid']}_p{part['page']}" if part else v["bvid"],
            "title": title, "artist": artist, "album": v["title"] if part else "",
            "duration": float(part["duration"] if part else (v["duration"] or 0)) or None,
            "year": v["year"], "track_no": part["page"] if part else None, "artwork_url": v["pic"],
        }

    def details(self, source_id: str) -> dict:
        bvid, page = split_id(source_id)
        return self.candidate(self.video(bvid), page)

    # ---- download -------------------------------------------------------------------------
    def download(self, cand: dict, dest: Path) -> Downloaded:
        import yt_dlp

        bvid, page = split_id(cand["source_id"])
        opts = {
            "format": "bestaudio[ext=m4a]/bestaudio/best",      # the audio track; else the whole video
            "outtmpl": str(dest) + ".%(ext)s",
            "quiet": True, "no_warnings": True, "noplaylist": True, "noprogress": True,
            "retries": 3, "socket_timeout": 30, "http_headers": HEADERS,
            # a whole video (no separate sound): keep only its audio
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "m4a"}],
        }
        url = f"https://www.bilibili.com/video/{bvid}" + (f"?p={page}" if page else "")
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except yt_dlp.utils.DownloadError as e:
            raise Unavailable(f"Bilibili: {str(e).removeprefix('ERROR: ')[:200]}")
        done = info.get("requested_downloads") or [{}]
        path = Path(done[0].get("filepath") or f"{dest}.m4a")
        if not path.is_file():
            path = next((p for p in dest.parent.glob(dest.name + ".*") if p.suffix in (".m4a", ".aac", ".mp3")), path)
        if not path.is_file():
            raise Unavailable("Bilibili: the download produced no file")
        return Downloaded(path, path.suffix.lstrip("."))
