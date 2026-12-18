"""Time-synced lyrics (LRC): NetEase first when the song is on NetEase, then LRCLIB (free, no key)."""
from __future__ import annotations

import httpx

from .sources import Unavailable

LRCLIB = "https://lrclib.net/api"
HEADERS = {"User-Agent": "MusicHub (https://github.com/Fettucciny/MusicHub)"}


def lrclib(title: str, artist: str, album: str = "", duration: float | None = None) -> str | None:
    params = {"track_name": title, "artist_name": artist.split(" / ")[0]}
    if album:
        params["album_name"] = album
    if duration:
        params["duration"] = int(round(duration))
    try:
        r = httpx.get(f"{LRCLIB}/get", params=params, headers=HEADERS, timeout=15)
        if r.status_code == 200:
            body = r.json()
            return body.get("syncedLyrics") or body.get("plainLyrics") or None
        r = httpx.get(f"{LRCLIB}/search", params={"track_name": title, "artist_name": params["artist_name"]},
                      headers=HEADERS, timeout=15)
        for hit in r.json() if r.status_code == 200 else []:
            if duration and hit.get("duration") and abs(hit["duration"] - duration) > 5:
                continue
            if hit.get("syncedLyrics") or hit.get("plainLyrics"):
                return hit.get("syncedLyrics") or hit.get("plainLyrics")
    except (httpx.HTTPError, ValueError):
        return None
    return None


def find(meta: dict, netease_id: str | None, netease) -> str | None:
    if netease_id and netease is not None and netease.enabled:
        try:
            text = netease.lyrics(netease_id)
            if text and "[" in text:
                return text
        except Unavailable:
            pass
    return lrclib(meta.get("title", ""), meta.get("artist", ""), meta.get("album", ""), meta.get("duration"))
