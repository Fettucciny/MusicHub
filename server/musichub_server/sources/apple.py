"""Apple Music links give the song's details only (the public iTunes lookup, no account): the
audio is protected and is downloaded from another source.

Playlists: a shared playlist's public web page (music.apple.com/…/playlist/…) carries its song list
as JSON in `<script id="serialized-server-data">`; the songs' clean details then come from one
batched iTunes lookup. No MusicKit token needed. If Apple changes that page, `parse_playlist_page`
is the one place to fix."""
from __future__ import annotations

import json
import re

import httpx

from . import UA, Unavailable

API = "https://itunes.apple.com/lookup"
# A song's names in the language it was released in. Each store shows names in its own language
# where it has a translation: the US store calls 胡大墙 "Daqiang Hu", the China store calls Frank
# Sinatra 弗兰克・辛纳特拉. Asking the song's own store and these, the name most of them agree on is
# the original (translations differ from store to store); a tie keeps the song's own store's name.
# Chinese songs are the exception: Japan and Korea show their artists' English names too ("Jay
# Chou"), so when the China and Taiwan stores agree on a Chinese name (simplified and traditional
# share most characters: 周杰伦 / 周杰倫), the China store's name is kept.
NAME_STORES = ("cn", "tw", "jp", "kr")
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uac00-\ud7af]")


def _cand(r: dict) -> dict:
    art = r.get("artworkUrl100") or ""
    return {
        "source": "apple", "source_id": str(r.get("trackId")), "title": r.get("trackName", ""),
        "artist": r.get("artistName", ""), "album": re.sub(r" - (Single|EP)$", "", r.get("collectionName", "")),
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

    def _stores(self, country: str | None) -> list[str]:
        return list(dict.fromkeys([country or self.country, *NAME_STORES]))

    def tracks(self, ids: list[str], country: str | None = None) -> dict[str, dict]:
        """Candidates by track id: details from the song's own store (else the first store that has
        it), title, artist and album as most stores name them (see NAME_STORES)."""
        ids = [i for i in dict.fromkeys(ids) if i.isdigit()]
        seen: dict[str, list[dict]] = {}          # id -> its candidate in each store, own store first
        for store in self._stores(country):
            for k in range(0, len(ids), 150):
                try:
                    rows = self._lookup(id=",".join(ids[k:k + 150]), country=store)
                except (httpx.HTTPError, ValueError):
                    continue
                for row in rows:
                    if row.get("wrapperType") == "track":
                        seen.setdefault(str(row.get("trackId")), []).append({**_cand(row), "_store": store})
        found = {}
        for tid, versions in seen.items():
            song = dict(versions[0])
            for field in ("title", "artist", "album"):
                by_store = {v["_store"]: v[field] for v in versions}
                cn, tw = by_store.get("cn", ""), by_store.get("tw", "")
                song[field] = cn if _same_chinese(cn, tw) else _vote([v[field] for v in versions])
            song.pop("_store", None)
            # the names other stores use (恋 / 星野源 for "Koi" by Gen Hoshino): searched too when the
            # chosen ones find nothing sure, and kept when they're what found the song
            pairs = {(v["title"], v["artist"]) for v in versions
                     if v["title"] and v["artist"] and not _garbled(v["title"] + v["artist"])}
            pairs.discard((song["title"], song["artist"]))
            song["aliases"] = sorted([list(x) for x in pairs], key=lambda x: (x[0].casefold(), x[1].casefold()))[:4]
            found[tid] = song
        return found

    def search(self, query: str, limit: int = 8, country: str | None = None) -> list[dict]:
        """Songs in Apple Music's catalog (for finding; the audio comes from another source)."""
        r = self.http.get("https://itunes.apple.com/search",
                          params={"term": query, "entity": "song", "limit": limit, "country": country or self.country})
        r.raise_for_status()
        rows = [x for x in r.json().get("results") or [] if x.get("wrapperType") == "track"]
        named = self.tracks([str(x.get("trackId")) for x in rows], country)
        return [named.get(str(x.get("trackId"))) or _cand(x) for x in rows]

    def preview(self, track_id: str, country: str | None = None) -> str:
        """Apple's own 30-second preview of the song (a public AAC file)."""
        for store in self._stores(country):
            try:
                rows = self._lookup(id=track_id, country=store)
            except (httpx.HTTPError, ValueError):
                continue
            url = next((r.get("previewUrl") for r in rows if r.get("previewUrl")), None)
            if url:
                return url
        raise Unavailable("Apple Music: no preview for this song")

    def details(self, track_id: str, country: str | None = None) -> dict:
        song = self.tracks([track_id], country).get(track_id)
        if not song:
            raise Unavailable("Apple Music: song not found")
        return song

    def album(self, album_id: str, country: str | None = None) -> tuple[str, list[dict]]:
        rows = []
        for store in self._stores(country):
            try:
                rows = self._lookup(id=album_id, entity="song", country=store)
            except (httpx.HTTPError, ValueError):
                rows = []
            if any(r.get("wrapperType") == "track" for r in rows):
                break
        songs = [_cand(r) for r in rows if r.get("wrapperType") == "track"]
        if not songs:
            raise Unavailable("Apple Music: album not found")
        named = self.tracks([s["source_id"] for s in songs], country)
        songs = [named.get(s["source_id"]) or s for s in songs]
        return songs[0]["album"] or "Apple Music album", songs

    def playlist(self, url: str, country: str | None = None) -> tuple[str, list[dict], int | None]:
        """(name, songs, how many the playlist has: the page of a very long one may hold only the first part)."""
        r = self.http.get(url, headers={"Accept-Language": "en-US,en;q=0.8"}, follow_redirects=True)
        if r.status_code == 404:
            raise Unavailable("Apple Music: playlist not found (is it shared publicly?)")
        r.raise_for_status()
        name, songs, total = parse_playlist_page(r.text)
        if not songs:
            raise Unavailable("Apple Music: couldn't read this playlist's songs")
        # clean details (original-language names, album, year, track number) from the store
        found = self.tracks([s["source_id"] for s in songs], country)
        return name, [found.get(s["source_id"]) or s for s in songs], total


def parse_playlist_page(html: str) -> tuple[str, list[dict], int | None]:
    """(playlist name, songs as candidates from the page itself, the playlist's song count)."""
    m = re.search(r'<script[^>]*id="serialized-server-data"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return "", [], None
    data = json.loads(m.group(1))
    sections = []

    def walk(x) -> None:
        if isinstance(x, dict):
            if isinstance(x.get("sections"), list):
                sections.extend(s for s in x["sections"] if isinstance(s, dict))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(data)
    name, total, songs = "", None, []
    for sec in sections:
        kind = sec.get("itemKind") or ""
        items = sec.get("items") or []
        if kind == "containerDetailHeaderLockup" and items:
            name = (items[0].get("title") or "").strip()
            total = items[0].get("trackCount")
        elif kind == "trackLockup":
            for it in items:
                cd = it.get("contentDescriptor") or {}
                if cd.get("kind") not in (None, "song"):
                    continue
                sid = str((cd.get("identifiers") or {}).get("storeAdamID") or "")
                artist = ", ".join(l.get("title", "") for l in it.get("subtitleLinks") or [] if l.get("title"))
                album = ((it.get("tertiaryLinks") or [{}])[0].get("title") or "")
                album = re.sub(r" - (Single|EP)$", "", album)
                art = ((it.get("artwork") or {}).get("dictionary") or {}).get("url") or ""
                art = art.replace("{w}x{h}bb.{f}", "1200x1200bb.jpg") if art else None
                dur = it.get("duration")
                if it.get("title"):
                    songs.append({"source": "apple", "source_id": sid, "title": it["title"], "artist": artist,
                                  "album": album, "duration": dur / 1000 if dur else None, "track_no": None,
                                  "year": None, "artwork_url": art})
    return name or "Apple Music playlist", songs, total


def country_of(url: str | None) -> str | None:
    m = re.search(r"music\.apple\.com/([a-z]{2})/", url or "")
    return m.group(1) if m else None


def _vote(names: list[str]) -> str:
    """The name most stores agree on (ignoring case); on a tie, the first (the song's own store).
    Names a store couldn't show ("???") don't count."""
    names = [n for n in names if n and not _garbled(n)]
    if not names:
        return ""
    folded = [n.casefold() for n in names]
    best = max(folded, key=lambda f: (folded.count(f), -folded.index(f)))
    return names[folded.index(best)]


def _garbled(name: str) -> bool:
    return "??" in name or "\ufffd" in name


def _same_chinese(a: str, b: str) -> bool:
    """Both written in CJK and mostly the same characters (simplified vs traditional of one name)."""
    if _garbled(a or "") or _garbled(b or ""):
        return False
    la, lb = CJK.findall(a or ""), CJK.findall(b or "")
    if not la or not lb:
        return False
    if len(la) == len(lb) and len(la) * 2 >= len(re.sub(r"\W", "", a)):   # 萧敬腾 / 蕭敬騰: every character converted
        return True
    ca, cb = set(la), set(lb)
    return len(ca & cb) / max(len(ca), len(cb)) >= 0.5
