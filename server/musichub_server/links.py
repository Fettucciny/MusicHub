"""What a shared link points at. Apps share text like
"分享周杰伦的单曲《晴天》: https://163cn.tv/abc (来自@网易云音乐)", so the first URL is taken from the text."""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

URL_RE = re.compile(r"https?://[^\s<>\"'，。（）()【】]+", re.I)
SHORT_HOSTS = {"163cn.tv", "y.music.163.com", "163.lu"}
BILI_SHORT = {"b23.tv", "bili2233.cn", "bili22.cn", "bili33.cn", "bili23.cn"}


@dataclass
class Link:
    source: str          # netease, ytmusic, youtube, apple, bilibili, text
    kind: str            # song, playlist, album, video, short, query
    id: str              # the item id at the source, or the search text
    url: str | None = None
    part: int | None = None     # Bilibili: the episode (分P) the link was on


def first_url(text: str) -> str | None:
    m = URL_RE.search(text or "")
    return m.group(0).rstrip(".,;!?") if m else None


def parse(url_or_text: str) -> Link | None:
    """Recognise a link (or, with no URL, treat the text as a search). Short links that need a
    redirect (163cn.tv) come back as kind 'short' for the caller to resolve."""
    url = first_url(url_or_text)
    if not url:
        text = (url_or_text or "").strip()
        return Link("text", "query", text) if text else None
    u = urlparse(url)
    host = (u.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    qs = parse_qs(u.query)
    # NetEase puts the route after '#' on the web site: music.163.com/#/song?id=1
    frag = urlparse(u.fragment) if u.fragment.startswith("/") else None
    path = frag.path if frag and frag.path else u.path
    if frag:
        qs = {**qs, **parse_qs(frag.query)}

    if host in ("youtube.com", "music.youtube.com", "youtu.be", "youtube-nocookie.com"):
        src = "ytmusic" if host == "music.youtube.com" else "youtube"
        if host == "youtu.be":
            vid = u.path.strip("/").split("/")[0]
            return Link(src, "song", vid, url) if vid else None
        if path.startswith("/shorts/") or path.startswith("/live/"):
            return Link(src, "song", path.split("/")[2], url)
        if "v" in qs:
            return Link(src, "song", qs["v"][0], url)
        if "list" in qs:
            return Link(src, "playlist", qs["list"][0], url)
        return None

    if host.endswith("music.163.com") or host == "163.com":
        for kind in ("song", "playlist", "album"):
            if re.search(rf"/{kind}\b", path) and "id" in qs:
                return Link("netease", kind, qs["id"][0], url)
            m = re.search(rf"/{kind}/(\d+)", path)
            if m:
                return Link("netease", kind, m.group(1), url)
        if host == "y.music.163.com":
            return Link("netease", "short", url, url)
        return None
    if host in SHORT_HOSTS:
        return Link("netease", "short", url, url)

    if host == "bilibili.com" or host.endswith(".bilibili.com"):
        m = re.search(r"/video/(BV[0-9A-Za-z]{10}|av\d+)", u.path, re.I)
        if not m:
            return None
        vid = m.group(1)
        vid = "av" + vid[2:] if vid.lower().startswith("av") else "BV" + vid[2:]
        p = (qs.get("p") or [""])[0]
        return Link("bilibili", "video", vid, url, int(p) if p.isdigit() else None)
    if host in BILI_SHORT:
        return Link("bilibili", "short", url, url)

    if host in ("music.apple.com", "itunes.apple.com", "geo.music.apple.com"):
        if "i" in qs:
            return Link("apple", "song", qs["i"][0], url)
        m = re.search(r"/(song|album|playlist)/(?:[^/]+/)?((?:pl\.)?[\w.-]+)$", path)
        if m:
            return Link("apple", m.group(1), m.group(2), url)
        return None
    return None
