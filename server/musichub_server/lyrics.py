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


_STAMP = re.compile(r"\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\]")
_CREDIT = re.compile(r"^(演唱|原唱|音乐总监|音樂總監|乐队|樂隊|伴唱|作词|作詞|作曲|编曲|編曲|制作人|製作人|出品|监制|監製|混音|母带|母帶|录音|錄音|和声|和聲|"
                     r"吉他|贝斯|貝斯|鼓|键盘|鍵盤|弦乐|弦樂|OP|SP|Producer|Composer|Lyricist|Lyrics|Arranger|"
                     r"Mixing|Mastering)\s*[:：]", re.I)


def untimed(text: str) -> str:
    """Timed lyrics as plain lines (the times and the credits taken out), to be timed again from a
    recording they weren't made for (a live version, a video)."""
    out = []
    for line in (text or "").splitlines():
        line = _STAMP.sub("", line).strip()
        if line and not (line.startswith("[") and line.endswith("]")) and not _CREDIT.match(line):
            out.append(line)
    return "\n".join(out)


def is_live(title: str) -> bool:
    """A live performance (its own tempo and length: catalog lyrics' times won't fit it)."""
    t = (title or "").lower()
    return any(w in t for w in ("live", "现场", "現場", "演唱会", "演唱會", "concert"))
