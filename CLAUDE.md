# MusicHub: notes for Claude Code sessions

A **public** repo (planned: `Fettucciny/MusicHub`): an iPhone music player whose library is
filled by sharing links to it; the user's Unraid server ("Tower", 192.168.50.10) downloads and
tags the songs. `README.md` is for people, `server/README.md` documents the API.
Never commit secrets, cookies, tokens, signing files or music.

## Decisions (2026-12-18, the user's)

- Custom player app + its own share extension; **no** Shortcut, **no** Plexamp, **no** Music Assistant
  (compared first: its phone playback didn't fit).
- Server downloads once, keeps **lossless on Tower** (`/mnt/user/media/Music`), the phone keeps an
  AAC copy of everything and plays offline. Source order default: NetEase (VIP, lossless) →
  YouTube Music (Premium 256k) → YouTube. Apple Music links = details only (DRM).
- Reached from outside through the existing **Cloudflare tunnel** (token-managed: the user adds the
  public hostname in the Cloudflare dashboard), e.g. `music.jerry-joy.com` → `http://192.168.50.10:8486`.
  Cloudflare limits requests to 100 MB; phone copies are far below that.
- Built on GitHub's macOS runner (`xcode-27`), installed through **TestFlight** (internal testing,
  no review). Team `743LM73KKN`; bundle ids `com.fettucciny.musichub` and `.share`; keychain group
  `743LM73KKN.com.fettucciny.musichub.shared`. Signing like HomeHub: `HomeHub/tools/asc.py`
  (register-app, make-profile), settings in `%USERPROFILE%\.homehub\`.

## Server (`server/`)

FastAPI + SQLite + a thread pool (`hub.py`). Sources in `sources/`: `netease.py` (HTTP client of a
NeteaseCloudMusicApi-compatible server; the api-enhanced GitHub repo was **archived** by
2026-12-18, image `moefurina/ncm-api:4.42.0` still current then: any compatible server works),
`youtube.py` (ytmusicapi for lookups, yt-dlp + Deno + bgutil POT provider for downloads; keep
yt-dlp updated), `apple.py` (iTunes lookup). Tests fake the sources (`tests/test_api.py`), need ffmpeg.
Deploy: `bash server/deploy/deploy.sh` (Git Bash) — builds on Tower, starts `musichub-server`
(:8486), `musichub-ncm` (172.17.0.1:8798), `musichub-pot` (172.17.0.1:4416). Settings in
`/mnt/user/appdata/musichub/musichub.env` (root-only). **Ask the user before deploying** (Tower rules).

## App (`MusicHub/`, `MusicHubShare/`, `Shared/`)

iOS 18+, SwiftUI, `@Observable`. `Library` (sync by revision, JSON on disk), `Downloads`
(background URLSession, files in Application Support/Audio, excluded from backup), `Player`
(AVQueuePlayer, one item queued ahead = gapless, lock screen controls), `ArtworkStore`, `Lyrics`
(LRC). Mini player uses `tabViewBottomAccessory` on iOS 26+. Compile-checked only in CI (no Mac).

## Status

- 2026-12-18: first version written; server tests pass locally (11). App not yet compiled.
- Not built yet: CarPlay (needs Apple's CarPlay audio entitlement), watching a shared playlist for
  new songs, Apple Music playlists (need MusicKit API).
