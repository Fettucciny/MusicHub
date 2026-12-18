"""For You: music to discover, built from what the library holds.

Sections (each a title, a subtitle and songs, as search results the app can play a clip of and add):
- NetEase's daily recommendations for the signed-in account
- "Because you like …": YouTube Music's radio after a few songs from the library
- "More from …": the most played songs of the artists the library has most of
- NetEase's hot chart
Songs already in the library are left out. Built in the background and kept for a few hours.
"""
from __future__ import annotations

import logging
import random
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("musichub")
KEEP_S = 3 * 3600


class Discover:
    def __init__(self, hub):
        self.hub = hub
        self._lock = threading.Lock()
        self._cache: tuple[float, list[dict]] | None = None

    def sections(self, refresh: bool = False) -> list[dict]:
        with self._lock:
            if self._cache and not refresh and time.time() - self._cache[0] < KEEP_S:
                return self._cache[1]
        built = self._build()
        with self._lock:
            self._cache = (time.time(), built)
        return built

    def _build(self) -> list[dict]:
        hub = self.hub
        rows = hub.db.q("SELECT id, title, artist, source, source_id, origin_source, origin_id FROM tracks "
                        "WHERE deleted = 0 AND status IN ('ready', 'review')")
        have = {(r["source"], r["source_id"]) for r in rows} | {(r["origin_source"], r["origin_id"]) for r in rows}
        names = {_key(r["title"], r["artist"]) for r in rows}

        def fresh(songs: list[dict], limit: int = 12) -> list[dict]:
            out, seen = [], set()
            for s in songs:
                k = _key(s.get("title", ""), s.get("artist", ""))
                if (s.get("source"), s.get("source_id")) in have or k in names or k in seen or not s.get("source_id"):
                    continue
                seen.add(k)
                out.append(s)
            return out[:limit]

        jobs = []
        if hub.netease.enabled:
            jobs.append(lambda: {"id": "daily", "title": "Today's picks", "subtitle": "From NetEase, for you",
                                 "songs": fresh(hub.netease.daily(), 15)})
        yt_seeds = [r for r in rows if r["source"] in ("ytmusic", "youtube")]
        for seed in random.sample(yt_seeds, min(3, len(yt_seeds))):
            jobs.append(lambda seed=seed: {"id": f"radio:{seed['id']}", "title": f"Because you like {seed['title']}",
                                           "subtitle": seed["artist"], "seed": seed["id"],
                                           "songs": fresh(hub.youtube.radio(seed["source_id"]))})
        if hub.netease.enabled:
            ne = [r for r in rows if r["source"] == "netease"]
            counts = Counter((r["artist"] or "").split(" / ")[0] for r in ne)
            for artist, _n in counts.most_common(6)[:2] if counts else []:
                song = next(r for r in ne if (r["artist"] or "").split(" / ")[0] == artist)

                def more(song=song):
                    name, top = hub.netease.artist_top(song["source_id"])
                    return {"id": f"artist:{name}", "title": f"More from {name}", "subtitle": "Their most played",
                            "songs": fresh(top)}
                jobs.append(more)
            jobs.append(lambda: {"id": "chart", "title": "Hot right now", "subtitle": "NetEase's hot songs chart",
                                 "songs": fresh(hub.netease.chart(), 20)})

        def run(job):
            try:
                return job()
            except Exception as e:  # noqa: BLE001 (one section failing leaves the others)
                log.warning("discover: %s", e)
                return None

        with ThreadPoolExecutor(max_workers=4) as ex:
            sections = list(ex.map(run, jobs))
        return [s for s in sections if s and s["songs"]]


def _key(title: str, artist: str) -> tuple[str, str]:
    from .match import norm
    return norm(title or ""), norm((artist or "").split(" / ")[0])
