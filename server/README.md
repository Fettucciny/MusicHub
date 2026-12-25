# MusicHub server

FastAPI + SQLite, one container. Every `/v1` route needs `Authorization: Bearer <MUSICHUB_TOKEN>`.

## How a share becomes a song

1. `POST /v1/share {url | text, playlist_id?, new_playlist?}` makes a **job**. The worker reads the
   link (`links.py`): NetEase song/playlist/album (and 163cn.tv short links), YouTube or YouTube
   Music video/playlist, Apple Music song/album, or free text (a search). A playlist or album
   becomes a playlist unless `new_playlist` is false.
2. Each song becomes a **track** (`queued`). Songs already in the library (same source item) are
   reused, not downloaded again.
3. The track is matched against the sources in the user's order (`netease, ytmusic, youtube` by
   default; `PUT /v1/settings`). The shared item itself counts as a perfect match on its own
   source; elsewhere search results are scored on title, artists and length (`match.py`): ≥ 0.78
   is accepted, 0.6–0.78 is downloaded but marked `review`, below that the next source is tried.
   A source that can't supply the song (VIP-only, preview, region, removed) also passes to the next.
4. Downloaded → tagged (title, artists, album, track, year, cover, lyrics) → moved to
   `/music/Artist/Album/NN Title.ext` → a phone copy is made in `/data/phone` (AAC at
   `MUSICHUB_PHONE_BITRATE`) unless the original is already AAC/MP3/ALAC → `ready`/`review`.
   Lyrics: NetEase's (also looked up for songs from YouTube), else LRCLIB.

## API

| Route | |
|---|---|
| `GET /health` | no token |
| `POST /v1/share` | `{url?, text?, playlist_id?, new_playlist?}` → job |
| `GET /v1/jobs`, `GET /v1/jobs/{id}` | recent shares and their outcome |
| `GET /v1/search?q=` | `{netease: [candidate], ytmusic: [...], youtube: [...]}` |
| `POST /v1/add` | `{source, source_id, playlist_id?}`: a search result, pinned to that source |
| `GET /v1/library?since=rev` | `{rev, tracks, deleted_tracks, playlists, deleted_playlists}` changed after `rev` |
| `GET /v1/tracks/{id}/audio` | the phone copy (supports Range) |
| `GET /v1/tracks/{id}/lyrics` | LRC text |
| `POST /v1/tracks/{id}/lyrics/search` | look for lyrics again (timed ones replace plain ones); returns the text |
| `GET /v1/tracks/{id}/clip?start=` | 30 s AAC clip of the downloaded file (default about 45 s in) |
| `GET /v1/tracks/{id}/clip/original?start=` | 30 s of the song as it was shared, from its own source (Apple: its preview); the track's `origin_source` says if there is one |
| `GET /v1/clip/{source}/{source_id}?start=` | 30 s of a search result (netease, ytmusic, youtube, apple) |
| `GET /v1/artwork/{name}` | cover (names are content hashes: cache forever) |
| `PATCH /v1/tracks/{id}` | `{title?, artist?, album?, accept?}` (retags the file) |
| `POST /v1/tracks/{id}/retry` | try the sources again |
| `GET /v1/tracks/{id}/candidates` | other versions, for the app's "Check song" |
| `POST /v1/tracks/{id}/replace` | `{source, source_id}`: download that version instead |
| `DELETE /v1/tracks/{id}?delete_files=true` | |
| `GET/POST /v1/playlists`, `PATCH/DELETE /v1/playlists/{id}` | `{name?, track_ids?, before?}` (`before`: the list the app changed, so songs added since are kept) |
| `GET /v1/status` | version, source order, counts, NetEase account, YouTube setup |
| `PUT /v1/settings` | `{source_order}` |
| `POST /v1/netease/qr`, `GET /v1/netease/qr/{key}` | NetEase QR sign-in (cookie kept in `/data`) |
| `PUT /v1/youtube/cookies` | text/plain cookies.txt (Netscape format) |

Track statuses: `queued`, `matching`, `downloading`, `ready`, `review`, `failed` (with `error`).

## Settings (environment)

`MUSICHUB_TOKEN` (required, ≥ 16 chars), `MUSICHUB_DATA_DIR` (/data), `MUSICHUB_MUSIC_DIR` (/music),
`MUSICHUB_NETEASE_API` (NetEase API base URL; empty = NetEase off), `MUSICHUB_POT_PROVIDER`
(bgutil base URL), `MUSICHUB_SOURCE_ORDER`, `MUSICHUB_NETEASE_LEVEL` (lossless),
`MUSICHUB_PHONE_BITRATE` (256k), `MUSICHUB_WORKERS` (2), `MUSICHUB_YOUTUBE_COOKIES`,
`MUSICHUB_NETEASE_COOKIE_FILE`.

## Development

```
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt
.venv/Scripts/python -m pytest -q        # needs ffmpeg on PATH; sources are faked
```
