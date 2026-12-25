"""For You: music to discover, by the styles of the music in the library, not by its artists.

Every song in the library gets its styles (曲风) from NetEase (its own NetEase id, or the same song
found on NetEase), kept in styles.json so each song is looked up once. The styles the library has
most of each make a section of that style's popular songs. Around them:
- NetEase's daily recommendations for the signed-in account
- "Sounds like …": YouTube Music's radio after a song in the library, without that song's artist.
  The seeds are the songs played most (the app reports each song listened to for 15 s or more, and
  each one skipped before that: POST /v1/plays); until there are any, random YouTube Music songs.
No artist appears more than twice in For You, and songs in the library are left out, and so are
songs skipped more often than played (also from a For You built before the skip). Built in the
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
RETRY_S = 120               # a For You with a section that failed is built again this soon
LOOKUPS_PER_BUILD = 80      # songs whose styles are looked up per build (the rest next time)
STYLE_SECTIONS = 4
PER_ARTIST = 2
SEEDS = 2              # "Sounds like" sections
TOP_PLAYED = 10        # the seeds are drawn from the songs played most, more often the more played
MAKE_AHEAD = 2         # songs per section made ready to play before anyone asks


class Discover:
    def __init__(self, hub):
        self.hub = hub
        self._lock = threading.Lock()
        self._build_lock = threading.Lock()
        self._cache: tuple[float, list[dict]] | None = None     # (good until, sections)
        self._styles_file = hub.cfg.data_dir / "styles.json"
        self._names: dict[int, str] | None = None
        self._similar: dict[tuple, tuple[float, list[dict]]] = {}
        self._ahead = ThreadPoolExecutor(max_workers=1, thread_name_prefix="make-ahead")

    def warm(self) -> None:
        """Build For You in the background (at startup, and when it's old), so a look never waits for it."""
        threading.Thread(target=lambda: self._safe_sections(), daemon=True, name="discover-warm").start()

    def _safe_sections(self) -> None:
        try:
            self.sections(refresh=True)
        except Exception as e:  # noqa: BLE001
            log.warning("discover warm-up: %s", e)

    def sections(self, refresh: bool = False) -> list[dict]:
        """For You as it was last built; an old one is shown at once while a new one is built."""
        cached = self._cache
        if cached and not refresh:
            if time.time() > cached[0] and not self._build_lock.locked():
                self.warm()
            return cached[1]
        with self._build_lock:
            if self._cache and self._cache is not cached:       # built while this one waited
                return self._cache[1]
            built, complete = self._build()
            self._cache = (time.time() + (KEEP_S if complete else RETRY_S), built)
        self._make_ahead(built)
        return built

    def with_ready(self, sections: list[dict]) -> list[dict]:
        """The sections, each song marked `ready` when it's made already (plays at once), without
        songs skipped since the sections were built."""
        heard = self.heard()
        out = []
        for sec in sections:
            songs = [{**s, "ready": self.hub.listen_ready(s["source"], s["source_id"])}
                     for s in sec["songs"] if not heard.skipped(s)]
            if songs:
                out.append({**sec, "songs": songs})
        return out

    def heard(self) -> "Heard":
        return Heard(self.hub.db.play_counts())

    def _seeds(self, rows, heard: "Heard") -> list[tuple]:
        """The "Sounds like" songs: (library row, played often?). Drawn from the songs played most,
        weighted by how often; topped up with random YouTube Music songs."""
        by_id = {r["id"]: r for r in rows}
        pool = [(n, by_id[tid]) for n, tid in heard.top if tid in by_id]
        seeds: list[tuple] = []
        artists: set = set()
        while pool and len(seeds) < SEEDS:
            i = random.choices(range(len(pool)), weights=[n for n, _ in pool])[0]
            _, row = pool.pop(i)
            artist = _key(row["title"], row["artist"])[1]
            if artist not in artists:
                artists.add(artist)
                seeds.append((row, True))
        if len(seeds) < SEEDS:
            yt = [r for r in rows if r["source"] in ("ytmusic", "youtube") and r["id"] not in heard.skipped_tracks
                  and _key(r["title"], r["artist"])[1] not in artists]
            seeds += [(r, False) for r in random.sample(yt, min(SEEDS - len(seeds), len(yt)))]
        return seeds

    def _video_id(self, row) -> str:
        """The song on YouTube Music (whose radio makes a section): its own id, or found there."""
        row = dict(row)
        if row.get("source") in ("ytmusic", "youtube") and row.get("source_id"):
            return row["source_id"]
        if row.get("origin_source") in ("ytmusic", "youtube") and row.get("origin_id"):
            return row["origin_id"]
        found = self.hub.youtube.search(f"{row['title']} {(row.get('artist') or '').split(' / ')[0]}", "ytmusic", 5)
        cand, score = match.best({"title": row["title"], "artist": row.get("artist") or "",
                                  "duration": row.get("duration")}, found)
        if cand and score >= match.REVIEW:
            return cand["source_id"]
        raise LookupError(f"{row['title']} isn't on YouTube Music")

    def similar(self, song: dict, limit: int = 15) -> list[dict]:
        """Songs like this one (YouTube Music's radio after it), from NetEase where NetEase has them;
        each says if the library has it (`library_id`). Kept a few hours per song."""
        k = _key(song.get("title", ""), song.get("artist", ""))
        with self._lock:
            hit = self._similar.get(k)
        if hit and time.time() - hit[0] < KEEP_S:
            songs = hit[1]
        else:
            radio = self.hub.youtube.radio(self._video_id(song), limit + 5)

            def other(s: dict) -> bool:       # not the song itself (another version, or NetEase's copy)
                names = {_key(s.get("title", ""), s.get("artist", ""))}
                if s.get("was"):
                    names.add(_key(*s["was"]))
                return k not in names

            songs = [s for s in self._faster(radio) if other(s)][:limit]
            with self._lock:
                self._similar[k] = (time.time(), songs)
        return [{**s, "library_id": self.hub.in_library(s)} for s in songs]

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
    def _build(self) -> tuple[list[dict], bool]:
        """(the sections, whether every one could be fetched)."""
        hub = self.hub
        rows = hub.db.q("SELECT id, title, artist, album, duration, source, source_id, origin_source, origin_id "
                        "FROM tracks WHERE deleted = 0 AND status IN ('ready', 'review')")
        have = {(r["source"], r["source_id"]) for r in rows} | {(r["origin_source"], r["origin_id"]) for r in rows}
        names = {_key(r["title"], r["artist"]) for r in rows}
        shown: set = set()
        per_artist: Counter = Counter()
        heard = self.heard()

        def fresh(songs: list[dict], limit: int, avoid: str | None) -> list[dict]:
            out = []
            for s in songs:
                k = _key(s.get("title", ""), s.get("artist", ""))
                was = _key(*s["was"]) if s.get("was") else k     # as YouTube spelled it (before NetEase's copy)
                if ((s.get("source"), s.get("source_id")) in have or k in names or was in names or k in shown
                        or not s.get("source_id") or heard.skipped(s) or per_artist[k[1]] >= PER_ARTIST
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
        for seed, often in self._seeds(rows, heard):
            jobs.append((f"Sounds like {seed['title']}",
                         "You play this one a lot" if often else "Similar music by other artists", f"radio:{seed['id']}",
                         lambda seed=seed: self._faster(hub.youtube.radio(self._video_id(seed), 25)), 12,
                         _key(seed["title"], seed["artist"])))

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
        return sections, all(fetched)


class Heard:
    """The app's listening, per song: played (15 s or more) and skipped (before 15 s)."""

    def __init__(self, counts) -> None:
        self.items: set = set()          # (source, source_id) skipped more often than played
        self.keys: set = set()           # the same by title and artist
        self.skipped_tracks: set = set()  # library ids
        top = []
        for c in counts:
            plays, skips = c["plays"] or 0, c["skips"] or 0
            if skips > plays:
                if c["source"] and c["source_id"]:
                    self.items.add((c["source"], c["source_id"]))
                self.keys.add(_key(c["title"], c["artist"]))
                if c["track_id"]:
                    self.skipped_tracks.add(c["track_id"])
            elif c["track_id"] and plays - skips > 0:
                top.append((plays - skips, c["track_id"]))
        top.sort(key=lambda x: -x[0])
        self.top = top[:TOP_PLAYED]      # (plays less skips, library id), most first

    def skipped(self, song: dict) -> bool:
        if (song.get("source"), song.get("source_id")) in self.items:
            return True
        k = _key(song.get("title", ""), song.get("artist", ""))
        was = _key(*song["was"]) if song.get("was") else k
        return bool(self.keys) and (k in self.keys or was in self.keys)


def _like(k: tuple[str, str], seed: tuple[str, str] | None) -> bool:
    """The seed song again (another version) or its artist (spelled another way: "高爾宣OSN")."""
    if not seed:
        return False
    (title, artist), (s_title, s_artist) = k, seed
    same = lambda a, b: bool(a and b) and (a in b or b in a)      # noqa: E731
    return same(artist, s_artist) or (len(min(title, s_title, key=len)) >= 3 and same(title, s_title))


def _key(title: str, artist: str) -> tuple[str, str]:
    return norm(title or ""), norm((artist or "").split(" / ")[0])
