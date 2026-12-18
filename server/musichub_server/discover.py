"""For You: music to discover, by the styles of the music in the library, not by its artists.

Every song in the library gets its styles (曲风) from NetEase (its own NetEase id, or the same song
found on NetEase), kept in styles.json so each song is looked up once. The styles the library has
most of each make a section of that style's popular songs. Around them:
- NetEase's daily recommendations for the signed-in account
- "Sounds like …": YouTube Music's radio after a song in the library, without that song's artist
No artist appears more than twice in For You, and songs in the library are left out. Built in the
background and kept for a few hours.

Songs start sooner from NetEase (about 4 s the first time) than from YouTube (about 8 s: finding
YouTube's audio takes most of it), so a song YouTube Music recommends is played from NetEase when
NetEase has the same song, and from YouTube only when it hasn't. The first songs of each section
are made ahead, so pressing play starts at once.
"""
from __future__ import annotations

import json
import logging
import random
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from . import match
from .match import norm

log = logging.getLogger("musichub")
KEEP_S = 3 * 3600
LOOKUPS_PER_BUILD = 80      # songs whose styles are looked up per build (the rest next time)
STYLE_SECTIONS = 4
PER_ARTIST = 2
MAKE_AHEAD = 2         # songs per section made ready to play before anyone asks


class Discover:
    def __init__(self, hub):
        self.hub = hub
        self._lock = threading.Lock()
        self._build_lock = threading.Lock()
        self._cache: tuple[float, list[dict]] | None = None
        self._styles_file = hub.cfg.data_dir / "styles.json"
        self._names: dict[int, str] | None = None
        self._ahead = ThreadPoolExecutor(max_workers=1, thread_name_prefix="make-ahead")

    def warm(self) -> None:
        """Build For You in the background (at startup), so the first look is quick."""
        threading.Thread(target=lambda: self._safe_sections(), daemon=True, name="discover-warm").start()

    def _safe_sections(self) -> None:
        try:
            self.sections()
        except Exception as e:  # noqa: BLE001
            log.warning("discover warm-up: %s", e)

    def sections(self, refresh: bool = False) -> list[dict]:
        with self._lock:
            if self._cache and not refresh and time.time() - self._cache[0] < KEEP_S:
                return self._cache[1]
        with self._build_lock:
            built = self._build()
        with self._lock:
            self._cache = (time.time(), built)
        self._make_ahead(built)
        return built

    def with_ready(self, sections: list[dict]) -> list[dict]:
        """The sections, each song marked `ready` when it's made already (plays at once)."""
        return [{**sec, "songs": [{**s, "ready": self.hub.listen_ready(s["source"], s["source_id"])}
                                  for s in sec["songs"]]} for sec in sections]

    def _make_ahead(self, sections: list[dict]) -> None:
        """Make the first songs of each section in the background, one at a time."""
        def make(s):
            try:
                self.hub.listen(s["source"], s["source_id"])
            except Exception as e:  # noqa: BLE001 (it's made when played instead)
                log.info("make ahead %s:%s: %s", s["source"], s["source_id"], e)
        for rank in range(MAKE_AHEAD):
            for sec in sections:
                if rank < len(sec["songs"]):
                    self._ahead.submit(make, sec["songs"][rank])

    def _netease_copy(self, song: dict) -> dict:
        """The same song on NetEase, if NetEase has it and can play it; else the song as it was."""
        hub = self.hub
        if song.get("source") == "netease" or not hub.netease.enabled:
            return song
        try:
            found = hub.netease.search(f"{song['title']} {(song.get('artist') or '').split(' / ')[0]}", 5)
            cand, score = match.best(song, found)
            if cand and score >= match.AUTO_ACCEPT:
                hub.netease.stream(cand["source_id"])        # raises when this account can't play it
                return {**cand, "was": [song.get("title", ""), song.get("artist", "")]}
        except Exception as e:  # noqa: BLE001 (YouTube's then)
            log.info("NetEase copy of %s: %s", song.get("title"), e)
        return song

    def _faster(self, songs: list[dict]) -> list[dict]:
        with ThreadPoolExecutor(max_workers=4) as ex:
            return list(ex.map(self._netease_copy, songs))

    # ---- styles of the library ------------------------------------------------------------
    def _load_styles(self) -> dict[str, dict]:
        try:
            return json.loads(self._styles_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def library_styles(self, rows) -> Counter:
        """How many songs of the library have each style: {(tag id, name): count}."""
        hub = self.hub
        known = self._load_styles()
        todo = [r for r in rows if r["id"] not in known][:LOOKUPS_PER_BUILD]

        def look(r) -> tuple[str, dict]:
            try:
                ne = r["source_id"] if r["source"] == "netease" else hub._netease_twin(dict(r))
                return r["id"], {"ne": ne, "styles": hub.netease.styles(ne) if ne else []}
            except Exception as e:  # noqa: BLE001 (tried again next build)
                log.info("styles of %s: %s", r["id"], e)
                return r["id"], {}

        if todo and hub.netease.enabled:
            with ThreadPoolExecutor(max_workers=4) as ex:
                for tid, got in ex.map(look, todo):
                    if got:
                        known[tid] = got
            tmp = self._styles_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(known, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._styles_file)
        live = {r["id"] for r in rows}
        counts: Counter = Counter()
        for tid, got in known.items():
            if tid in live:
                for tag_id, name in {tuple(s) for s in got.get("styles") or []}:
                    counts[(tag_id, name)] += 1
        return counts

    def _style_name(self, tag_id: int, name: str) -> str:
        if self._names is None:
            try:
                self._names = self.hub.netease.style_names()
            except Exception:  # noqa: BLE001
                self._names = {}
        return self._names.get(tag_id) or name.split("-")[-1]

    # ---- building -------------------------------------------------------------------------
    def _build(self) -> list[dict]:
        hub = self.hub
        rows = hub.db.q("SELECT id, title, artist, album, duration, source, source_id, origin_source, origin_id "
                        "FROM tracks WHERE deleted = 0 AND status IN ('ready', 'review')")
        have = {(r["source"], r["source_id"]) for r in rows} | {(r["origin_source"], r["origin_id"]) for r in rows}
        names = {_key(r["title"], r["artist"]) for r in rows}
        shown: set = set()
        per_artist: Counter = Counter()

        def fresh(songs: list[dict], limit: int, avoid: str | None) -> list[dict]:
            out = []
            for s in songs:
                k = _key(s.get("title", ""), s.get("artist", ""))
                was = _key(*s["was"]) if s.get("was") else k     # as YouTube spelled it (before NetEase's copy)
                if ((s.get("source"), s.get("source_id")) in have or k in names or was in names or k in shown
                        or not s.get("source_id") or per_artist[k[1]] >= PER_ARTIST
                        or _like(k, avoid) or _like(was, avoid)):
                    continue
                shown.add(k)
                per_artist[k[1]] += 1
                out.append(s)
                if len(out) >= limit:
                    break
            return out

        def shuffled(fetch):
            def run():
                songs = list(fetch())
                random.shuffle(songs)
                return songs
            return run

        jobs: list = []      # (title, subtitle, id, fetch, limit, artist to leave out)
        if hub.netease.enabled:
            jobs.append(("Today's picks", "From NetEase, for you", "daily", hub.netease.daily, 15, None))
            styles = self.library_styles(rows)
            # the finer styles ("J-Pop") say more than the broad ones ("Pop") they belong to
            fine = [(k, n) for k, n in styles.most_common() if "-" in k[1]] or styles.most_common()
            for (tag_id, name), n in fine[:STYLE_SECTIONS]:
                jobs.append((self._style_name(tag_id, name), f"A style you play: {n} of your songs", f"style:{tag_id}",
                             shuffled(lambda tag_id=tag_id: hub.netease.style_songs(tag_id)), 12, None))
        yt_seeds = [r for r in rows if r["source"] in ("ytmusic", "youtube")]
        for seed in random.sample(yt_seeds, min(2, len(yt_seeds))):
            jobs.append((f"Sounds like {seed['title']}", "Similar music by other artists", f"radio:{seed['id']}",
                         lambda seed=seed: self._faster(hub.youtube.radio(seed["source_id"], 25)), 12, _key(seed["title"], seed["artist"])))

        def run(job):
            title, subtitle, sid, fetch, limit, avoid = job
            try:
                return title, subtitle, sid, fetch(), limit, avoid
            except Exception as e:  # noqa: BLE001 (one section failing leaves the others)
                log.warning("discover %s: %s", sid, e)
                return None

        with ThreadPoolExecutor(max_workers=4) as ex:
            fetched = list(ex.map(run, jobs))
        sections = []
        for got in fetched:          # in order, so the artist cap favours the earlier sections
            if not got:
                continue
            title, subtitle, sid, songs, limit, avoid = got
            picked = fresh(songs, limit, avoid)
            if picked:
                sections.append({"id": sid, "title": title, "subtitle": subtitle, "songs": picked})
        return sections


def _like(k: tuple[str, str], seed: tuple[str, str] | None) -> bool:
    """The seed song again (another version) or its artist (spelled another way: "高爾宣OSN")."""
    if not seed:
        return False
    (title, artist), (s_title, s_artist) = k, seed
    same = lambda a, b: bool(a and b) and (a in b or b in a)      # noqa: E731
    return same(artist, s_artist) or (len(min(title, s_title, key=len)) >= 3 and same(title, s_title))


def _key(title: str, artist: str) -> tuple[str, str]:
    return norm(title or ""), norm((artist or "").split(" / ")[0])
