"""Apple Music links give the song's details only (the public iTunes lookup, no account): the
audio is protected and is downloaded from another source. Playlists need Apple's MusicKit API,
which this server doesn't use."""
from __future__ import annotations

import re

import httpx

from . import UA, Unavailable

API = "https://itunes.apple.com/lookup"


def _cand(r: dict) -> dict:
    art = r.get("artworkUrl100") or ""
    return {
        "source": "apple", "source_id": str(r.get("trackId")), "title": r.get("trackName", ""),
        "artist": r.get("artistName", ""), "album": r.get("collectionName", ""),
        "duration": (r.get("trackTimeMillis") or 0) / 1000 or None, "track_no": r.get("trackNumber"),
        "year": int(r["releaseDate"][:4]) if r.get("releaseDate") else None,
        "artwork_url": re.sub(r"/\d+x\d+bb\.", "/1200x1200bb.", art) or None,
    }


class Apple:
    def __init__(self, country: str = "us"):
        self.http = httpx.Client(timeout=15, headers={"User-Agent": UA})
        self.country = country

    def _lookup(self, **params) -> list[dict]:
        r = self.http.get(API, params={"country": self.country, **params})
        r.raise_for_status()
        return r.json().get("results") or []

    def details(self, track_id: str, country: str | None = None) -> dict:
        songs = [r for r in self._lookup(id=track_id, country=country or self.country) if r.get("wrapperType") == "track"]
        if not songs:
            raise Unavailable("Apple Music: song not found")
        return _cand(songs[0])

    def album(self, album_id: str, country: str | None = None) -> tuple[str, list[dict]]:
        rows = self._lookup(id=album_id, entity="song", country=country or self.country)
        coll = next((r for r in rows if r.get("wrapperType") == "collection"), {})
        songs = [_cand(r) for r in rows if r.get("wrapperType") == "track"]
        if not songs:
            raise Unavailable("Apple Music: album not found")
        return coll.get("collectionName") or "Apple Music album", songs


def country_of(url: str | None) -> str | None:
    m = re.search(r"music\.apple\.com/([a-z]{2})/", url or "")
    return m.group(1) if m else None
