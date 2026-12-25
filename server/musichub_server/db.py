"""SQLite storage. Every change to a track or playlist takes the next revision number, so the app
syncs with GET /v1/library?since=<rev> and receives only what changed (deletions as tombstones)."""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tracks (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL DEFAULT '', artist TEXT NOT NULL DEFAULT '', album TEXT NOT NULL DEFAULT '',
  album_artist TEXT NOT NULL DEFAULT '', track_no INTEGER, year INTEGER, duration REAL,
  isrc TEXT, source TEXT, source_id TEXT, codec TEXT, bitrate INTEGER, sample_rate INTEGER,
  original_path TEXT, phone_path TEXT, phone_size INTEGER, phone_codec TEXT, artwork TEXT,
  lyrics TEXT, status TEXT NOT NULL DEFAULT 'queued', error TEXT, match_score REAL,
  origin_url TEXT, origin_source TEXT, origin_id TEXT, wanted TEXT,
  added_at REAL NOT NULL, updated_at REAL NOT NULL, rev INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS tracks_rev ON tracks(rev);
CREATE INDEX IF NOT EXISTS tracks_source ON tracks(source, source_id);
CREATE INDEX IF NOT EXISTS tracks_origin ON tracks(origin_source, origin_id);
CREATE TABLE IF NOT EXISTS playlists (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, origin_url TEXT,
  created_at REAL NOT NULL, updated_at REAL NOT NULL, rev INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS playlist_tracks (
  playlist_id TEXT NOT NULL, track_id TEXT NOT NULL, position INTEGER NOT NULL,
  PRIMARY KEY (playlist_id, track_id)
);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, url TEXT, text TEXT, playlist_id TEXT, new_playlist INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL, message TEXT, title TEXT, total INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS plays (
  at REAL NOT NULL, kind TEXT NOT NULL, heard REAL, track_id TEXT, source TEXT, source_id TEXT,
  title TEXT NOT NULL DEFAULT '', artist TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS plays_track ON plays(track_id);
"""

TRACK_FIELDS = ("id", "title", "artist", "album", "album_artist", "track_no", "year", "duration", "isrc",
                "source", "source_id", "codec", "bitrate", "sample_rate", "phone_size", "phone_codec",
                "artwork", "status", "error", "match_score", "origin_url", "added_at", "updated_at", "loudness")


def new_id() -> str:
    return secrets.token_hex(8)


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)
            self._conn.execute("INSERT OR IGNORE INTO meta VALUES ('rev', '0')")
            # added later: a Bilibili video's episodes to choose from, and the ones chosen (JSON)
            have = {r[1] for r in self._conn.execute("PRAGMA table_info(jobs)")}
            for col in ("choices", "chosen"):
                if col not in have:
                    self._conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
            # added later: the song's loudness in LUFS (loudness.py), for playing songs at one level
            if "loudness" not in {r[1] for r in self._conn.execute("PRAGMA table_info(tracks)")}:
                self._conn.execute("ALTER TABLE tracks ADD COLUMN loudness REAL")

    # ---- plumbing -------------------------------------------------------------------------
    def q(self, sql: str, args: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, tuple(args)).fetchall()

    def one(self, sql: str, args: Iterable[Any] = ()) -> sqlite3.Row | None:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def x(self, sql: str, args: Iterable[Any] = ()) -> None:
        with self._lock:
            self._conn.execute(sql, tuple(args))

    def next_rev(self) -> int:
        with self._lock:
            self._conn.execute("UPDATE meta SET value = CAST(value AS INTEGER) + 1 WHERE key = 'rev'")
            return int(self._conn.execute("SELECT value FROM meta WHERE key = 'rev'").fetchone()[0])

    def rev(self) -> int:
        return int(self.one("SELECT value FROM meta WHERE key = 'rev'")[0])

    def setting(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT value FROM meta WHERE key = ?", (f"setting.{key}",))
        return json.loads(row[0]) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        self.x("INSERT OR REPLACE INTO meta VALUES (?, ?)", (f"setting.{key}", json.dumps(value)))

    # ---- listening ------------------------------------------------------------------------
    def add_plays(self, events: list[dict]) -> int:
        """What the app heard: kind "play" (listened 15 s or more) or "skip" (skipped before)."""
        rows = [(float(e.get("at") or time.time()), e["kind"], e.get("heard"), e.get("track_id"), e.get("source"),
                 e.get("source_id"), e.get("title") or "", e.get("artist") or "")
                for e in events if e.get("kind") in ("play", "skip")]
        with self._lock:
            self._conn.executemany("INSERT INTO plays VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
        return len(rows)

    def play_counts(self) -> list[sqlite3.Row]:
        """Per song (a library track, else a source item): plays, skips, and how it's named."""
        return self.q("""SELECT track_id, source, source_id, MAX(title) AS title, MAX(artist) AS artist,
                         SUM(kind = 'play') AS plays, SUM(kind = 'skip') AS skips, MAX(at) AS last
                         FROM plays GROUP BY COALESCE(track_id, source || ':' || source_id)""")

    # ---- tracks ---------------------------------------------------------------------------
    def add_track(self, wanted: dict, origin_url: str | None) -> str:
        now = time.time()
        tid = new_id()
        with self._lock:
            self.x("""INSERT INTO tracks (id, title, artist, album, duration, isrc, origin_url, origin_source,
                      origin_id, wanted, status, added_at, updated_at, rev)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?)""",
                   (tid, wanted.get("title", ""), wanted.get("artist", ""), wanted.get("album", ""),
                    wanted.get("duration"), wanted.get("isrc"), origin_url, wanted.get("source"),
                    wanted.get("source_id"), json.dumps(wanted, ensure_ascii=False), now, now, self.next_rev()))
        return tid

    def find_existing(self, wanted: dict) -> sqlite3.Row | None:
        """A live track already made from the same link or the same source item."""
        src, sid = wanted.get("source"), wanted.get("source_id")
        if not src or not sid:
            return None
        return self.one("""SELECT * FROM tracks WHERE deleted = 0 AND status != 'failed'
                           AND ((origin_source = ? AND origin_id = ?) OR (source = ? AND source_id = ?))""",
                        (src, sid, src, sid))

    def update_track(self, tid: str, **fields: Any) -> None:
        if not fields:
            return
        with self._lock:
            fields["updated_at"] = time.time()
            fields["rev"] = self.next_rev()
            cols = ", ".join(f"{k} = ?" for k in fields)
            self.x(f"UPDATE tracks SET {cols} WHERE id = ?", (*fields.values(), tid))

    def set_loudness(self, tid: str, value: float | None) -> None:
        """Keep the song's loudness. It reaches the phone with the next sync (a new rev), but
        updated_at stays: nothing about the file or the lyrics changed."""
        with self._lock:
            self.x("UPDATE tracks SET loudness = ?, rev = ? WHERE id = ?", (value, self.next_rev(), tid))

    def track(self, tid: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM tracks WHERE id = ? AND deleted = 0", (tid,))

    def delete_track(self, tid: str) -> None:
        with self._lock:
            self.update_track(tid, deleted=1)
            for row in self.q("SELECT playlist_id FROM playlist_tracks WHERE track_id = ?", (tid,)):
                self.x("DELETE FROM playlist_tracks WHERE playlist_id = ? AND track_id = ?", (row[0], tid))
                self.touch_playlist(row[0])

    def pending_tracks(self) -> list[str]:
        return [r[0] for r in self.q("SELECT id FROM tracks WHERE deleted = 0 AND status IN "
                                     "('queued', 'matching', 'downloading') ORDER BY added_at")]

    # ---- playlists ------------------------------------------------------------------------
    def add_playlist(self, name: str, origin_url: str | None = None) -> str:
        now = time.time()
        pid = new_id()
        with self._lock:
            self.x("INSERT INTO playlists VALUES (?, ?, ?, ?, ?, ?, 0)", (pid, name, origin_url, now, now, self.next_rev()))
        return pid

    def playlist(self, pid: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM playlists WHERE id = ? AND deleted = 0", (pid,))

    def touch_playlist(self, pid: str, **fields: Any) -> None:
        with self._lock:
            fields["updated_at"] = time.time()
            fields["rev"] = self.next_rev()
            cols = ", ".join(f"{k} = ?" for k in fields)
            self.x(f"UPDATE playlists SET {cols} WHERE id = ?", (*fields.values(), pid))

    def playlist_track_ids(self, pid: str) -> list[str]:
        return [r[0] for r in self.q("SELECT track_id FROM playlist_tracks WHERE playlist_id = ? ORDER BY position", (pid,))]

    def append_to_playlist(self, pid: str, tid: str) -> None:
        with self._lock:
            if self.one("SELECT 1 FROM playlist_tracks WHERE playlist_id = ? AND track_id = ?", (pid, tid)):
                return
            pos = self.one("SELECT COALESCE(MAX(position), -1) + 1 FROM playlist_tracks WHERE playlist_id = ?", (pid,))[0]
            self.x("INSERT INTO playlist_tracks VALUES (?, ?, ?)", (pid, tid, pos))
            self.touch_playlist(pid)

    def set_playlist_tracks(self, pid: str, track_ids: list[str], before: list[str] | None = None) -> None:
        """`before`: the list the app changed. Songs added here since then are kept, at the end."""
        with self._lock:
            if before is not None:
                track_ids = track_ids + [t for t in self.playlist_track_ids(pid) if t not in before]
            self.x("DELETE FROM playlist_tracks WHERE playlist_id = ?", (pid,))
            seen: set[str] = set()
            for pos, tid in enumerate(t for t in track_ids if not (t in seen or seen.add(t))):
                self.x("INSERT INTO playlist_tracks VALUES (?, ?, ?)", (pid, tid, pos))
            self.touch_playlist(pid)

    def delete_playlist(self, pid: str) -> None:
        with self._lock:
            self.x("DELETE FROM playlist_tracks WHERE playlist_id = ?", (pid,))
            self.touch_playlist(pid, deleted=1)

    # ---- jobs -----------------------------------------------------------------------------
    def add_job(self, url: str | None, text: str | None, playlist_id: str | None, new_playlist: bool) -> str:
        now = time.time()
        jid = new_id()
        self.x("INSERT INTO jobs (id, url, text, playlist_id, new_playlist, status, created_at, updated_at) "
               "VALUES (?, ?, ?, ?, ?, 'queued', ?, ?)", (jid, url, text, playlist_id, int(new_playlist), now, now))
        return jid

    def update_job(self, jid: str, **fields: Any) -> None:
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.x(f"UPDATE jobs SET {cols} WHERE id = ?", (*fields.values(), jid))

    def job(self, jid: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM jobs WHERE id = ?", (jid,))

    # ---- sync -----------------------------------------------------------------------------
    def changes(self, since: int) -> dict:
        with self._lock:        # a change made between these reads would be counted in rev but never sent
            tracks = self.q("SELECT * FROM tracks WHERE rev > ? ORDER BY rev", (since,))
            playlists = self.q("SELECT * FROM playlists WHERE rev > ? ORDER BY rev", (since,))
            return {
                "rev": self.rev(),
                "tracks": [track_json(t) for t in tracks if not t["deleted"]],
                "deleted_tracks": [t["id"] for t in tracks if t["deleted"]],
                "playlists": [{"id": p["id"], "name": p["name"], "origin_url": p["origin_url"],
                               "created_at": p["created_at"], "track_ids": self.playlist_track_ids(p["id"])}
                              for p in playlists if not p["deleted"]],
                "deleted_playlists": [p["id"] for p in playlists if p["deleted"]],
            }


def track_json(row: sqlite3.Row) -> dict:
    out = {k: row[k] for k in TRACK_FIELDS}
    out["has_lyrics"] = bool(row["lyrics"])
    try:
        want = json.loads(row["wanted"] or "{}")
    except (ValueError, IndexError):
        want = {}
    # the source the song was shared from, when it can be played as a clip (the app's Check Song)
    out["origin_source"] = want.get("source") if want.get("source_id") and want.get("source") in (
        "netease", "youtube", "ytmusic", "apple") else None
    return out
