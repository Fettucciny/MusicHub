"""HTTP API for the iPhone app. Every /v1 route needs `Authorization: Bearer <MUSICHUB_TOKEN>`."""
from __future__ import annotations

import hmac
import json
import logging
import re
from pathlib import Path

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

from . import clips, config, videos
from .db import Database, track_json
from .discover import Discover
from .hub import Hub
from .sources import Unavailable

MEDIA_TYPES = {"m4a": "audio/mp4", "mp3": "audio/mpeg", "flac": "audio/flac", "opus": "audio/ogg",
               "ogg": "audio/ogg", "webm": "audio/webm"}


class ShareIn(BaseModel):
    url: str | None = None
    text: str | None = None
    playlist_id: str | None = None
    new_playlist: bool | None = None     # a shared playlist/album becomes a playlist (default yes)


class ChooseIn(BaseModel):
    pages: list[int]


class PlayIn(BaseModel):
    kind: str                            # "play": listened 15 s or more; "skip": skipped before that
    at: float | None = None
    heard: float | None = None           # seconds listened
    track_id: str | None = None          # a library song
    source: str | None = None
    source_id: str | None = None
    title: str = ""
    artist: str = ""


class PlaysIn(BaseModel):
    plays: list[PlayIn]


class AddIn(BaseModel):
    source: str
    source_id: str
    playlist_id: str | None = None


class TrackEdit(BaseModel):
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    accept: bool | None = None           # "this match is right": review -> ready


class PlaylistIn(BaseModel):
    name: str | None = None
    track_ids: list[str] | None = None
    before: list[str] | None = None      # the list the app changed: songs added since are kept


class SettingsIn(BaseModel):
    source_order: list[str] | None = None


def create_app(cfg: config.Config | None = None, hub: Hub | None = None) -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = cfg or config.load()
    if not cfg.token or len(cfg.token) < 16:
        raise SystemExit("MUSICHUB_TOKEN must be set (at least 16 characters)")
    db = hub.db if hub else Database(cfg.db_path)
    hub = hub or Hub(cfg, db)
    app = FastAPI(title="MusicHub", version=cfg.version, docs_url=None, redoc_url=None)
    app.state.hub = hub
    discover_ = Discover(hub)
    if getattr(hub, "start_workers", False):      # the real server, not a test's
        discover_.warm()

    def auth(request: Request) -> None:
        given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(given.encode(), cfg.token.encode()):
            raise HTTPException(401, "wrong or missing token")

    def track_or_404(tid: str):
        row = db.track(tid)
        if not row:
            raise HTTPException(404, "no such song")
        return row

    @app.get("/health")
    def health():
        return {"ok": True, "version": cfg.version}

    v1 = Depends(auth)

    # ---- sharing ------------------------------------------------------------------------
    @app.post("/v1/share", dependencies=[v1])
    def share(body: ShareIn):
        if not (body.url or body.text):
            raise HTTPException(400, "send a url or text")
        jid = hub.share(body.url, body.text, body.playlist_id, body.new_playlist)
        return job_json(db.job(jid))

    @app.post("/v1/add", dependencies=[v1])
    def add(body: AddIn):
        """Add a search or For You result (NetEase and YouTube as they are; Apple found elsewhere)."""
        try:
            tid = hub.add(body.source, body.source_id, body.playlist_id)
        except Unavailable as e:
            raise HTTPException(404, str(e))
        return track_json(db.track(tid))

    @app.get("/v1/jobs", dependencies=[v1])
    def jobs(limit: int = 30):
        return [job_json(j) for j in db.q("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))]

    @app.post("/v1/jobs/{jid}/choose", dependencies=[v1])
    def choose(jid: str, body: ChooseIn):
        """A shared Bilibili video with several episodes: the ones to add."""
        row = db.job(jid)
        if not row:
            raise HTTPException(404, "no such job")
        if row["status"] != "choose":
            raise HTTPException(409, "this share isn't waiting for a choice")
        if not body.pages:
            raise HTTPException(400, "pick at least one episode")
        hub.choose(jid, body.pages)
        return job_json(db.job(jid))

    @app.get("/v1/jobs/{jid}", dependencies=[v1])
    def job(jid: str):
        row = db.job(jid)
        if not row:
            raise HTTPException(404, "no such job")
        return job_json(row)

    @app.get("/v1/search", dependencies=[v1])
    def search(q: str = Query(min_length=1, max_length=200), apple: bool = False):
        """Each source's results; each result says if the library has it (`library_id`)."""
        found = hub.search(q, apple=apple)
        for songs in found.values():
            for s in songs:
                s["library_id"] = hub.in_library(s)
        return found

    @app.get("/v1/discover", dependencies=[v1])
    def discover(refresh: bool = False):
        """For You: sections of songs to discover (see discover.py)."""
        return discover_.with_ready(discover_.sections(refresh))

    @app.post("/v1/plays", dependencies=[v1])
    def plays(body: PlaysIn):
        """The app's listening: songs played and songs skipped within 15 s (For You uses them)."""
        added = db.add_plays([p.model_dump() for p in body.plays])
        return {"added": added}

    # ---- library ------------------------------------------------------------------------
    @app.get("/v1/library", dependencies=[v1])
    def library(since: int = 0):
        return db.changes(since)

    @app.get("/v1/tracks/{tid}/audio", dependencies=[v1])
    def audio(tid: str):
        row = track_or_404(tid)
        path = Path(row["phone_path"] or "")
        if not path.is_file():
            raise HTTPException(409, "not downloaded yet")
        ext = path.suffix.lstrip(".").lower()
        return FileResponse(path, media_type=MEDIA_TYPES.get(ext, "application/octet-stream"),
                            filename=f"{tid}.{ext}")

    @app.get("/v1/artwork/{name}", dependencies=[v1])
    def artwork(name: str):
        path = cfg.art_dir / Path(name).name
        if not path.is_file():
            raise HTTPException(404, "no such picture")
        return FileResponse(path, headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @app.get("/v1/tracks/{tid}/lyrics", dependencies=[v1], response_class=PlainTextResponse)
    def track_lyrics(tid: str):
        return track_or_404(tid)["lyrics"] or ""

    @app.patch("/v1/tracks/{tid}", dependencies=[v1])
    def edit_track(tid: str, body: TrackEdit):
        track_or_404(tid)
        fields = {k: v.strip() for k, v in body.model_dump().items() if k != "accept" and isinstance(v, str)}
        if body.accept:
            db.update_track(tid, status="ready", error=None)
        if fields:
            hub.edit(tid, fields)
        return track_json(db.track(tid))

    @app.post("/v1/tracks/{tid}/retry", dependencies=[v1])
    def retry(tid: str):
        track_or_404(tid)
        hub.retry(tid)
        return track_json(db.track(tid))

    @app.post("/v1/tracks/{tid}/replace", dependencies=[v1])
    def replace(tid: str, body: AddIn):
        track_or_404(tid)
        try:
            hub.replace(tid, body.source, body.source_id)
        except Unavailable as e:
            raise HTTPException(404, str(e))
        return track_json(db.track(tid))

    @app.get("/v1/tracks/{tid}/candidates", dependencies=[v1])
    def candidates(tid: str):
        track_or_404(tid)
        return hub.candidates(tid)

    def clip_response(make) -> FileResponse:
        try:
            path = make()
        except Unavailable as e:
            raise HTTPException(404, str(e))
        except RuntimeError as e:
            raise HTTPException(502, str(e))
        return FileResponse(path, media_type=clips.MEDIA_TYPES.get(path.suffix, "audio/mp4"))

    @app.post("/v1/tracks/{tid}/lyrics/search", dependencies=[v1])
    def search_lyrics(tid: str):
        """Look for lyrics again (synced ones replace plain ones); returns what the song has now."""
        track_or_404(tid)
        return PlainTextResponse(hub.find_lyrics(tid) or "", media_type="text/plain; charset=utf-8")

    @app.get("/v1/tracks/{tid}/clip", dependencies=[v1])
    def track_clip(tid: str, start: float | None = None):
        """30 s of the downloaded file (from `start`, default about 45 s in)."""
        track_or_404(tid)
        return clip_response(lambda: hub.track_clip(tid, start))

    @app.get("/v1/tracks/{tid}/clip/original", dependencies=[v1])
    def original_clip(tid: str, start: float | None = None):
        """30 s of the song as it was shared, from its own source (Apple: its preview)."""
        track_or_404(tid)
        return clip_response(lambda: hub.original_clip(tid, start))

    @app.get("/v1/clip/{source}/{source_id}", dependencies=[v1])
    def source_clip(source: str, source_id: str, start: float = 45.0):
        """30 s of a search result (from /v1/tracks/{id}/candidates)."""
        return clip_response(lambda: hub.clip_of(source, source_id, start))

    @app.post("/v1/tracks/{tid}/lyrics/align", dependencies=[v1])
    def align_lyrics(tid: str, retime: bool = False):
        """Time the song's plain lyrics from the song itself (align.py), in the background: the
        track's lyrics change when it's done (a minute or two). `retime`: timed lyrics that don't
        fit this recording are timed again."""
        row = track_or_404(tid)
        if not row["lyrics"]:
            raise HTTPException(404, "this song has no lyrics to time")
        return {"queued": hub.queue_align(tid, retime=retime)}

    @app.get("/v1/listen/{source}/{source_id}", dependencies=[v1])
    def listen(source: str, source_id: str):
        """A whole song that isn't in the library (an Apple Music one is played from another
        source), as AAC, to play from For You or Search before adding it. Made on the first request (a few seconds), then kept a day."""
        return clip_response(lambda: hub.listen(source, source_id))

    @app.get("/v1/listen/{source}/{source_id}/loudness", dependencies=[v1])
    def listen_loudness(source: str, source_id: str):
        """How loud the song is (LUFS), once /v1/listen has made it; 404 until then."""
        value = hub.stream_loudness(source, source_id)
        if value is None:
            raise HTTPException(404, "not made yet")
        return {"loudness": value}

    def song_for(track_id, source, source_id, title, artist, duration) -> dict:
        if track_id:
            return dict(track_or_404(track_id))
        if not title:
            raise HTTPException(400, "give track_id, or title and artist")
        return {"source": source, "source_id": source_id, "title": title, "artist": artist or "", "duration": duration}

    @app.get("/v1/similar", dependencies=[v1])
    def similar(track_id: str | None = None, source: str | None = None, source_id: str | None = None,
                title: str = "", artist: str = "", duration: float | None = None):
        """Songs like this one, for the player (see Discover.similar)."""
        try:
            return discover_.similar(song_for(track_id, source, source_id, title, artist, duration))
        except (LookupError, Unavailable) as e:
            raise HTTPException(404, str(e))

    @app.get("/v1/lyrics", dependencies=[v1], response_class=PlainTextResponse)
    def song_lyrics(source: str | None = None, source_id: str | None = None, title: str = "",
                    artist: str = "", album: str = "", duration: float | None = None):
        """Lyrics for a song played without adding it ("" when none are found)."""
        if not title:
            raise HTTPException(400, "give title and artist")
        meta = {"source": source, "source_id": source_id, "title": title, "artist": artist,
                "album": album, "duration": duration}
        return PlainTextResponse(hub.song_lyrics(meta) or "", media_type="text/plain; charset=utf-8")

    @app.get("/v1/music_video", dependencies=[v1])
    def music_video(track_id: str | None = None, title: str = "", artist: str = "", duration: float | None = None):
        """The song's video on YouTube (the official one when there is one); 404 when none is found."""
        song = song_for(track_id, None, None, title, artist, duration)
        found = videos.find(hub.youtube, song["title"], song.get("artist") or "", song.get("duration"))
        if not found:
            raise HTTPException(404, "no video found")
        return found

    @app.get("/v1/video/{video_id}", dependencies=[v1])
    def video(video_id: str):
        """A YouTube video as MP4 (up to 720p), downloaded on the first request, then kept a week."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
            raise HTTPException(400, "not a YouTube video id")
        try:
            path = videos.file(hub.youtube, video_id, hub.tmp_dir / "videos")
        except Unavailable as e:
            raise HTTPException(404, str(e))
        return FileResponse(path, media_type="video/mp4")

    @app.delete("/v1/tracks/{tid}", dependencies=[v1])
    def delete_track(tid: str, delete_files: bool = True):
        track_or_404(tid)
        hub.delete(tid, delete_files)
        return {"ok": True}

    # ---- playlists ----------------------------------------------------------------------
    @app.post("/v1/playlists", dependencies=[v1])
    def new_playlist(body: PlaylistIn):
        pid = db.add_playlist((body.name or "New Playlist").strip()[:200])
        if body.track_ids:
            db.set_playlist_tracks(pid, [t for t in body.track_ids if db.track(t)])
        return {"id": pid}

    @app.get("/v1/playlists", dependencies=[v1])
    def playlists():
        return [{"id": p["id"], "name": p["name"], "count": len(db.playlist_track_ids(p["id"]))}
                for p in db.q("SELECT * FROM playlists WHERE deleted = 0 ORDER BY name COLLATE NOCASE")]

    @app.patch("/v1/playlists/{pid}", dependencies=[v1])
    def edit_playlist(pid: str, body: PlaylistIn):
        if not db.playlist(pid):
            raise HTTPException(404, "no such playlist")
        if body.name is not None:
            db.touch_playlist(pid, name=body.name.strip()[:200] or "Playlist")
        if body.track_ids is not None:
            db.set_playlist_tracks(pid, [t for t in body.track_ids if db.track(t)], body.before)
        return {"ok": True}

    @app.delete("/v1/playlists/{pid}", dependencies=[v1])
    def delete_playlist(pid: str):
        if not db.playlist(pid):
            raise HTTPException(404, "no such playlist")
        db.delete_playlist(pid)
        return {"ok": True}

    # ---- accounts and settings ----------------------------------------------------------
    @app.get("/v1/status", dependencies=[v1])
    def status():
        counts = {r[0]: r[1] for r in db.q("SELECT status, COUNT(*) FROM tracks WHERE deleted = 0 GROUP BY status")}
        return {"version": cfg.version, "source_order": hub.source_order(), "tracks": counts,
                "netease": hub.netease.account(),
                "youtube": {"cookies": cfg.youtube_cookies.is_file(), "pot_provider": bool(cfg.pot_provider)}}

    @app.put("/v1/settings", dependencies=[v1])
    def settings(body: SettingsIn):
        if body.source_order is not None:
            order = [s for s in body.source_order if s in config.SOURCES]
            if not order:
                raise HTTPException(400, "pick at least one of " + ", ".join(config.SOURCES))
            db.set_setting("source_order", order)
        return {"source_order": hub.source_order()}

    @app.post("/v1/netease/qr", dependencies=[v1])
    def netease_qr():
        try:
            return hub.netease.qr_start()
        except Unavailable as e:
            raise HTTPException(503, str(e))

    @app.get("/v1/netease/qr/{key}", dependencies=[v1])
    def netease_qr_check(key: str):
        try:
            return hub.netease.qr_check(key)
        except Unavailable as e:
            raise HTTPException(503, str(e))

    @app.put("/v1/youtube/cookies", dependencies=[v1])
    def youtube_cookies(text: str = Body(media_type="text/plain")):
        if "# Netscape HTTP Cookie File" not in text[:200] and "\t" not in text:
            raise HTTPException(400, "send a cookies.txt file (Netscape format)")
        cfg.youtube_cookies.parent.mkdir(parents=True, exist_ok=True)
        cfg.youtube_cookies.write_text(text)
        cfg.youtube_cookies.chmod(0o600)
        return {"ok": True}

    return app


def job_json(row) -> dict:
    out = {k: row[k] for k in ("id", "url", "text", "playlist_id", "status", "message", "title", "total",
                               "created_at", "updated_at")}
    # a Bilibili video's episodes, while the user picks: {pages: [{page, part, duration}], linked, artwork_url}
    out["choices"] = json.loads(row["choices"]) if row["status"] == "choose" and row["choices"] else None
    return out
