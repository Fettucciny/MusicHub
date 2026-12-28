"""The work: a shared link becomes tracks (and maybe a playlist); each track is matched against the
sources in the user's order, downloaded, tagged and filed into the library."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import loudness, files, links, lyrics, match
from .config import SOURCES, Config
from .db import Database
from .sources import Unavailable
from . import align, clips
from .sources.apple import Apple, country_of
from .sources.bilibili import Bilibili
from .sources.netease import NetEase
from .sources.youtube import YouTube

log = logging.getLogger("musichub")


class Hub:
    def __init__(self, cfg: Config, db: Database, netease: NetEase | None = None, youtube: YouTube | None = None,
                 apple: Apple | None = None, start_workers: bool = True, bilibili: Bilibili | None = None):
        self.cfg, self.db = cfg, db
        self.netease = netease or NetEase(cfg)
        self.youtube = youtube or YouTube(cfg)
        self.apple = apple or Apple()
        self.bilibili = bilibili or Bilibili(cfg)
        self.pool = ThreadPoolExecutor(max_workers=max(1, cfg.workers), thread_name_prefix="musichub")
        self._busy: set[str] = set()
        self._lock = threading.Lock()
        self._song_lyrics: dict = {}     # lyrics of songs not in the library, by song (song_lyrics)
        for d in (cfg.data_dir, cfg.music_dir, cfg.phone_dir, cfg.art_dir, self.tmp_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.start_workers = start_workers
        # lyrics timing (align.py): one song at a time, at low priority, so it never slows the rest
        self.align_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="musichub-align",
                                             initializer=lambda: os.nice(10))
        self._aligning: set[str] = set()
        # loudness (loudness.py): measured one song at a time, at low priority
        self.loud_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="musichub-loud",
                                            initializer=lambda: os.nice(10))
        self._stream_loudness: dict[str, float | None] = {}
        self._apple_as: dict[str, tuple[str, str]] = {}     # Apple song id -> the same song where it can be played
        self._align_skip_file = cfg.data_dir / "align_skip.json"
        if start_workers:
            self.disk_cleanup()     # half-finished downloads from before a restart
            self.resume()

    @property
    def tmp_dir(self) -> Path:
        return self.cfg.data_dir / "tmp"

    # ---- settings ---------------------------------------------------------------------------
    def source_order(self) -> list[str]:
        order = self.db.setting("source_order") or self.cfg.source_order
        return [s for s in order if s in SOURCES]

    def enabled(self, source: str) -> bool:
        return self.netease.enabled if source == "netease" else True

    # ---- queueing ---------------------------------------------------------------------------
    def resume(self) -> None:
        for row in self.db.q("SELECT id FROM jobs WHERE status IN ('queued', 'running') ORDER BY created_at"):
            self.pool.submit(self._safe, self.run_job, row[0])
        for tid in self.db.pending_tracks():
            self.queue_track(tid)
        # songs from before loudness was kept, or whose file changed
        for row in self.db.q("SELECT id FROM tracks WHERE deleted = 0 AND status IN ('ready', 'review') "
                             "AND loudness IS NULL AND phone_path IS NOT NULL"):
            self.queue_loudness(row["id"])
        skip = self._align_skipped()
        for row in self.db.q("SELECT id, lyrics FROM tracks WHERE deleted = 0 AND status IN ('ready', 'review') "
                             "AND lyrics IS NOT NULL AND lyrics != ''"):
            if not lyrics.is_synced(row["lyrics"]) and row["id"] not in skip:
                self.queue_align(row["id"])

    # ---- loudness ---------------------------------------------------------------------------
    def queue_loudness(self, tid: str) -> None:
        if self.start_workers:
            self.loud_pool.submit(self._safe, self._measure_track, tid)

    def _measure_track(self, tid: str) -> None:
        row = self.db.track(tid)
        if not row or not row["phone_path"] or not Path(row["phone_path"]).is_file():
            return
        value = loudness.measure(row["phone_path"])
        if value is not None:
            self.db.set_loudness(tid, round(value, 1))

    def stream_loudness(self, source: str, source_id: str) -> float | None:
        """The loudness of a song played without adding it, once its file is made (else None)."""
        if source == "apple":
            if source_id not in self._apple_as:
                return None
            source, source_id = self._apple_as[source_id]
        key = f"{source}:{source_id}"
        if key in self._stream_loudness:
            return self._stream_loudness[key]
        made = clips.cached(self.tmp_dir / "clips", key, 0.0, None)
        if not made:
            return None
        value = loudness.measure(made)
        value = round(value, 1) if value is not None else None
        self._stream_loudness[key] = value
        return value

    # ---- lyrics timing ----------------------------------------------------------------------
    def _align_skipped(self) -> set[str]:
        """Songs whose lyrics couldn't be lined up (not tried again at every start)."""
        try:
            return set(json.loads(self._align_skip_file.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return set()

    def queue_align(self, tid: str, retime: bool = False) -> bool:
        """Give the song's plain lyrics times, in the background. False: not done here. `retime`:
        lyrics that have times already, but for another recording (a live version, a video), are
        timed again from this one."""
        if not self.start_workers or os.environ.get("MUSICHUB_ALIGN", "1") == "0":
            return False
        with self._lock:
            if tid in self._aligning:
                return True
            self._aligning.add(tid)
        self.align_pool.submit(self._safe, self._align, tid, retime)
        return True

    def _align(self, tid: str, retime: bool = False) -> None:
        try:
            row = self.db.track(tid)
            text = row["lyrics"] if row else None
            path = Path(row["original_path"]) if row and row["original_path"] else None
            if not text or not path or not path.is_file() or (lyrics.is_synced(text) and not retime):
                return
            plain = lyrics.untimed(text) if lyrics.is_synced(text) else text
            texts = [plain] + (self._other_lyrics(dict(row), plain) if retime else [])
            log.info("timing lyrics of %s: %d candidates", tid, len(texts))
            lrc, share, which = align.align_best(path, texts, row["duration"] or 0.0, self.cfg.data_dir / "models")
            if lrc and which > 0:
                log.info("lyrics of %s were another song's: using the ones that fit the recording", tid)
            now = self.db.track(tid)
            if lrc and now and now["lyrics"] == text:          # unchanged meanwhile
                self.db.update_track(tid, lyrics=lrc)
                try:
                    self.retag(tid)
                except Exception:  # noqa: BLE001
                    log.exception("retag after timing lyrics %s", tid)
            elif not lrc:
                skip = self._align_skipped() | {tid}
                self._align_skip_file.write_text(json.dumps(sorted(skip)), encoding="utf-8")
        finally:
            with self._lock:
                self._aligning.discard(tid)

    def _other_lyrics(self, meta: dict, have: str) -> list[str]:
        """Other lyrics under the song's name (NetEase, by title and every artist): the ones it has
        may be another song's with the same title."""
        if not self.netease.enabled:
            return []
        title = lyrics.clean_title(meta.get("title") or "") or meta.get("title") or ""
        artists = re.sub(r"\s*[/&,、]\s*", " ", meta.get("artist") or "")
        out, seen = [], {have}
        try:
            found = self.netease.search(f"{title} {artists}".strip(), 6)
        except Exception as e:  # noqa: BLE001 (the lyrics it has are still tried)
            log.warning("other lyrics for %s: %s", meta.get("title"), e)
            return []
        for cand in found:
            try:
                text = self.netease.lyrics(cand["source_id"])
            except Exception:  # noqa: BLE001
                continue
            plain = lyrics.untimed(text) if text and lyrics.is_synced(text) else text
            if plain and plain not in seen:
                seen.add(plain)
                out.append(plain)
        return out

    def _safe(self, fn, *args) -> None:
        try:
            fn(*args)
        except Exception:  # noqa: BLE001 (a worker must never die)
            log.exception("%s%s failed", fn.__name__, args)

    def queue_track(self, tid: str) -> None:
        with self._lock:
            if tid in self._busy:
                return
            self._busy.add(tid)
        self.pool.submit(self._safe, self.process_track, tid)

    def share(self, url: str | None, text: str | None, playlist_id: str | None, new_playlist: bool | None) -> str:
        jid = self.db.add_job(url, text, playlist_id, bool(new_playlist) if new_playlist is not None else True)
        self.pool.submit(self._safe, self.run_job, jid)
        return jid

    # ---- jobs: link -> wanted songs ---------------------------------------------------------
    def resolve(self, link: links.Link, chosen: list[int] | None = None,
                note: dict | None = None) -> tuple[str | None, list[dict]]:
        """(playlist name for a list, the songs wanted). Song dicts carry the shared item's
        source and id, so a song already on that source can be taken as it is. A Bilibili video
        with several episodes raises ChooseEpisode until `chosen` says which. `note` gets a
        playlist's real length ("total") when the source tells it."""
        if link.source == "bilibili":
            if link.kind == "short":
                target = links.parse(self.bilibili.resolve_short(link.id))
                if not target or target.source != "bilibili" or target.kind != "video":
                    raise Unavailable("can't open this Bilibili short link")
                link = target
            v = self.bilibili.video(link.id)
            if len(v["pages"]) <= 1:
                return None, [self.bilibili.candidate(v)]
            if not chosen:
                raise ChooseEpisode(v, link.part)
            picked = [self.bilibili.candidate(v, p) for p in chosen if any(x["page"] == p for x in v["pages"])]
            if not picked:
                raise Unavailable("none of those episodes is in the video")
            return (v["title"] if len(picked) > 1 else None), picked
        if link.source == "netease" and link.kind == "short":
            target = links.parse(self.netease.resolve_short(link.id))
            if not target or target.kind == "short":
                raise Unavailable("can't open this NetEase short link")
            link = target
        if link.source == "netease":
            if link.kind == "song":
                return None, [self.netease.details(link.id)]
            if link.kind == "playlist":
                return self.netease.playlist(link.id)
            return self.netease.album(link.id)
        if link.source in ("ytmusic", "youtube"):
            if link.kind == "song":
                return None, [self.youtube.details(link.id, link.source)]
            return self.youtube.playlist(link.id, link.source)
        if link.source == "apple":
            country = country_of(link.url)
            if link.kind == "song":
                return None, [self.apple.details(link.id, country)]
            if link.kind == "album":
                return self.apple.album(link.id, country)
            if link.kind == "playlist":
                name, songs, total = self.apple.playlist(link.url, country)
                if note is not None:
                    note["total"] = total
                return name, songs
            raise Unavailable("That Apple Music link isn't a song, album or playlist")
        return None, [{"query": link.id, "title": link.id, "artist": ""}]

    def run_job(self, jid: str) -> None:
        job = self.db.job(jid)
        if not job:
            return
        self.db.update_job(jid, status="running", message="Reading the link…")
        link = links.parse(job["url"] or job["text"] or "")
        if not link:
            self.db.update_job(jid, status="failed", message="That isn't a song or playlist link MusicHub knows")
            return
        try:
            chosen = json.loads(job["chosen"]) if job["chosen"] else None
            note: dict = {}
            list_name, wanted = self.resolve(link, chosen, note)
        except ChooseEpisode as c:
            # which episode is the song: the user picks in the app (POST /v1/jobs/{id}/choose)
            self.db.update_job(jid, status="choose", title=c.video["title"],
                               message=f"{len(c.video['pages'])} episodes: pick the one you want",
                               choices=json.dumps({"pages": c.video["pages"], "linked": c.linked,
                                                   "artwork_url": c.video["pic"]}, ensure_ascii=False))
            return
        except Unavailable as e:
            self.db.update_job(jid, status="failed", message=str(e))
            return
        except Exception as e:  # noqa: BLE001
            log.exception("resolving %s", link)
            self.db.update_job(jid, status="failed", message=f"Couldn't read the link: {e}"[:300])
            return
        pid = job["playlist_id"] if job["playlist_id"] and self.db.playlist(job["playlist_id"]) else None
        if not pid and list_name and job["new_playlist"]:
            pid = self.db.add_playlist(list_name, link.url)
        title = list_name or (f"{wanted[0].get('title')} – {wanted[0].get('artist')}".strip(" –") if wanted else "")
        added = 0
        for w in wanted:
            existing = self.db.find_existing(w)
            tid = existing["id"] if existing else self.db.add_track(w, link.url)
            if pid:
                self.db.append_to_playlist(pid, tid)
            if not existing:
                added += 1
                self.queue_track(tid)
        msg = f"{added} new song{'s' if added != 1 else ''}" + (f", {len(wanted) - added} already in the library"
                                                               if len(wanted) - added else "")
        if (note.get("total") or 0) > len(wanted):
            msg += f". Only {len(wanted)} of the list's {note['total']} could be read"
        self.db.update_job(jid, status="done", message=msg, title=title, total=len(wanted), playlist_id=pid)

    def choose(self, jid: str, pages: list[int]) -> None:
        """The episodes picked for a shared Bilibili video: add them."""
        self.db.update_job(jid, chosen=json.dumps(sorted(set(pages))), status="queued", message="Adding…")
        self.pool.submit(self._safe, self.run_job, jid)

    # ---- tracks: match, download, tag -------------------------------------------------------
    def _client(self, source: str):
        return {"netease": self.netease, "bilibili": self.bilibili}.get(source, self.youtube)

    # ---- clips: 30 s to compare versions by ear -------------------------------------------
    def listen(self, source: str, source_id: str) -> Path:
        """All of a song that isn't in the library (For You, Search), to listen to before adding it."""
        if source == "apple":
            source, source_id = self._playable_apple(source_id)
        if source not in ("netease", "youtube", "ytmusic"):
            raise Unavailable("only NetEase, YouTube and Apple Music songs can be played in full")
        return self.clip_of(source, source_id, 0.0, length=None)

    def _playable_apple(self, song_id: str) -> tuple[str, str]:
        """Apple's audio is protected: the same song on the other sources, as when it's added (a sure
        match first, else the best unsure one)."""
        if song_id not in self._apple_as:
            want, unsure = self.apple.details(song_id), []
            for source in self.order_for(want):
                if not self.enabled(source):
                    continue
                try:
                    c, score = self.find(source, want)
                    if not c or score < match.REVIEW:
                        continue
                    if source == "netease":
                        self.netease.stream(c["source_id"])     # raises when this account can't play it
                except Exception as e:  # noqa: BLE001 (the next source may have it)
                    log.info("Apple song %s on %s: %s", song_id, source, e)
                    continue
                if score >= match.AUTO_ACCEPT and match.same_length(want, c):
                    self._apple_as[song_id] = (source, c["source_id"])
                    break
                unsure.append((score, source, c["source_id"]))
            else:
                if not unsure:
                    raise Unavailable("Apple Music: this song wasn't found on NetEase or YouTube")
                self._apple_as[song_id] = max(unsure, key=lambda x: x[0])[1:]
        return self._apple_as[song_id]

    def listen_ready(self, source: str, source_id: str) -> bool:
        """Made already: plays at once."""
        return clips.cached(self.tmp_dir / "clips", f"{source}:{source_id}", 0.0, None) is not None

    def clip_of(self, source: str, source_id: str, start: float, country: str | None = None,
                length: float | None = clips.LENGTH) -> Path:
        """A clip from a source's own stream (a search result, or the song as it was shared)."""
        key = f"{source}:{source_id}"
        if made := clips.cached(self.tmp_dir / "clips", key, start, length):
            return made                       # before asking the source for its address (a second or more)
        headers, copy = None, None
        if source == "netease":
            url = self.netease.stream(source_id)
            copy = _audio_ext(url)
        elif source in ("youtube", "ytmusic"):
            url, headers = self.youtube.stream(source_id)
            copy = "m4a" if "mime=audio%2Fmp4" in url else None
        elif source == "apple":
            url, start = self.apple.preview(source_id, country), 0.0     # Apple's preview is a clip already
        else:
            raise Unavailable("nothing to play for this source")
        # a whole song keeps the source's own audio (no converting: seconds sooner); a clip is cut exactly
        try:
            return clips.make(self.tmp_dir / "clips", key, url, start, headers, length,
                              copy=copy if length is None else None)
        except RuntimeError as e:
            if source not in ("youtube", "ytmusic") or "403" not in str(e):
                raise
            # YouTube refuses some direct addresses: let yt-dlp fetch it the way YouTube wants
            log.info("YouTube refused the address for %s: downloading it with yt-dlp", source_id)
            got = self.youtube.fetch_audio(source_id, self.tmp_dir / "yt-audio")
            try:
                return clips.make(self.tmp_dir / "clips", key, str(got), start, None, length,
                                  copy="m4a" if length is None and got.suffix == ".m4a" else None)
            finally:
                got.unlink(missing_ok=True)

    def track_clip(self, tid: str, start: float | None) -> Path:
        """A clip of the downloaded file (what the library has now)."""
        row = self.db.track(tid)
        if not row or not row["original_path"] or not Path(row["original_path"]).is_file():
            raise Unavailable("this song has no file yet")
        start = clips.start_for(row["duration"]) if start is None else start
        return clips.make(self.tmp_dir / "clips", f"file:{tid}:{row['updated_at']}", row["original_path"], start)

    def original_clip(self, tid: str, start: float | None) -> Path:
        """A clip of the song as it was shared (its own source), to compare with the download."""
        row = self.db.track(tid)
        want = json.loads(row["wanted"] or "{}") if row else {}
        if not want.get("source_id") or want.get("source") not in ("netease", "youtube", "ytmusic", "apple"):
            raise Unavailable("this song wasn't shared from a source that can be played")
        start = clips.start_for(row["duration"] or want.get("duration")) if start is None else start
        return self.clip_of(want["source"], want["source_id"], start, country_of(row["origin_url"]))

    def order_for(self, want: dict) -> list[str]:
        """Where to look, in order. A song shared from a source the server can download from is
        taken from there first: the user picked that version (a remix, a live take, a re-upload),
        and other sources' copies are often a different one. The rest only if it can't be had."""
        order = self.source_order()
        src = want.get("source")
        if want.get("pin"):
            return [src]
        # a YouTube video is fetched as itself through YouTube Music first (the same video id, but
        # Premium's 256k stream), then as a plain video
        first = {"netease": ["netease"], "ytmusic": ["ytmusic", "youtube"],
                 "youtube": ["ytmusic", "youtube"], "bilibili": ["bilibili"]}.get(src, [])
        return first + [s for s in order if s not in first]

    def find(self, source: str, want: dict, named: dict | None = None) -> tuple[dict | None, float]:
        """The best candidate for `want` on `source`, and how sure we are. A song with other names
        (`aliases`: what other Apple stores call it) is searched under those too when its own name
        finds nothing sure; `named` gets the name that found it."""
        cand, score = self._find(source, want)
        for title, artist in want.get("aliases") or []:
            if score >= match.AUTO_ACCEPT and (cand is None or match.same_length(want, cand)):
                break
            alias = {**want, "title": title, "artist": artist}
            c, s = self._find(source, alias)
            if c and s > score + 0.02:
                cand, score = c, s
                if named is not None:
                    named.update(title=title, artist=artist)
        return cand, score

    def _find(self, source: str, want: dict) -> tuple[dict | None, float]:
        hint_src, hint_id = want.get("source"), want.get("source_id")
        if hint_id and hint_src == source:
            return (want if source != "ytmusic" else self.youtube.details(hint_id, "ytmusic")), 1.0
        if hint_id and hint_src in ("youtube", "ytmusic") and source in ("youtube", "ytmusic"):
            cand = self.youtube.details(hint_id, source)      # the same video, as a song or as itself
            return cand, 1.0
        query = want.get("query") or f"{want.get('title', '')} {want.get('artist', '').split(' / ')[0]}".strip()
        if not query:
            return None, 0.0
        found = self.netease.search(query) if source == "netease" else self.youtube.search(query, source)
        return match.best(want, found)

    def process_track(self, tid: str) -> None:
        try:
            self._process(tid)
            row = self.db.track(tid)
            if row and row["status"] in ("ready", "review") and row["lyrics"]:
                if not lyrics.is_synced(row["lyrics"]):
                    self.queue_align(tid)
                elif (row["source"] == "bilibili" or lyrics.is_live(row["title"])) \
                        and "[re:MusicHub aligned]" not in row["lyrics"]:
                    # a video or a live performance: the lyrics' times are the studio version's
                    self.queue_align(tid, retime=True)
        except Exception as e:  # noqa: BLE001 (never leave a song stuck at "downloading")
            log.exception("process_track(%s) failed", tid)
            self._fail(tid, f"{type(e).__name__}: {e}"[:500])
        finally:
            with self._lock:
                self._busy.discard(tid)

    def _fail(self, tid: str, error: str) -> None:
        """No (new) file. A song that has one already keeps it, to be checked: the phone drops failed songs."""
        row = self.db.track(tid)
        if row:
            has_file = row["original_path"] and Path(row["original_path"]).is_file()
            self.db.update_track(tid, status="review" if has_file else "failed", error=error)

    def _process(self, tid: str) -> None:
        row = self.db.track(tid)
        if not row:
            return
        want = json.loads(row["wanted"] or "{}")
        self.db.update_track(tid, status="matching", error=None)
        reasons, got, cand, score = [], None, None, 0.0
        tmp = self.tmp_dir / tid
        unsure: list[tuple[float, str, dict]] = []   # matches to check, tried only if no source is sure

        def fetch(source: str, c: dict) -> object:
            self.db.update_track(tid, status="downloading")
            return self._client(source).download(c, tmp)

        for source in self.order_for(want):
            if not self.enabled(source):
                continue
            try:
                named: dict = {}
                c, s = self.find(source, want, named)
                c = {**c, "_named": named} if c and named else c
                if c and s >= match.REVIEW and not match.same_length(want, c):
                    s = min(s, match.AUTO_ACCEPT - 0.01)      # another version (edit, remix, live)
                if not c or s < match.REVIEW:
                    reasons.append(f"{source}: no good match" + (f" (best {s:.2f})" if c else ""))
                    continue
                if s < match.AUTO_ACCEPT:
                    unsure.append((s, source, c))
                    reasons.append(f"{source}: unsure match ({s:.2f})")
                    continue
                got, cand, score = fetch(source, c), c, s
                break
            except Unavailable as e:
                reasons.append(str(e))
            except Exception as e:  # noqa: BLE001
                log.exception("track %s on %s", tid, source)
                reasons.append(f"{source}: {e}"[:200])
        for s, source, c in sorted(unsure, key=lambda x: -x[0]) if not got else []:
            try:
                got, cand, score = fetch(source, c), c, s
                break
            except Exception as e:  # noqa: BLE001
                reasons.append(f"{source}: {e}"[:200])
        if not got:
            self._fail(tid, "; ".join(reasons) or "no source is set up")
            return
        if cand.get("_named"):       # found under another store's name: that's the song's own name
            want = {**want, **cand.pop("_named")}
        meta = self._metadata(want, cand)
        info = files.probe(got.path)
        meta["duration"] = info["duration"] or meta.get("duration")
        cover = files.fetch(cand.get("artwork_url")) or files.fetch(want.get("artwork_url"))
        netease_id = cand["source_id"] if cand["source"] == "netease" else self._netease_twin(meta)
        text = lyrics.find(meta, netease_id, self.netease, self.youtube,
                           cand["source_id"] if cand["source"] in ("youtube", "ytmusic") else None)
        try:
            files.tag(got.path, meta, cover, text)
        except Exception:  # noqa: BLE001 (tags are nice to have)
            log.exception("tagging %s", got.path)
        if not self.db.track(tid):       # deleted while it was downloading
            got.path.unlink(missing_ok=True)
            return
        old = (row["original_path"], row["phone_path"])
        original = files.move_into_library(got.path, self.cfg.music_dir, meta, Path(old[0]) if old[0] else None)
        phone, phone_codec = files.phone_copy(original, info["codec"], self.cfg.phone_dir, tid, self.cfg.phone_bitrate)
        for p in old:
            if p and Path(p) not in (original, phone):
                Path(p).unlink(missing_ok=True)
        self.db.update_track(
            tid, title=meta["title"], artist=meta["artist"], album=meta.get("album") or "",
            album_artist=meta.get("album_artist") or "", track_no=meta.get("track_no"), year=meta.get("year"),
            duration=meta.get("duration"), source=cand["source"], source_id=cand["source_id"],
            codec=info["codec"], bitrate=info["bitrate"], sample_rate=info["sample_rate"],
            original_path=str(original), phone_path=str(phone), phone_size=phone.stat().st_size,
            phone_codec=phone_codec, artwork=files.save_artwork(self.cfg.art_dir, cover), lyrics=text,
            match_score=score, status="ready" if score >= match.AUTO_ACCEPT else "review", error=None)
        if not self.db.track(tid):       # deleted while it was being filed
            original.unlink(missing_ok=True)
            phone.unlink(missing_ok=True)
            return
        self.db.set_loudness(tid, None)
        self.queue_loudness(tid)
        log.info("ready: %s – %s from %s (%.2f)", meta["artist"], meta["title"], cand["source"], score)

    def _metadata(self, want: dict, cand: dict) -> dict:
        """A catalog link (Apple Music, NetEase) has the cleanest details, in the form the user saw
        when sharing; otherwise (YouTube videos, searches) the downloaded source's own details,
        filling gaps from the shared item."""
        primary, other = (want, cand) if want.get("source") in ("apple", "netease") else (cand, want)
        if want.get("query"):
            primary, other = cand, {}
        meta = {k: primary.get(k) or other.get(k) for k in ("title", "artist", "album", "track_no", "year", "duration")}
        meta.update(want.get("edited") or {})       # what the user typed stays
        meta["title"] = meta["title"] or "Untitled"
        meta["artist"] = meta["artist"] or "Unknown Artist"
        return meta

    def _netease_twin(self, meta: dict) -> str | None:
        """The same song on NetEase, for its lyrics (often the best for Chinese songs)."""
        if not self.netease.enabled:
            return None
        try:
            cand, sc = match.best(meta, self.netease.search(f"{meta['title']} {meta['artist'].split(' / ')[0]}", 5))
        except Unavailable:
            return None
        return cand["source_id"] if cand and sc >= match.AUTO_ACCEPT else None

    def song_lyrics(self, meta: dict) -> str | None:
        """Lyrics for a song that isn't in the library (played from For You or Search): from its
        NetEase page, or the same song on NetEase, then LRCLIB, then YouTube Music. Kept a day."""
        key = (meta.get("source"), meta.get("source_id"), meta.get("title"), meta.get("artist"))
        hit = self._song_lyrics.get(key)
        if hit and time.time() - hit[0] < 86400:
            return hit[1]
        src, sid = meta.get("source"), meta.get("source_id")
        netease_id = sid if src == "netease" and sid else self._netease_twin(meta)
        video = sid if src in ("youtube", "ytmusic") else None
        text = lyrics.find(meta, netease_id, self.netease, self.youtube, video)
        self._song_lyrics[key] = (time.time(), text)
        return text

    def find_lyrics(self, tid: str) -> str | None:
        """Look for (better) lyrics again; keep and return them. Synced ones replace plain ones."""
        row = self.db.track(tid)
        if not row:
            return None
        meta = dict(row)
        netease_id = row["source_id"] if row["source"] == "netease" else self._netease_twin(meta)
        video = row["source_id"] if row["source"] in ("youtube", "ytmusic") else None
        text = lyrics.find(meta, netease_id, self.netease, self.youtube, video)
        old = row["lyrics"]
        if text and (not old or (lyrics.is_synced(text) and not lyrics.is_synced(old))):
            self.db.update_track(tid, lyrics=text)
            try:
                self.retag(tid)
            except Exception:  # noqa: BLE001
                log.exception("retag after lyrics %s", tid)
            old = text
        if old and not lyrics.is_synced(old):
            self.queue_align(tid)          # still no times anywhere: time them from the song
        return old

    # ---- edits ------------------------------------------------------------------------------
    def replace(self, tid: str, source: str, source_id: str) -> None:
        """Download a different version, chosen in the app (pinned to that source)."""
        cand = self.netease.details(source_id) if source == "netease" else self.youtube.details(source_id, source)
        cand["pin"] = True
        row = self.db.track(tid)
        cand["edited"] = json.loads(row["wanted"] or "{}").get("edited") if row else None
        self.db.update_track(tid, wanted=json.dumps(cand, ensure_ascii=False), status="queued", error=None)
        self.queue_track(tid)

    def edit(self, tid: str, fields: dict) -> None:
        """New title, artist or album; what changed is kept in `wanted` too, for the next download."""
        row = self.db.track(tid)
        want = json.loads(row["wanted"] or "{}")
        want["edited"] = {**(want.get("edited") or {}), **{k: v for k, v in fields.items() if v != row[k]}}
        self.db.update_track(tid, **fields, wanted=json.dumps(want, ensure_ascii=False))
        self.pool.submit(self._safe, self.retag, tid)

    def retry(self, tid: str) -> None:
        self.db.update_track(tid, status="queued", error=None)
        self.queue_track(tid)

    def retag(self, tid: str) -> None:
        row = self.db.track(tid)
        if not row or not row["original_path"] or not Path(row["original_path"]).is_file():
            return
        cover = (self.cfg.art_dir / row["artwork"]).read_bytes() if row["artwork"] and (self.cfg.art_dir / row["artwork"]).is_file() else None
        files.tag(Path(row["original_path"]), dict(row), cover, row["lyrics"])

    def delete(self, tid: str, delete_files: bool) -> None:
        self.db.delete_track(tid)
        # read after deleting: a download finishing right now has either filed its paths here or sees the deletion
        row = self.db.one("SELECT phone_path, original_path FROM tracks WHERE id = ?", (tid,))
        if delete_files and row:
            for p in (row["phone_path"], row["original_path"]):
                if p:
                    Path(p).unlink(missing_ok=True)

    def search(self, query: str, limit: int = 6, apple: bool = False) -> dict[str, list[dict]]:
        """Every source at once. `apple`: Apple Music's catalog too (to find songs; their audio is
        then fetched from the other sources, as for a shared Apple link)."""
        out: dict[str, list[dict]] = {}

        def one(source: str) -> None:
            try:
                out[source] = (self.netease.search(query, limit) if source == "netease"
                               else self.apple.search(query, limit) if source == "apple"
                               else self.youtube.search(query, source, limit))
            except Exception as e:  # noqa: BLE001
                log.warning("search %s: %s", source, e)
                out[source] = []
        sources = [s for s in self.source_order() if self.enabled(s)] + (["apple"] if apple else [])
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(one, sources))
        return out

    def in_library(self, song: dict) -> str | None:
        """The library's track for a search result, if it has it already."""
        row = self.db.find_existing(song)
        return row["id"] if row else None

    def add(self, source: str, source_id: str, playlist_id: str | None = None) -> str:
        """Add a song found by search or For You. NetEase and YouTube results are taken as they are
        (pinned to that source); an Apple Music result is found on the other sources, as a shared
        Apple link is."""
        if source == "apple":
            cand = self.apple.details(source_id)
        else:
            cand = self.netease.details(source_id) if source == "netease" else self.youtube.details(source_id, source)
            cand["pin"] = True
        existing = self.db.find_existing(cand)
        tid = existing["id"] if existing else self.db.add_track(cand, None)
        if playlist_id and self.db.playlist(playlist_id):
            self.db.append_to_playlist(playlist_id, tid)
        if not existing:
            self.queue_track(tid)
        return tid

    def candidates(self, tid: str) -> dict[str, list[dict]]:
        """Other versions to offer in Check Song: searched under the song's name as it was shared,
        and under its other names, best matches first."""
        row = self.db.track(tid)
        want = json.loads(row["wanted"] or "{}") if row else {}
        names = [(want.get("title") or row["title"], want.get("artist") or row["artist"])]
        names += [tuple(a) for a in want.get("aliases") or []][:2]
        if (row["title"], row["artist"]) not in names:
            names.append((row["title"], row["artist"]))
        out: dict[str, list[dict]] = {}
        seen: set[tuple[str, str]] = set()
        for title, artist in names:
            for source, found in self.search(f"{title} {(artist or '').split(' / ')[0]}".strip()).items():
                for c in found:
                    key = (source, c.get("source_id"))
                    if key not in seen:
                        seen.add(key)
                        c["_score"] = max(match.score({**want, "title": title, "artist": artist}, c), 0)
                        out.setdefault(source, []).append(c)
        for source in out:
            out[source] = sorted(out[source], key=lambda c: -c.pop("_score"))[:8]
        return out

    def disk_cleanup(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)


def _audio_ext(url: str) -> str | None:
    """"mp3" or "m4a" when the address says the file is one (kept as it is), else None (converted)."""
    from urllib.parse import urlparse
    ext = Path(urlparse(url).path).suffix.lower().lstrip(".")
    return ext if ext in ("mp3", "m4a") else None


class ChooseEpisode(Exception):
    """A Bilibili video with several episodes: which one is the song is the user's to say."""

    def __init__(self, video: dict, linked: int | None):
        super().__init__(video["title"])
        self.video, self.linked = video, linked
