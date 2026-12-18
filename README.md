# MusicHub

Your own music library, filled by sharing. Share a song, album or playlist from YouTube,
YouTube Music, NetEase Cloud Music or Apple Music to **MusicHub** on your iPhone. Your home server
finds the best copy among the sources you use (in the order you choose), downloads it, tags it,
and files it into a library folder. The iPhone app then keeps every song on the phone and plays
it offline, gapless, with lyrics.

```
iPhone: Share → MusicHub ──link──▶ server: read link → match → download → tag → /music
iPhone app ◀──sync + AAC copies── server
```

- **Sources:** NetEase (your account; lossless with VIP), YouTube Music (256 kbps AAC with your
  Premium cookies), YouTube (any video's audio). Apple Music links supply the song's details only;
  its audio is protected and is fetched from another source.
- **On the server:** lossless originals, tagged, with cover art and time-synced lyrics, in
  `Artist/Album/NN Title.ext`. Any music player (Plex, Navidrome…) can use the same folder.
- **On the iPhone:** an AAC copy of each song (the original when it's already AAC or MP3).

Use it only with accounts you pay for and keep the files for yourself: the services' terms
don't allow downloading, and this project does not distribute music.

## Parts

| Folder | What |
|---|---|
| `server/` | Python (FastAPI) server, one Docker container; see [server/README.md](server/README.md) |
| `MusicHub/` | the iPhone app (SwiftUI, iOS 18+) |
| `MusicHubShare/` | the share extension ("Share → MusicHub") |
| `Shared/` | server settings and API, used by both |
| `project.yml` | XcodeGen spec; CI generates the Xcode project |

The server runs next to two helper containers it talks to: a NeteaseCloudMusicApi-compatible
server (for example `moefurina/ncm-api`, from the api-enhanced project) and
`brainicism/bgutil-ytdlp-pot-provider`, which yt-dlp needs to get YouTube audio.

## Setting it up

1. **Server.** `server/deploy/deploy.sh` builds and starts all three containers on an Unraid
   server over SSH (edit the host and paths at the top for yours). It needs a settings file
   first: copy `server/deploy/musichub.env.example`, set `MUSICHUB_TOKEN`.
2. **Reach it from outside.** Put the server's port behind HTTPS, for example a Cloudflare tunnel
   hostname such as `music.example.com` → `http://<server>:8486`.
3. **iPhone app.** Built by GitHub Actions and uploaded to TestFlight
   (`.github/workflows/testflight.yml`; the signing secrets it needs are listed at its top).
   Open it, enter the server address and token.
4. **Accounts.** In the app: Settings → NetEase → scan the QR code with the NetEase app. For
   YouTube Premium quality, upload a `cookies.txt` (`PUT /v1/youtube/cookies`) or place it at
   `data/youtube_cookies.txt` on the server.
