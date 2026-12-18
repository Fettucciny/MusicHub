"""Lyrics, time-synced (LRC) when anyone has them, so the app can follow the song and seek by line.

Synced first: NetEase (when the song is on NetEase), then LRCLIB (free, no key), with the title as
it is and then cleaned of "(feat. …)", "(Live)" and the like. Plain lyrics only if nobody has synced
ones: LRCLIB's, then YouTube Music's (shown, but a plain line can't be seeked to)."""
from __future__ import annotations

import re

import httpx

from .sources import Unavailable

LRCLIB = "https://lrclib.net/api"
HEADERS = {"User-Agent": "MusicHub (https://github.com/Fettucciny/MusicHub)"}
SYNCED = re.compile(r"\[\d{1,3}:\d{1,2}")


def is_synced(text: str | None) -> bool:
    return bool(text and SYNCED.search(text))


def clean_title(title: str) -> str:
    """'Without You — Acoustic Version (feat. Vicky Chen)' -> 'Without You'."""
    t = re.sub(r"\s*[(\[（【][^)\]）】]*[)\]）】]", "", title or "")
    t = re.sub(r"\s+[-–—]\s+.*$", "", t)
    return t.strip() or (title or "").strip()


def lrclib(title: str, artist: str, album: str = "", duration: float | None = None) -> tuple[str | None, str | None]:
    """(synced, plain) from LRCLIB."""
    artist = (artist or "").split(" / ")[0]
    params = {"track_name": title, "artist_name": artist}
    if album:
        params["album_name"] = album
    if duration:
        params["duration"] = int(round(duration))
    synced = plain = None
    try:
        r = httpx.get(f"{LRCLIB}/get", params=params, headers=HEADERS, timeout=15)
        if r.status_code == 200:
            body = r.json()
            synced, plain = body.get("syncedLyrics"), body.get("plainLyrics")
            if synced:
                return synced, plain
        r = httpx.get(f"{LRCLIB}/search", params={"track_name": title, "artist_name": artist},
                      headers=HEADERS, timeout=15)
        for hit in r.json() if r.status_code == 200 else []:
            if duration and hit.get("duration") and abs(hit["duration"] - duration) > 5:
                continue
            if hit.get("syncedLyrics"):
                return hit["syncedLyrics"], hit.get("plainLyrics") or plain
            plain = plain or hit.get("plainLyrics")
    except (httpx.HTTPError, ValueError):
        pass
    return synced, plain


def find(meta: dict, netease_id: str | None, netease, youtube=None, video_id: str | None = None) -> str | None:
    plain = None
    if netease_id and netease is not None and netease.enabled:
        try:
            text = netease.lyrics(netease_id)
            if is_synced(text):
                return text
            plain = text or plain
        except Unavailable:
            pass
    title, artist = meta.get("title", ""), meta.get("artist", "")
    tried = set()
    for t in (title, clean_title(title)):
        if not t or t in tried:
            continue
        tried.add(t)
        synced, p = lrclib(t, artist, meta.get("album", "") if t == title else "", meta.get("duration"))
        if synced:
            return synced
        plain = plain or p
    if not plain and youtube is not None and video_id:
        try:
            plain = youtube.lyrics(video_id)
        except Exception:  # noqa: BLE001 (lyrics are nice to have)
            pass
    return plain
