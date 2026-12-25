# MusicHub: notes for Claude Code sessions

A **public** repo (`Fettucciny/MusicHub`): an iPhone music player whose library is
filled by sharing links to it; the user's Unraid server ("Tower", 192.168.50.10) downloads and
tags the songs. `README.md` is for people, `server/README.md` documents the API.
Never commit secrets, cookies, tokens, signing files or music.
Commit locally; **push only when the user says so** (each push to main uploads a TestFlight build).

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
(LRC). The player is a card (`PlayerCard`) opened from a rail at the right edge (`PlayerRail`), or from the
system's vertical bar on iPhone Duo. Compile-checked only in CI (no Mac); `QueueOrder` (what plays next) is
tested there by `tests/QueueOrderTests.swift`.

## Status

- 2026-12-18: first version written; server tests pass (11, locally and in CI).
- 2026-12-18: repo public at github.com/Fettucciny/MusicHub; signing secrets set (app IDs
  `com.fettucciny.musichub` + `.share` registered, profiles "MusicHub App Store" / "MusicHub Share
  App Store" with certificate H87A2TJ8Q2). First iOS archive **compiled on the first try**; the
  upload failed only because the App Store Connect app record didn't exist yet (the user creates it
  on the web: the API can't).
- 2026-12-18: deployed on Tower (`musichub-server:a38b769`, ~230 MB RAM; ncm ~65 MB, pot ~105 MB).
  Token: `C:\Users\Yikan\.musichub\token.txt` on FETT (never print it). Live test: a text search
  and a NetEase link both downloaded from YouTube Music (NetEase not signed in, no YouTube cookies
  yet → 128k AAC), lyrics found, files in `/mnt/user/media/Music/<artist>/<album>/`.
- 2026-12-18: App Store Connect record "JnJ MusicHub" (app id 6849185831) created by the user; first
  TestFlight upload succeeded (run 50322706703; one earlier run sat queued 20 min and was cancelled).
- 2026-12-18: YouTube Premium cookies come from the PC: DeskWidget's **MusicHub** tool reads Firefox's
  youtube.com cookies every 30 min and PUTs them to `/v1/youtube/cookies` on change (or every 6 h).
  Verified: a ytmusic re-download went from 128k to 256k AAC.
- 2026-12-18: internal TestFlight group "Internal Tester" (all builds) with the user. NetEase signed in
  (Fettucciny, VIP: lossless FLAC verified; Jay Chou isn't on NetEase, st=-200, so falls back to YT Music).
  Cloudflare tunnel `https://music.jerry-joy.com` → the server; the phone synced the library and
  downloaded audio and artwork through it. Setup is complete.
- Not built yet: a CarPlay app (needs Apple's CarPlay audio entitlement; Now Playing works), watching a
  shared playlist for new songs. Apple Music playlists are read from their public web page.
