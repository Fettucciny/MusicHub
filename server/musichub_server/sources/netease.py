"""NetEase Cloud Music through a NeteaseCloudMusicApi-compatible server (for example the
api-enhanced Docker image), signed in with the user's own account (QR login, cookie on disk).
Plays and downloads only what that account is entitled to: VIP songs need a VIP account, and a
30-second preview counts as unavailable."""
from __future__ import annotations

import re
import time
from pathlib import Path

import httpx

from ..config import Config
from . import UA, Downloaded, Unavailable

LEVELS = ("hires", "lossless", "exhigh", "higher", "standard")


class NetEase:
    name = "netease"

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.http = httpx.Client(timeout=20, headers={"User-Agent": UA}, follow_redirects=True)

    # ---- plumbing -------------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return bool(self.cfg.netease_api)

    def cookie(self) -> str:
        try:
            return self.cfg.netease_cookie_file.read_text().strip()
        except OSError:
            return ""

    def save_cookie(self, cookie: str) -> None:
        self.cfg.netease_cookie_file.parent.mkdir(parents=True, exist_ok=True)
        self.cfg.netease_cookie_file.write_text(cookie)
        try:
            self.cfg.netease_cookie_file.chmod(0o600)
        except OSError:
            pass

    def api(self, path: str, **params) -> dict:
        if not self.enabled:
            raise Unavailable("NetEase is not set up")
        params["timestamp"] = int(time.time() * 1000)      # the API caches identical requests
        data = {"cookie": self.cookie()} if self.cookie() else None
        r = self.http.post(f"{self.cfg.netease_api}{path}", params=params, data=data)
        try:
            body = r.json()
        except ValueError:
            raise Unavailable(f"NetEase API answered HTTP {r.status_code}")
        if r.status_code >= 400 and body.get("code") not in (800, 801, 802, 803):
            raise Unavailable(f"NetEase: {body.get('message') or body.get('msg') or r.status_code}")
        return body

    @staticmethod
    def _cand(s: dict) -> dict:
        al = s.get("al") or s.get("album") or {}
        ars = s.get("ar") or s.get("artists") or []
        pic = (al.get("picUrl") or "").replace("http://", "https://", 1)   # iOS loads https only
        year = None
        if s.get("publishTime"):
            year = time.gmtime(s["publishTime"] / 1000).tm_year
        return {
            "source": "netease", "source_id": str(s["id"]), "title": s.get("name", ""),
            "artist": " / ".join(a.get("name", "") for a in ars if a.get("name")),
            "album": al.get("name", ""), "duration": (s.get("dt") or s.get("duration") or 0) / 1000 or None,
            "track_no": s.get("no") or None, "year": year,
            "artwork_url": f"{pic}?param=1200y1200" if pic else None,
        }

    # ---- lookups --------------------------------------------------------------------------
    def search(self, query: str, limit: int = 8) -> list[dict]:
        body = self.api("/cloudsearch", keywords=query, type=1, limit=limit)
        return [self._cand(s) for s in (body.get("result") or {}).get("songs") or []]

    def details(self, song_id: str) -> dict:
        songs = self.api("/song/detail", ids=song_id).get("songs") or []
        if not songs:
            raise Unavailable("NetEase: no such song")
        return self._cand(songs[0])

    def playlist(self, pid: str) -> tuple[str, list[dict]]:
        name = ((self.api("/playlist/detail", id=pid).get("playlist") or {}).get("name")) or "NetEase playlist"
        songs = self.api("/playlist/track/all", id=pid, limit=1000).get("songs") or []
        return name, [self._cand(s) for s in songs]

    def album(self, aid: str) -> tuple[str, list[dict]]:
        body = self.api("/album", id=aid)
        name = (body.get("album") or {}).get("name") or "NetEase album"
        return name, [self._cand(s) for s in body.get("songs") or []]

    # ---- discovery (For You) ----------------------------------------------------------------
    def daily(self) -> list[dict]:
        """Today's recommendations for the signed-in account."""
        data = self.api("/recommend/songs").get("data") or {}
        return [self._cand(s) for s in data.get("dailySongs") or []]

    def styles(self, song_id: str) -> list[tuple[int, str]]:
        """A song's styles (曲风) as NetEase tags them: [(tag id, "流行-法国流行"), ...]."""
        body = self.api("/song/wiki/summary", id=song_id)
        out = []
        for block in (body.get("data") or {}).get("blocks") or []:
            for c in block.get("creatives") or []:
                if c.get("creativeType") != "songTag":
                    continue
                for r in c.get("resources") or []:
                    title = ((r.get("uiElement") or {}).get("mainTitle") or {})
                    url = ((title.get("action") or {}).get("clickAction") or {}).get("targetUrl") or ""
                    m = re.search(r"tagId=(\d+)", url)
                    if m and title.get("title"):
                        out.append((int(m.group(1)), title["title"]))
        return out

    def style_names(self) -> dict[int, str]:
        """Every style's English name (or Chinese, when it has none), by tag id."""
        names: dict[int, str] = {}

        def walk(tags):
            for t in tags or []:
                names[t["tagId"]] = t.get("enName") or t.get("tagName") or ""
                walk(t.get("childrenTags"))
        walk(self.api("/style/list").get("data"))
        return names

    def style_songs(self, tag_id: int, size: int = 40) -> list[dict]:
        """The most popular songs of a style."""
        data = self.api("/style/song", tagId=tag_id, size=size, sort=0).get("data") or {}
        return [self._cand(s) for s in data.get("songs") or []]

    def artist_top(self, song_id: str, limit: int = 12) -> tuple[str, list[dict]]:
        """(artist, their most played songs) for the first artist of a song."""
        songs = self.api("/song/detail", ids=song_id).get("songs") or []
        ar = ((songs[0].get("ar") or [{}])[0]) if songs else {}
        if not ar.get("id"):
            return "", []
        top = self.api("/artist/top/song", id=ar["id"]).get("songs") or []
        return ar.get("name", ""), [self._cand(s) for s in top[:limit]]

    def chart(self, playlist_id: str = "3778678", limit: int = 20) -> list[dict]:
        """A chart (a NetEase playlist): 3778678 is the hot songs chart, 19723756 the risers."""
        songs = self.api("/playlist/track/all", id=playlist_id, limit=limit).get("songs") or []
        return [self._cand(s) for s in songs]

    def resolve_short(self, url: str) -> str:
        """163cn.tv/xxxx -> the music.163.com address it redirects to."""
        r = self.http.get(url)
        return str(r.url)

    def lyrics(self, song_id: str) -> str | None:
        try:
            body = self.api("/lyric", id=song_id)
        except Unavailable:
            return None
        lrc = (body.get("lrc") or {}).get("lyric") or ""
        return lrc.strip() or None

    # ---- download -------------------------------------------------------------------------
    def download(self, cand: dict, dest: Path) -> Downloaded:
        level = self.cfg.netease_level if self.cfg.netease_level in LEVELS else "lossless"
        data = (self.api("/song/url/v1", id=cand["source_id"], level=level).get("data") or [{}])[0]
        url = data.get("url")
        if not url:
            raise Unavailable("NetEase: not playable with this account (VIP, region or removed)")
        if data.get("freeTrialInfo"):
            raise Unavailable("NetEase: only a preview is available with this account")
        ext = (data.get("type") or "mp3").lower().lstrip(".")
        path = dest.with_suffix(f".{ext}")
        with self.http.stream("GET", url, timeout=120) as r:
            r.raise_for_status()
            with open(path, "wb") as f:
                for chunk in r.iter_bytes(1 << 16):
                    f.write(chunk)
        if path.stat().st_size < 100_000:
            path.unlink(missing_ok=True)
            raise Unavailable("NetEase: the file was too small (blocked or a preview)")
        return Downloaded(path, ext)

    def stream(self, song_id: str) -> str:
        """A direct URL to listen to (standard quality: it's for a preview)."""
        data = (self.api("/song/url/v1", id=song_id, level="standard").get("data") or [{}])[0]
        if not data.get("url"):
            raise Unavailable("NetEase: not playable with this account")
        return data["url"]

    # ---- account --------------------------------------------------------------------------
    def qr_start(self) -> dict:
        key = self.api("/login/qr/key")["data"]["unikey"]
        img = self.api("/login/qr/create", key=key, qrimg="true")["data"]
        return {"key": key, "qr_image": img.get("qrimg"), "qr_url": img.get("qrurl")}

    def qr_check(self, key: str) -> dict:
        body = self.api("/login/qr/check", key=key, noCookie="true")
        code = body.get("code")
        if code == 803 and body.get("cookie"):
            self.save_cookie(body["cookie"])
            return {"status": "ok", **self.account()}
        return {"status": {800: "expired", 801: "waiting", 802: "scanned"}.get(code, "error"),
                "nickname": body.get("nickname")}

    def account(self) -> dict:
        if not self.enabled:
            return {"configured": False, "logged_in": False}
        try:
            data = self.api("/login/status").get("data") or {}
        except (Unavailable, httpx.HTTPError):
            return {"configured": True, "logged_in": False, "error": "the NetEase API can't be reached"}
        profile = data.get("profile") or {}
        vip = (data.get("account") or {}).get("vipType", 0)
        return {"configured": True, "logged_in": bool(profile), "nickname": profile.get("nickname"),
                "vip": bool(vip)}
